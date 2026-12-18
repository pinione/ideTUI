import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import kube
import tui


class KubernetesMenuTests(unittest.TestCase):
    def setUp(self):
        for name in ("run_kubectl", "select_option", "interactive_session", "display_text", "get_user_input"):
            mock = patch.object(tui, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.run_kubectl.return_value = "api"
        self.select_option.return_value = "api"
        self.get_user_input.return_value = "3"

    def action(self, name):
        tui.kubernetes_action(None, name, "host", "ctx", "ns")

    def test_read_actions(self):
        for action, args in {
            "previous logs": ("logs", "api", "--previous"),
            "resource usage": ("top", "pods"),
            "pod YAML": ("get", "pod", "api", "-o", "yaml"),
            "rollout status": ("rollout", "status", "deployment/api", "--watch=false"),
            "rollout history": ("rollout", "history", "deployment/api"),
            "config map YAML": ("get", "configmap", "api", "-o", "yaml"),
            "job logs": ("logs", "job/api", "--all-containers=true"),
        }.items():
            with self.subTest(action=action):
                self.action(action)
                self.run_kubectl.assert_called_with("host", "ctx", "ns", *args)

    def test_container_selection(self):
        self.run_kubectl.side_effect = ["api", "proxy main", "output"]
        self.select_option.side_effect = ["api", "main"]
        self.action("previous logs")
        self.run_kubectl.assert_called_with("host", "ctx", "ns", "logs", "api", "-c", "main", "--previous")

    def test_interactive_commands(self):
        for action, cmd in [("live logs", "logs -f api"), ("live events", "get events --watch"),
                            ("exec sh", "exec -it api -- /bin/sh")]:
            self.action(action)
            self.interactive_session.assert_called_with(
                None, ["az", "ssh", "vm", "--ip", "host", "--", "-tt", "kubectl --context ctx -n ns " + cmd])

    def test_cancel_mutations(self):
        for name in ("delete pod", "rollout restart", "scale deployments", "rollback",
                     "run cronjob", "suspend cronjob", "resume cronjob"):
            with self.subTest(action=name):
                self.run_kubectl.reset_mock()
                self.run_kubectl.side_effect = ["api", "REVISION  CHANGE-CAUSE\n1  old\n2  current"]
                self.select_option.side_effect = ["api"] + (["1"] if name == "rollback" else []) + ["Cancel"]
                self.action(name)
                self.assertEqual(self.select_option.call_args.args[2][0], "Cancel")
                self.assertEqual(self.run_kubectl.call_count, 2 if name == "rollback" else 1)

    def test_rollback_to_specific_revision(self):
        self.run_kubectl.side_effect = ["api", "REVISION CHANGE-CAUSE\n1 old\n2 new", "ok"]
        self.select_option.side_effect = lambda screen, title, options, *a, **kw: (
            options[1] if options[0] == "Cancel" else options[0])
        self.action("rollback")
        self.run_kubectl.assert_called_with("host", "ctx", "ns", "rollout", "undo",
                                           "deployment/api", "--to-revision=1")

    def test_secret_keys_only(self):
        self.action("secret keys")
        template = self.run_kubectl.call_args.args[-1]
        self.assertIn("println $key", template)
        self.assertNotIn("println $value", template)

    def test_all_menu_actions(self):
        def read(host, context, namespace, *args):
            if "json" in args:
                return '{"items":[]}'
            if "history" in args:
                return "1 history"
            return "api"
        self.run_kubectl.side_effect = read
        self.select_option.side_effect = lambda screen, title, choices, *a, **kw: choices[-1]
        for group in kube.GROUPS.values():
            for action in group:
                with self.subTest(action=action):
                    self.action(action)


class HealthTests(unittest.TestCase):
    def test_dashboard(self):
        pod = {"metadata": {"name": "api"}, "status": {"phase": "Running", "containerStatuses": [
            {"restartCount": 7, "state": {"waiting": {"reason": "CrashLoopBackOff"}},
             "lastState": {"terminated": {"reason": "OOMKilled"}}}]}}
        report = kube.dashboard({"Pods": [pod], "Usage": "api 100m 512Mi\nother 1 1Gi",
                                 "PVC": [{"metadata": {"name": "storage"}, "status": {"phase": "Pending"}}],
                                 "Deployments": [{"metadata": {"name": "foo"}, "spec": {"replicas": 3}}],
                                 "Warnings": [{"reason": "FailedMount"}]}, [])
        for text in ("CrashLoopBackOff", "OOMKilled", "7 restarts", "1100m", "1536 MiB",
                     "PVC/storage", "0/3 available", "FailedMount"):
            self.assertIn(text, report)

    @patch("tui.run_az")
    def test_partial_dashboard(self, az):
        az.return_value = "".join('{"items":[]}\n__END_' + name + '__0\n'
                                  for name in kube.HEALTH_READS if name != "Usage") + "forbidden\n__END_Usage__1"
        result = tui.health_report("host", "prod", "ns")
        self.assertIn("Usage unavailable: forbidden", result)
        self.assertIn("0/0 ready", result)
        self.assertEqual(az.call_count, 1)
        self.assertEqual(az.call_args.args[-1].count("kubectl --context prod -n ns"), 6)

    def test_git_comparison(self):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "ns")
            path.mkdir()
            for image in ("v1", "v2"):
                obj = {"kind": "Deployment", "metadata": {"name": "api"},
                       "spec": {"template": {"spec": {"containers": [
                           {"name": "app", "image": image, "env": [{"name": "TOKEN", "value": "hidden" + image}]}]}}}}
                (path / "deploy.yaml").write_text(json.dumps(obj))
                snap, skipped = kube.git_snapshot(repo, "ns")
                self.assertEqual(skipped, 0)
                if image == "v1":
                    first = snap
            diff = kube.differences(first, snap)
            self.assertIn("v1 -> v2", diff)
            self.assertIn("TOKEN", diff)
            self.assertNotIn("hidden", diff)

    def test_namespace_memory(self):
        with tempfile.TemporaryDirectory() as repo, patch.object(tui, "BASE_DIR", repo):
            tui.namespace_state("App", "prod", "test")
            self.assertEqual(tui.namespace_state("App", "prod"), "test")
            self.assertIsNone(tui.namespace_state("App", "preprod"))

    @patch("tui.curses.color_pair", return_value=0)
    def test_refresh(self, color):
        screen = Mock()
        screen.getmaxyx.return_value = (20, 90)
        screen.getch.side_effect = [ord("a"), -1, ord("r"), ord("q")]
        load = Mock(return_value="OK")
        tui.display_text(screen, "pods", "OK", reload_view=load)
        self.assertEqual(load.call_count, 2)
        screen.timeout.assert_called_with(-1)

    def test_compare_two_namespaces(self):
        left = ("preprod", "repo1", "10.0.0.1", "test-context")
        right = ("prod", "repo2", "10.0.0.2", "prod-context")
        def read(host, context, namespace, *args):
            if args[1] == "deployments":
                return '{"items":[]}'
            return json.dumps({"items": [{"kind": "ConfigMap", "metadata": {"name": "app"},
                                          "data": {"ENDPOINT": "private-" + namespace}}]})
        with tempfile.TemporaryDirectory() as repo, \
             patch("tui.select_option", side_effect=[right, "app-prod"]), \
             patch("tui.clone_or_pull_repo", return_value=repo), \
             patch("tui.find_kubernetes_namespaces", return_value=["app-prod"]), \
             patch("tui.show_progress"), patch("tui.display_text") as display, \
             patch("tui.run_kubectl", side_effect=read) as run:
            tui.compare_environments(None, "App", left, [left, right], "app-test", repo, {})
            run.assert_any_call("10.0.0.1", "test-context", "app-test", "get", "deployments", "-o", "json")
            run.assert_any_call("10.0.0.2", "prod-context", "app-prod", "get", "configmaps", "-o", "json")
            output = display.call_args.args[2]
            self.assertIn("ConfigMap/app/ENDPOINT  changed", output)
            self.assertNotIn("private-", output)
