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
        return Path(tui.clone_or_pull_repo("app", "prod", str(source)))

    def test_clone_pull_and_changed_origin(self):
        source = self.root / "source"
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        for value in ("first", "second"):
            (source / "file").write_text(value)
            subprocess.run(["git", "add", "file"], cwd=source, check=True)
            subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                            "commit", "-qm", value], cwd=source, check=True)
            self.assertEqual((self.sync(source) / "file").read_text(), value)
        with self.assertRaisesRegex(RuntimeError, "existing origin differs"):
            self.sync(self.root / "other")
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

    def test_skipped_config_entry(self):
        config = self.root / "config.ini"
        config.write_text("[environments]\nbad = app, prod, repo\nok = app, dev, repo, jump1\n")
        with patch.object(tui, "CONFIG_FILE", str(config)):
            envs, warnings = tui.load_config()
        self.assertIn("bad", warnings[0])
        self.assertEqual(envs["app"][0][0], "dev")


class AzureTests(unittest.TestCase):
    @patch("tui.FORWARD_AGENT", False)
    @patch("tui.run_az")
    def test_agent_forwarding(self, az):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "config.ini")
            with patch.object(tui, "CONFIG_FILE", str(path)):
                for value in ("true", "false", "invalid", None):
                    path.write_text(f"[ssh]\nforward_agent = {value}\n" if value else "")
                    _, warnings = tui.load_config()
                    self.assertEqual(any("forward_agent" in w for w in warnings), value == "invalid")
                    flags = ["-A"] if value == "true" else []
                    self.assertEqual(tui.azure_ssh_options(), ["--", "-A"] if flags else [])
                    tui.run_kubectl("host", None, "dev", "get", "pods")
                    az.assert_called_with("ssh", "vm", "--ip", "host", "--", *flags,
                                          "kubectl -n dev get pods")
                    route = (["az", "ssh", "vm", "--ip", "host"], "ops@tools")
                    cmd = tui.database_session(route, tui.mysql_command("db", 3306, "u", "pw", "app"))
                    self.assertEqual(cmd[:-1], [*route[0], "--", *flags, "-tt"])
                    self.assertIn("exec ssh -tt ops@tools", cmd[-1])


    @patch("subprocess.run")
    def test_transport(self, run):
        run.return_value.stdout = "pods\n"
        self.assertEqual(tui.run_kubectl("10.0.0.1", "my ctx", "dev", "get", "pods"), "pods")
        self.assertEqual(run.call_args.args[0], [
            "az", "ssh", "vm", "--ip", "10.0.0.1", "--",
            "kubectl --context 'my ctx' -n dev get pods"])

    @patch("tui.run_az", return_value="10.0.0.1")
    def test_address(self, az):
        self.assertEqual(tui.resolve_jump_host("user@10.0.0.2", {}), "10.0.0.2")
        az.assert_not_called()
        hosts = {"jump1": ("sub", "rg", "vm1", "region", "")}
        self.assertEqual(tui.resolve_jump_host("jump1", hosts), "10.0.0.1")
        self.assertIn("vm1", az.call_args.args)

    @patch("tui.display_text")
    @patch("tui.get_user_input", return_value="2")
    @patch("tui.select_option", return_value="api")
    @patch("tui.run_az", return_value="api")
    def test_actions(self, az, select, read, display):
        select.side_effect = lambda screen, title, choices, *args, **kwargs: choices[-1]
        for action, command in [
            ("show pods", "get pods --no-headers"),
            ("show deployments", "get deploy -o wide"),
            ("show logs", "logs api"),
            ("describe pod", "describe pod api"),
            ("scale deployments", "scale deployment api --replicas=2"),
        ]:
            tui.kubernetes_action(None, action, "10.0.0.1", None, "dev")
            az.assert_called_with("ssh", "vm", "--ip", "10.0.0.1", "--",
                                  "kubectl -n dev " + command)

    @patch("tui.interactive_session")
    @patch("tui.select_option", return_value="api-1")
    @patch("tui.run_az", side_effect=["api-1\napi-2", "main", "api-1\napi-2"])
    def test_exec_bash(self, az, select, session):
        tui.kubernetes_action(None, "exec bash", "10.0.0.1", "my ctx", "dev")
        self.assertEqual(select.call_args.args[2], ["api-1", "api-2"])
        session.assert_called_once_with(None, ["az", "ssh", "vm", "--ip", "10.0.0.1", "--",
                                              "-tt", "kubectl --context 'my ctx' -n dev exec -it api-1 -- /bin/bash"])
        select.return_value = "Go Back"
        tui.kubernetes_action(None, "exec bash", "10.0.0.1", None, "dev")
        session.assert_called_once()

    @patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, ["az"], stderr="login required"))
    def test_failure(self, run):
        with self.assertRaisesRegex(RuntimeError, "login required"):
            tui.run_kubectl("10.0.0.1", None, "dev", "get", "pods")


