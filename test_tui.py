import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tui


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        base = patch.object(tui, "BASE_DIR", str(self.root / "repos"))
        base.start()
        self.addCleanup(base.stop)

    def sync(self, source):
        self.commands = []
        return Path(tui.clone_or_pull_repo("app", "prod", str(source), self.commands.append))

    def test_clone_pull_and_changed_origin(self):
        source = self.root / "source"
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        for value in ("first", "second"):
            (source / "file").write_text(value)
            subprocess.run(["git", "add", "file"], cwd=source, check=True)
            subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                            "commit", "-qm", value], cwd=source, check=True)
            self.assertEqual((self.sync(source) / "file").read_text(), value)
            dest = self.root / "repos" / "app_prod"
            if value == "first":
                self.assertEqual(self.commands, [f"git clone -- {source} {dest}"])
            else:
                self.assertEqual(self.commands, [f"git -C {dest} config --get remote.origin.url",
                                                 f"git -C {dest} pull"])
        with self.assertRaisesRegex(RuntimeError, "existing origin differs"):
            self.sync(self.root / "other")
        self.assertEqual(len(self.commands), 1)
        source.rename(self.root / "moved")
        with self.assertRaisesRegex(RuntimeError, "git pull failed"):
            self.sync(source)

    def test_missing_source(self):
        with self.assertRaisesRegex(RuntimeError, "git clone failed") as error:
            self.sync(self.root / "missing")
        self.assertIn("fatal:", str(error.exception))
        self.assertIn("app_prod", str(error.exception))

    def test_credentials_hidden(self):
        url = "https://user:secret@example.org/repo?token=secret"
        failure = subprocess.CalledProcessError(128, ["git"], output=f"fatal: {url}")
        with patch("subprocess.run", side_effect=failure), self.assertRaises(RuntimeError) as error:
            self.sync(url)
        self.assertNotIn("secret", str(error.exception))
        self.assertIn("git clone -- https://example.org/repo ", self.commands[0])
        self.assertNotIn("secret", self.commands[0])

    def test_skipped_config_entry(self):
        config = self.root / "config.ini"
        config.write_text("[environments]\nbad = app, prod, repo\nok = app, dev, repo, jump1\n")
        with patch.object(tui, "CONFIG_FILE", str(config)):
            envs, warnings = tui.load_config()
        self.assertIn("bad", warnings[0])
        self.assertEqual(envs["app"][0][0], "dev")
