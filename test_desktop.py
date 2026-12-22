"""Desktop tests. The GTK cases also run under xvfb-run on a headless host."""
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import tui


class FrontEndTests(unittest.TestCase):
    def test_help_without_display(self):
        env = dict(os.environ, DISPLAY="", WAYLAND_DISPLAY="")
        result = subprocess.run([sys.executable, "-B", "tui.py", "--help"],
                                capture_output=True, text=True, env=env, check=True)
        self.assertIn("-gui", result.stdout)

    def test_shared_controller(self):
        class Port(tui.DesktopPort):
            select = Mock(return_value="Exit")
            terminal = Mock()

        port = Port()
        with patch("tui.load_config", return_value=({}, [])), patch("tui.load_jump_hosts", return_value={}):
            tui.main(port)
        self.assertIn("jumphost DB", port.select.call_args.args[1])
        tui.az_login(port)
        port.terminal.assert_called_once_with(["az", "login", "--use-device-code"], False)

    def test_scale_cancel(self):
        port = tui.DesktopPort()
        port.select = Mock(return_value="api")
        port.prompt = Mock(return_value=None)
        with patch("tui.run_kubectl", return_value="api") as run:
            tui.kubernetes_action(port, "scale deployments", "host", "ctx", "ns")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[3], "get")


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import desktop
        except (ImportError, ValueError) as exc:
            raise unittest.SkipTest(str(exc))
        if not desktop.Gtk.init_check()[0]:
            raise unittest.SkipTest("GTK needs DISPLAY or xvfb-run")
        cls.desktop = desktop

    def setUp(self):
        self.ui = self.desktop.Desktop(tui)
        self.ui.finish = Mock()
        self.addCleanup(self.ui.win.destroy)

    def widgets(self, kind):
        def walk(widget):
            if isinstance(widget, kind):
                yield widget
            if isinstance(widget, self.desktop.Gtk.Container):
                for child in widget:
                    yield from walk(child)
        return list(walk(self.ui.body))

    def test_filter_and_activate(self):
        self.ui.environments = {"Store": [("prod", "repo", "jump1", None)],
                                "Shop": [("test", "repo", "jump2", None)]}
        self.ui.home()
        search = self.widgets(self.desktop.Gtk.SearchEntry)[0]
        search.set_text("absent")
        search.emit("activate")
        self.ui.finish.assert_not_called()
        search.set_text("test")
        search.emit("activate")
        self.ui.finish.assert_called_once_with("Shop")

    def test_confirm_requires_click(self):
        self.ui.menu("Change ns?", [("Cancel", "Cancel"), ("Confirm delete", "Confirm delete")], False, None)
        self.ui.finish.assert_not_called()
        self.widgets(self.desktop.Gtk.Button)[0].clicked()
        self.ui.finish.assert_called_once_with("Cancel")

    def test_output_find(self):
        self.ui.output("logs", "first\nWarning second", False, False, {"query": "", "position": 0})
        search = self.widgets(self.desktop.Gtk.SearchEntry)[0]
        search.set_text("second")
        search.emit("activate")
        buf = self.widgets(self.desktop.Gtk.TextView)[0].get_buffer()
        self.assertEqual(buf.get_text(*buf.get_selection_bounds(), False), "second")

    def test_confluence_tile(self):
        rows = [(name, name) for name in ("kubernetes", "databases", "GUI", "shared GUI", "Confluence")]
        self.ui.menu("select an option", rows, True, None)
        grid = self.widgets(self.desktop.Gtk.Button)[0].get_parent()
        grid.get_child_at(0, 2).clicked()
        self.ui.finish.assert_called_once_with("Confluence")

    def test_shared_gui_tile(self):
        rows = [(name, name) for name in ("kubernetes", "databases", "GUI", "shared GUI")]
        self.ui.menu("select an option", rows, True, None)
        grid = self.widgets(self.desktop.Gtk.Button)[0].get_parent()
        self.assertIsNot(grid.get_child_at(0, 1), grid.get_child_at(1, 1))
        grid.get_child_at(1, 1).clicked()
        self.ui.finish.assert_called_once_with("shared GUI")

    def test_application_links_tile(self):
        rows = [(name, name) for name in ("kubernetes", "databases", "GUI")]
        self.ui.menu("select an option", rows, True, None)
        tiles = self.widgets(self.desktop.Gtk.Button)
        self.assertEqual(len(tiles), 3)
        next(tile for tile in tiles if any(isinstance(child, self.desktop.Gtk.Label)
             and child.get_text() == "GUI" for child in tile.get_child())).clicked()
        self.ui.finish.assert_called_once_with("GUI")