class CassandraTests(unittest.TestCase):
    def test_nested_credentials_after_reference(self):
        conf = '''cassandra {
          hosts = ${?NODES}
          auth { user = "demo", passwd = "a} b#c" }
          keyspace = data
        }
        reporting { password = "other" }'''
        settings = tui.cassandra_settings(conf, {"NODES": "node1,node2"})
        self.assertEqual(tui.cassandra_command(settings),
                         "cqlsh node1 9042 -u demo -p 'a} b#c' -k data")

    def test_yaml_fallback(self):
        env = {"CASSANDRA_USERNAME": "demo", "CASSANDRA_PASSWORD": "fake"}
        settings = tui.cassandra_settings('cassandra { host = "node" }', env)
        self.assertEqual(tui.cassandra_command(settings), "cqlsh node 9042 -u demo -p fake")

    def test_explicit_values_win(self):
        env = {"CASSANDRA_USER": "old", "CASSANDRA_PASSWD": "old", "PASS": "fake"}
        settings = tui.cassandra_settings('cassandra.username = "demo"\ncassandra.password = ${PASS}', env)
        self.assertEqual(settings, {"username": "demo", "password": "fake"})

    def test_missing_password(self):
        settings = tui.cassandra_settings('cassandra { username = demo password = ${?PASS} }', {})
        self.assertIn("Missing Cassandra password", tui.cassandra_command(settings))

    def test_advance_auth_provider(self):
        conf = '''cassandra {
          advance {
            auth-provider {
              class = PlanText
              username = "demo"
              password = "fake"
            }
          }
        }'''
        self.assertEqual(tui.cassandra_settings(conf, {}),
                         {"username": "demo", "password": "fake"})

    def test_datastax_credentials_with_separate_cassandra_settings(self):
        for section in ("advance", "advanced"):
            with self.subTest(section=section):
                conf = '''cassandra { hosts = "node1,node2", keyspace = data }
                datastax-java-driver {
                  SECTION {
                    auth-provider {
                      class = PlanText
                      username = "demo"
                      password = "fake"
                    }
                    other { username = "unrelated" }
                  }
                }'''.replace("SECTION", section)
                settings = tui.cassandra_settings(conf, {})
                self.assertEqual(tui.cassandra_command(settings),
                                 "cqlsh node1 9042 -u demo -p fake -k data")


    def test_driver_contact_points(self):
        conf = '''datastax-java-driver {
          basic {
            contact-points = [
              # "10.0.0.99:9042"
              "localhost:9042", "999.0.0.1:9042", "10.0.0.2:9142",
              "10.0.0.3:9042"
            ]
          }
          advanced.auth-provider { username = demo, password = fake }
        }
        cassandra { host = localhost, keyspace = data }'''
        settings = tui.cassandra_settings(conf, {"CASSANDRA_HOST1": "old"})
        self.assertEqual(tui.cassandra_command(settings),
                         "cqlsh 10.0.0.2 9142 -u demo -p fake -k data")

    def test_contact_point_formats(self):
        for points, host, port in [
            ('["10.1.0.1"]', "10.1.0.1", "9042"),
            ('[10.1.0.2:9142]', "10.1.0.2", "9142"),
            ('["[2001:db8::1]:9043"]', "2001:db8::1", "9043"),
            ('[${NODE}]', "10.1.0.3", "9044"),
        ]:
            with self.subTest(points=points):
                settings = tui.cassandra_settings("datastax-java-driver.basic.contact-points = " + points,
                                                  {"NODE": "10.1.0.3:9044"})
                self.assertEqual(settings["host"], host)
                self.assertEqual(settings.get("port", "9042"), port)

    def test_no_implicit_localhost(self):
        env = {"CASSANDRA_USER": "demo", "CASSANDRA_PASSWD": "fake"}
        conf = 'datastax-java-driver.basic.contact-points = ["127.0.0.1", "bad"]'
        self.assertIn("Missing Cassandra host", tui.cassandra_command(tui.cassandra_settings(conf, env)))
        env["CASSANDRA_HOST1"] = "node"
        self.assertEqual(tui.cassandra_command(tui.cassandra_settings(conf, env)),
                         "cqlsh node 9042 -u demo -p fake")


class MysqlTests(unittest.TestCase):
    def test_deployment(self):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "dev", "app", "deployment.yaml")
            path.parent.mkdir(parents=True)
            path.write_text("""kind: Service
---
kind: Deployment
spec:
  template:
    spec:
      containers:
        - name: sidecar
          env:
            - {name: DB_USERNAME, value: wrong}
        - name: api
          env:
            - name: DB_URL
              value: jdbc:mysql://db:3307/orders?useSSL=true
            - {name: DB_USERNAME, value: demo}
            - {name: DB_PASSWORD, value: 'fake $pw'}
""")
            self.assertEqual(list(tui.deployment_mysql_entries(repo, "dev")),
                             [f"{path} (api)\nmysql -h db -P 3307 -u demo '-pfake $pw' -D orders"])
            self.assertEqual(list(tui.deployment_mysql_entries(repo, "prod")), [])
            path.write_text(path.read_text().replace("kind: Deployment",
                            "kind: Deployment\nmetadata: {namespace: prod}"))
            self.assertEqual(list(tui.deployment_mysql_entries(repo, "dev")), [])
            self.assertEqual(len(list(tui.deployment_mysql_entries(repo, "prod"))), 1)

    def test_urls_and_missing_credentials(self):
        env = dict(DB_USERNAME="demo", DB_PASSWORD="fake")
        for url in ("mysql://db/orders", "jdbc:mariadb://db/orders", "db/orders"):
            self.assertEqual(tui.deployment_mysql_command(dict(env, DB_URL=url)),
                             "mysql -h db -P 3306 -u demo -pfake -D orders")
        self.assertIn("Invalid DB_URL", tui.deployment_mysql_command(dict(env, DB_URL="mysql://db:bad")))
        env.update(DB_URL="mysql://db", DB_PASSWORD=None)
        self.assertIn("DB_PASSWORD", tui.deployment_mysql_command(env))

    def test_existing_mysql_settings(self):
        self.assertEqual(tui.mysql_command("db", "3306", "user", "fake", "reporting"),
                         "mysql -h db -P 3306 -u user -pfake -D reporting")

    def test_r2dbc_urls(self):
        for prefix in ("r2dbcs:pool:", "r2dbc:pool:", "r2dbcs:", "r2dbc:"):
            with self.subTest(prefix=prefix):
                env = dict(DB_URL=prefix + "mysql://db:3307/orders?maxSize=20",
                           DB_USERNAME="demo", DB_PASSWORD="fake")
                self.assertEqual(tui.deployment_mysql_command(env),
                                 "mysql -h db -P 3307 -u demo -pfake -D orders")


@patch("tui.curses")
@patch("tui.subprocess.run")
@patch("tui.select_option")
class LoginTests(unittest.TestCase):
    def test_environment(self, select, run, curses):
        select.side_effect = lambda screen, title, choices, *args, **kwargs: choices[0]
        tui.login_menu(curses.window, "jumphost", {"App": [("prod", "repo", "10.0.0.1", None)]}, {})
        self.assertEqual(select.call_args.args[2][0][0], "App / prod (10.0.0.1)")
        run.assert_called_once_with(["az", "ssh", "vm", "--ip", "10.0.0.1"], check=True)
        curses.reset_prog_mode.assert_called_once()

    def test_shared_login_ip(self, select, run, curses):
        select.side_effect = lambda screen, title, choices, *args, **kwargs: choices[0]
        env = {"App": [("prod", "repo", "10.0.0.1", None),
                       ("preprod", "repo", "10.0.0.1", None)],
               "Other": [("prod", "repo", "user@10.0.0.1", None),
                         ("dev", "repo", "10.0.0.2", None)]}
        tui.login_menu(curses.window, "jumphost", env, {})
        choices = select.call_args.args[2]
        self.assertEqual([item[1] for item in choices], ["10.0.0.1", "10.0.0.2"])
        self.assertEqual(choices[0][0], "App / prod | App / preprod | Other / prod (10.0.0.1)")
        run.assert_called_once_with(["az", "ssh", "vm", "--ip", "10.0.0.1"], check=True)

    def test_database(self, select, run, curses):
        env = {"App": [("prod", "repo", "10.0.0.1", None)]}
        with tempfile.TemporaryDirectory() as repo:
            config = Path(repo, "config.ini")
            config.write_text("[jump-hosts-db]\nApp prod = unused\n"
                              "[db-ssh]\nApp prod = sql@tools1\n"
                              "[db-ssh-cassandra]\nApp prod = cass@tools2\n")
            with patch.object(tui, "CONFIG_FILE", str(config)):
                for index, target in enumerate(["sql@tools1", "cass@tools2"]):
                    select.side_effect = lambda screen, title, choices, *args, **kwargs: choices[index]
                    tui.login_menu(curses.window, "jumphost DB", env, {})
                    run.assert_called_once_with(["az", "ssh", "vm", "--ip", "10.0.0.1", "--",
                                                 "-tt", f"exec ssh -tt {target}"], check=True)
                    run.reset_mock()
        self.assertEqual(curses.reset_prog_mode.call_count, 2)

    def test_back(self, select, run, curses):
        select.return_value = "Go Back"
        tui.login_menu(curses.window, "jumphost", {"App": [("prod", "repo", "jump1", None)]}, {})
        run.assert_not_called()


class DatabaseSessionTests(unittest.TestCase):
    def test_routes(self):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "config.ini")
            path.write_text("[jump-hosts-db]\nApp prod = me@10.0.0.2\n[db-ssh]\nApp prod = ops@tools\n")
            with patch.object(tui, "CONFIG_FILE", str(path)):
                route = tui.database_route("App prod", "10.0.0.1", {}, "mysql")
                self.assertEqual(route, (["az", "ssh", "vm", "--ip", "10.0.0.1"], "ops@tools"))
                hosts = {"jump1": ("sub", "rg", "vm", "region", "")}
                with patch("tui.run_az", return_value="10.0.0.3"):
                    route = tui.database_route("App prod", "jump1", hosts, "mysql")
                    self.assertEqual(route[0], tui.azure_login_command("jump1", hosts))
                    self.assertEqual(route[0][-1], "10.0.0.3")
                with patch("tui.run_az", side_effect=RuntimeError("VM unavailable")):
                    with self.assertRaisesRegex(RuntimeError, "First hop"):
                        tui.database_route("App prod", "jump1", hosts, "mysql")
                with self.assertRaisesRegex(RuntimeError, "db-ssh"):
                    tui.database_route("App dev", "10.0.0.1", {}, "mysql")

    def test_database_specific_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "config.ini")
            path.write_text("[db-ssh]\nApp prod = shared\nApp dev = shared-dev\n"
                            "[db-ssh-mysql]\nApp prod = sql@mysql-tools\n"
                            "[db-ssh-cassandra]\nApp prod = cass@cql-tools\nApp dev = cass@dev\n")
            with patch.object(tui, "CONFIG_FILE", str(path)):
                for env, client, target in [
                    ("prod", "mysql", "sql@mysql-tools"), ("prod", "cqlsh", "cass@cql-tools"),
                    ("dev", "mysql", "shared-dev"), ("dev", "cqlsh", "cass@dev"),
                ]:
                    azure, host = tui.database_route("App " + env, "10.0.0.1", {}, client)
                    self.assertEqual(azure, ["az", "ssh", "vm", "--ip", "10.0.0.1"])
                    self.assertEqual(host, target)

    def test_interactive_clients(self):
        import shlex
        route = (["az", "ssh", "vm", "--ip", "10.0.0.1"], "ops@tools")
        mysql = tui.mysql_command("db", 3306, "demo", "fake '$pw", "my db")
        cql = tui.cassandra_command(dict(host="node", username="demo", password="fake", keyspace="data"))
        for command in (mysql, cql):
            session = tui.database_session(route, command)
            self.assertNotIn("--ssl-mode", session[-1])
            self.assertEqual(len(session[-1].splitlines()), 1)
            self.assertEqual(session[:-1], route[0] + ["--", "-tt"])
            marker, hop = session[-1].split("; ", 1)
            self.assertIn("[1/2] Azure: $(id -un)@$(hostname) | SSH to ops@tools", marker)
            remote = shlex.split(hop)
            self.assertEqual(remote[:-1], ["HISTFILE=/dev/null", "exec", "ssh", "-tt", "ops@tools"])
            client = shlex.split(remote[-1])
            self.assertEqual(client[:6], ["HISTFILE=/dev/null", "exec", "${SHELL:-/bin/sh}",
                                         "-ilc", tui.DB_TOOLS_SCRIPT, "db-session"])
            self.assertEqual(client[6], "db" if command == mysql else "node")
            self.assertEqual(client[7:], shlex.split(command))

    def test_failed_client_stays_on_tools_host(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            for name, script in [("mysql", "exit 1"), ("hostname", "echo tools"),
                                 ("getent", 'test "$3" = known')]:
                path = Path(tmp, name)
                path.write_text("#!/bin/sh\n" + script + "\n")
                path.chmod(0o700)
            for host, result in [("unknown", "failed"), ("known", "succeeded")]:
                proc = subprocess.run(
                    ["sh", "-c", tui.DB_TOOLS_SCRIPT, "db-session", host, "mysql", "-pfake"],
                    input="\n", text=True, capture_output=True,
                    env=dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"]))
                self.assertEqual(proc.returncode, 1)
                self.assertIn(f"Host lookup {result}", proc.stdout)
                self.assertIn("Press Enter to disconnect", proc.stdout)
                self.assertIn("@tools", proc.stdout)
                self.assertNotIn("fake", proc.stdout)

    def test_reject_multiline_credentials(self):
        command = tui.mysql_command("db", 3306, "demo", "fake\nsecret", "orders")
        with self.assertRaisesRegex(ValueError, "line breaks"):
            tui.database_session(([], "tools"), command)

    def test_missing_db_password(self):
        with self.assertRaisesRegex(ValueError, "Missing MySQL password"):
            tui.database_session(([], "tools"), tui.mysql_command("db", 3306, "demo", "", "data"))

    @patch("tui.curses")
    @patch("builtins.print")
    @patch("builtins.input")
    @patch("tui.subprocess.run")
    def test_database_pause_before_redraw(self, run, prompt, output, curses):
        for error in (None, subprocess.CalledProcessError(255, ["az"]), KeyboardInterrupt()):
            run.side_effect = error
            prompt.side_effect = lambda _: curses.reset_prog_mode.assert_not_called()
            tui.interactive_session(curses.window, ["az"], database=True)
            prompt.assert_called_once()
            curses.reset_prog_mode.assert_called_once()
            prompt.reset_mock()
            curses.reset_mock()

    def test_mysql_alias_from_interactive_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp, "bashrc")
            profile.write_text("alias mysql=profile_client\n"
                               "profile_client() { echo profile-ready; }\n")
            result = subprocess.run(
                ["bash", "--noprofile", "--rcfile", str(profile), "-ic",
                 tui.DB_TOOLS_SCRIPT, "db-session", "localhost", "mysql", "--version"],
                input="", text=True, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0)
            self.assertIn("profile-ready", result.stdout)


class VMStatusTests(unittest.TestCase):
    def setUp(self):
        self.env = {"App": [("prod", "repo", "ops@10.0.0.1", None)]}
        self.vm = dict(id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/vm",
                       name="vm", group="rg", state="VM deallocated", private="10.0.0.1", public=None)

    @patch("tui.run_az")
    def test_inventory(self, az):
        import json
        self.env["App"].append(("preprod", "repo2", "10.0.0.1", None))
        az.return_value = json.dumps(self.vm)
        rows, errors = tui.jumphost_inventory(self.env, {
            "jump": ("sub", "rg", "vm", "region", "APP"),
            "unused": ("sub", "rg", "extra", "region", "preprod")})
        self.assertEqual(errors, [])
        self.assertEqual(rows[0][:3], ("App", "10.0.0.1", "sub"))
        az.assert_called_once_with("vm", "show", "--show-details", "--subscription", "sub",
                                   "--resource-group", "rg", "--name", "vm",
                                   "--query", tui.VM_FIELDS, "-o", "json")

    @patch("tui.vm_details")
    def test_application_only_and_public_ip(self, details):
        details.return_value = dict(self.vm, private=None, public="10.0.0.11, 10.0.0.1")
        rows, errors = tui.jumphost_inventory(self.env, {
            "specific": ("sub", "rg", "vm", "region", "App"),
            "general": ("sub", "rg", "wrong", "region", "prod")})
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 1)
        details.assert_called_once_with("--subscription", "sub", "--resource-group", "rg", "--name", "vm")

    @patch("tui.vm_details")
    def test_shared_label_and_ambiguous_ip(self, details):
        hosts = {"a": ("sub", "rg", "vm", "", "App"),
                 "b": ("sub2", "rg", "vm", "", "App")}
        other = dict(self.vm, id="other")
        details.side_effect = [self.vm, dict(other, private="10.0.0.11"), self.vm, other]
        rows, errors = tui.jumphost_inventory(self.env, hosts)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0][2], "sub")
        rows, errors = tui.jumphost_inventory(self.env, hosts)
        self.assertEqual(rows, [])
        self.assertIn("multiple matching", errors[0])

    @patch("tui.run_az")
    def test_unmapped_env_never_scans_azure(self, az):
        rows, errors = tui.jumphost_inventory(self.env, {})
        self.assertEqual(rows, [])
        self.assertIn("fifth field to App.", errors[0])
        az.assert_not_called()

    @patch("tui.vm_details")
    def test_named_target_and_lookup_error(self, details):
        self.env["Other"] = [("dev", "repo", "jump1", None)]
        details.side_effect = [RuntimeError("Access denied"), self.vm]
        rows, errors = tui.jumphost_inventory(self.env, {
            "bad": ("sub", "rg", "bad", "", "App"),
            "jump1": ("sub", "rg", "vm", "", "Other")})
        self.assertIn("Access denied", errors[0])
        self.assertEqual(rows[0][1], "jump1")

    @patch("tui.vm_details")
    def test_ignore_type_and_combined_label(self, details):
        env = {"Uttobi1": [("Prod", "repo", "10.0.0.1", None),
                           ("Preprod", "repo2", "10.0.0.1", None)]}
        hosts = {"prod": ("sub", "rg", "wrong", "", "prod"),
                 "combined": ("sub", "rg", "wrong2", "", "Uttobi1 Prod")}
        rows, errors = tui.jumphost_inventory(env, hosts)
        self.assertFalse(rows)
        self.assertEqual(len(errors), 1)
        details.assert_not_called()
        hosts["shared"] = ("sub", "rg", "vm", "", "Uttobi 1")
        details.return_value = self.vm
        rows, errors = tui.jumphost_inventory(env, hosts)
        self.assertEqual(errors, [])
        self.assertEqual(rows, [("Uttobi1", "10.0.0.1", "sub", self.vm)])
        details.assert_called_once_with("--subscription", "sub", "--resource-group", "rg", "--name", "vm")

    def test_allowed_states(self):
        for state in ("VM running", "VM starting", "VM stopping", "VM deallocating", None):
            self.assertNotIn("Start VM", tui.vm_actions({"state": state}))
        for state in ("VM stopped", "VM deallocated"):
            self.assertIn("Start VM", tui.vm_actions({"state": state}))

    def test_start_flow(self):
        from unittest.mock import Mock
        for outcome in ("start", "cancel", "running", "changed"):
            vm = self.vm.copy()
            row = ("App / prod", "10.0.0.1", "sub", vm)
            current = vm.copy()
            choices = [row, "Start VM"]
            if outcome == "running":
                current["state"] = "VM running"
            elif outcome == "changed":
                current["private"] = "10.0.0.2"
            else:
                choices.append("Cancel" if outcome == "cancel" else "Start vm / rg / sub")
            choices.extend(["Go Back", "Go Back"])
            with patch("tui.jumphost_inventory", return_value=([row], [])), \
                 patch("tui.select_option", side_effect=choices), patch("tui.show_progress"), \
                 patch("tui.display_text") as error, patch("tui.run_az") as az, \
                 patch("tui.vm_details", side_effect=[current, dict(vm, state="VM running")]):
                tui.jumphost_status(Mock(), self.env, {})
                if outcome == "start":
                    az.assert_called_once_with("vm", "start", "--ids", vm["id"], "-o", "none")
                    self.assertEqual(vm["state"], "VM running")
                else:
                    az.assert_not_called()
                self.assertEqual(error.called, outcome == "changed")


class EventTests(unittest.TestCase):
    @patch("tui.display_text")
    @patch("tui.run_az")
    def test_namespace_events(self, az, display):
        az.return_value = """{"items":[
          {"lastTimestamp":"2026-01-02T00:00:00Z","message":"older"},
          {"eventTime":"2026-01-01T00:00:00Z","type":"Warning","reason":"BackOff",
           "involvedObject":{"kind":"Pod","name":"api"},
           "series":{"lastObservedTime":"2026-01-02T00:00:00.500000Z","count":4},"message":"retry"}
        ]}"""
        tui.kubernetes_action(None, "show events", "10.0.0.1", "my ctx", "dev")
        az.assert_called_once_with("ssh", "vm", "--ip", "10.0.0.1", "--",
                                   "kubectl --context 'my ctx' -n dev get events -o json")
        _, title, output = display.call_args.args
        self.assertIn("dev", title)
        self.assertIn("Warning  BackOff  Pod/api  (x4)", output)
        self.assertLess(output.index("retry"), output.index("older"))

    def test_empty_and_invalid_events(self):
        self.assertEqual(tui.format_events('{"items":[]}'), "No events found.")
        with self.assertRaises(RuntimeError):
            tui.format_events("invalid")


class GuiDomainTests(unittest.TestCase):
    @patch("tui.curses")
    @patch("tui.webbrowser.open_new_tab")
    @patch("tui.select_option", side_effect=["Grafana", "Team A", "PROD", "Go Back", "Exit"])
    def test_grafana_links(self, select, browser, curses):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "config.ini")
            path.write_text("[environments]\n[grafana]\nTeam A = https://demo.example.org/d/a?var=x%20y\n"
                            "PROD = http://localhost:3000\ninvalid = file:///tmp/a\n")
            with patch.object(tui, "CONFIG_FILE", str(path)):
                tui.main(curses.window)
        self.assertIn("Grafana", select.call_args_list[0].args[2])
        self.assertEqual(select.call_args_list[1].args[2], ["Team A", "PROD"])
        self.assertEqual([call.args[0] for call in browser.call_args_list],
                         ["https://demo.example.org/d/a?var=x%20y", "http://localhost:3000"])


    @patch("tui.curses")
    @patch("tui.show_progress")
    @patch("tui.clone_or_pull_repo", return_value="repo")
    @patch("tui.find_kubernetes_namespaces", return_value=["dev", "prod"])
    @patch("tui.namespace_state")
    @patch("tui.webbrowser.open_new_tab")
    @patch("tui.select_option")
    def test_confluence_search(self, select, browser, *_):
        select.side_effect = ["App", ("dev", "repo", "jump", None), "orders-api", "Confluence",
                              "Go Back", "prod", "Confluence", "Go Back", "Go Back", "Exit"]
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "config.ini")
            path.write_text("[environments]\nenv1 = App, dev, repo, jump\n"
                            "[confluence]\nsearch_url = https://example.org/wiki/search?text={namespace}\n")
            with patch.object(tui, "CONFIG_FILE", str(path)):
                tui.main(tui.curses.window)
        self.assertIn("Confluence", select.call_args_list[3].args[2])
        self.assertEqual([call.args[0] for call in browser.call_args_list],
                         ["https://example.org/wiki/search?text=orders-api",
                          "https://example.org/wiki/search?text=prod"])

    @patch("tui.curses")
    @patch("tui.show_progress")
    @patch("tui.clone_or_pull_repo", return_value="repo")
    @patch("tui.find_kubernetes_namespaces", return_value=["dev", "prod"])
    @patch("tui.namespace_state")
    @patch("tui.webbrowser.open_new_tab")
    @patch("tui.select_option")
    def test_shared_gui_by_namespace(self, select, browser, *_):
        select.side_effect = ["App", ("dev", "repo", "jump", None), "dev", "shared GUI",
                              "Go Back", "prod", "Go Back", "Go Back", "Exit"]
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo, "config.ini")
            path.write_text("[environments]\nenv1 = App, dev, repo, jump\n"
                            "[shared-ui]\ndev = https://shared.example.org\n")
            with patch.object(tui, "CONFIG_FILE", str(path)):
                tui.main(tui.curses.window)
        menus = [c.args[2] for c in select.call_args_list if c.args[1] == "select an option"]
        self.assertEqual(menus[0][-2:], ["GUI", "shared GUI"])
        self.assertNotIn("shared GUI", menus[-1])
        self.assertNotIn("Confluence", menus[-1])
        browser.assert_called_once_with("https://shared.example.org")


    def test_scoped_deployments(self):
        with tempfile.TemporaryDirectory() as repo:
            folder = Path(repo, "dev")
            folder.mkdir()
            (folder / "deployment.yaml").write_text("""
kind: Deployment
spec:
  template:
    spec:
      containers:
      - name: api
        env:
        - name: FQDN_WHITELIST
          value: " B.example.org, a.example.org, ,b.example.org.,*.test.org,https://bad.org,bad.org/path"
      - name: ui
        env:
        - {name: FQDN_WHITELIST, value: 'orders.example.org'}
---
kind: Deployment
metadata: {namespace: prod}
spec:
  template:
    spec:
      containers:
      - env:
        - {name: FQDN_WHITELIST, value: prod.example.org}
""")
            (Path(repo) / "app.yml").write_text("""
kind: Deployment
metadata: {namespace: dev}
spec:
  template:
    spec:
      containers:
      - env:
        - {name: FQDN_WHITELIST, value: alt.example.org}
      - env:
        - {name: FQDN_WHITELIST, valueFrom: {secretKeyRef: {name: ref}}}
""")
            self.assertEqual(tui.gui_domains(repo, "dev"), [
                "a.example.org", "alt.example.org", "b.example.org", "orders.example.org"])
            self.assertEqual(tui.gui_domains(repo, "prod"), ["prod.example.org"])
            self.assertEqual(tui.gui_domains(repo, "other"), [])

    @patch("tui.show_progress")
    @patch("tui.display_text")
    @patch("tui.webbrowser.open_new_tab")
    @patch("tui.select_option", side_effect=["app.example.org", "Go Back"])
    @patch("tui.gui_domains", return_value=["app.example.org"])
    def test_open_browser(self, domains, select, browser, display, progress):
        tui.gui_menu(None, "repo", "dev")
        browser.assert_called_once_with("https://app.example.org")
        display.assert_not_called()
        browser.return_value = False
        select.side_effect = ["app.example.org", "Go Back"]
        tui.gui_menu(None, "repo", "dev")
        self.assertIn("https://app.example.org", display.call_args.args[-1])
