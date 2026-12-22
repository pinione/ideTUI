import argparse
import sys
import ipaddress
import webbrowser
import time
import tempfile
import curses
import configparser
import os
import subprocess
import re
import yaml  # Requires PyYAML installed
import shlex
from urllib.parse import quote, unquote, urlsplit
import json
import textwrap
from collections import defaultdict

import kube

CONFIG_FILE = "config.ini"
FORWARD_AGENT = False
BASE_DIR = os.path.expanduser("~/env_repos")  # Base directory for repositories

class DesktopPort:
    """Marker for a desktop front end using the same controller as curses."""


def safe_addstr(win, y, x, string, attr=curses.A_NORMAL):
    """Safely adds a string to a curses window, ignoring errors if text doesn't fit."""
    try:
        win.addstr(y, x, string, attr)
    except curses.error:
        pass

def strip_credentials(url):
    """Strips username and password from a URL."""
    if "://" not in url:
        return url
    url = re.split(r"[?#]", url, maxsplit=1)[0]
    return re.sub(r"^(\w+://)[^/\s]*@", r"\1", url)

def load_config():
    """
    Loads the [environments] section.
    Each line must have: env name, env type, git repo, jumphost, kubectl context (optional)
    """
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG_FILE)
    global FORWARD_AGENT
    warnings = []
    try:
        FORWARD_AGENT = config.getboolean("ssh", "forward_agent", fallback=False)
    except ValueError:
        FORWARD_AGENT = False
        warnings.append("Invalid [ssh] forward_agent. Use true or false. Agent forwarding was not requested.")
    environments = defaultdict(list)
    if "environments" in config:
        for key, value in config["environments"].items():
            parts = [p.strip() for p in value.split(",")]
            if len(parts) < 4 or not all(parts[:4]):
                warnings.append(f"Warning: skipped [environments] {key}. Expected name, type, git repo, jump host[, context].")
            else:
                env_name, env_type, git_repo, jumphost = parts[:4]
                context = parts[4] if len(parts) >= 5 and parts[4] != "" else None
                environments[env_name].append((env_type, git_repo, jumphost, context))
    else:
        warnings.append("Warning: missing config file or [environments] section.")
    return environments, warnings

def load_jump_hosts():
    """
    Loads the [jump-hosts] section.
    Each jump host is defined with: subscription, resourcegroup, vm name, region, optional environment.
    Returns a dictionary mapping jump host key to a tuple.
    """
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG_FILE)
    jump_hosts = {}
    if "jump-hosts" in config:
        for key, value in config["jump-hosts"].items():
            parts = [p.strip() for p in value.split(",")]
            if len(parts) >= 5:
                subscription, resourcegroup, vm_name, localization, environment = parts[:5]
                jump_hosts[key] = (subscription, resourcegroup, vm_name, localization, environment)
            elif len(parts) >= 4:
                subscription, resourcegroup, vm_name, localization = parts[:4]
                jump_hosts[key] = (subscription, resourcegroup, vm_name, localization, "")
    return jump_hosts

def get_external_ip():
    """Retrieves your external IP address using curl."""
    try:
        result = subprocess.run("curl -s v2.com7.pl/IP/", shell=True, check=True, text=True, stdout=subprocess.PIPE)
        ip = result.stdout.strip()
        return ip
    except subprocess.CalledProcessError:
        return None

def build_jit_payload(jump_params, external_ip):
    """
    Constructs a JSON payload for initiating JIT access.
    Port number is set to 22.
    """
    subscription, resourcegroup, vm_name, localization, _ = jump_params
    vm_id = f"/subscriptions/{subscription}/resourceGroups/{resourcegroup}/providers/Microsoft.Compute/virtualMachines/{vm_name}"
    payload = {
        "virtualMachines": [
            {
                "id": vm_id,
                "ports": [
                    {
                        "number": 22,
                        "duration": "PT1H",
                        "allowedSourceAddressPrefix": external_ip
                    }
                ]
            }
        ],
        "justification": "testing a new version of the product"
    }
    return payload

def run_jit(jump_params, external_ip):
    """
    Uses az rest to initiate JIT access.
    Returns the command and its output.
    """
    subscription, resourcegroup, vm_name, localization, _ = jump_params
    url = (f"https://management.azure.com/subscriptions/{subscription}/resourceGroups/{resourcegroup}/"
           f"providers/Microsoft.Security/locations/{localization}/jitNetworkAccessPolicies/default/initiate"
           "?api-version=2020-01-01")
    payload = build_jit_payload(jump_params, external_ip)
    payload_json = json.dumps(payload)
    az_cmd = f"az rest --method POST --url \"{url}\" --body '{payload_json}'"
    try:
        result = subprocess.run(az_cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE)
        return az_cmd, result.stdout.strip()
    except subprocess.CalledProcessError as e:
        return az_cmd, f"Error executing az rest: {e}"

ACTIVE_SCOPE = None


def draw_title(stdscr, title):
    width = max(1, stdscr.getmaxyx()[1] - 1)
    row = 0
    if ACTIVE_SCOPE:
        app, kind, namespace, context = ACTIVE_SCOPE
        prod = kind.lower() in ("prod", "production")
        header = f"{kind.upper()}  {app}  |  {namespace}  |  {context or 'current context'}"
        attr = curses.A_BOLD | (curses.color_pair(1) if prod else 0)
        safe_addstr(stdscr, row, 0, header[:width], attr)
        row += 1
    safe_addstr(stdscr, row, 0, title[:width], curses.A_BOLD | curses.A_UNDERLINE)
    return row + 1


def select_option(stdscr, title, options, get_label, include_back=False, include_exit=False, search_enabled=False, skip_items=None, initial=None):
    """
    Displays a scrollable selection menu.
    Optional parameter skip_items is a list of items that are visible but not selectable.
    """
    if isinstance(stdscr, DesktopPort):
        return stdscr.select(title, options, get_label, include_back, include_exit, skip_items, initial)
    skip_items = skip_items or []
    curses.curs_set(0)
    stdscr.clear()
    stdscr.refresh()
    original_options = options[:]
    if include_back and "Go Back" not in original_options:
        original_options.insert(0, "Go Back")
    if include_exit and "Exit" not in original_options:
        original_options.append("Exit")
    filtered_options = original_options
    search_query = ""
    current_row = original_options.index(initial) if initial in original_options else 0
    scroll_pos = 0

    def label_for(item):
        return item if item in ("Go Back", "Exit") else get_label(item)

    while True:
        stdscr.erase()
        rows, width = stdscr.getmaxyx()
        top = draw_title(stdscr, title)
        if search_enabled:
            safe_addstr(stdscr, top, 1, f"Search: {search_query}_"[:width-2], curses.A_DIM)
        top += 1
        max_visible_items = max(1, rows - top - 1)
        if current_row >= scroll_pos + max_visible_items:
            scroll_pos = current_row - max_visible_items + 1
        elif current_row < scroll_pos:
            scroll_pos = current_row
        visible_options = filtered_options[scroll_pos:scroll_pos + max_visible_items]
        for idx, option in enumerate(visible_options):
            label = label_for(option)[:max(1, width - 5)]
            line_pos = idx + top
            if scroll_pos + idx == current_row:
                safe_addstr(stdscr, line_pos, 2, f"> {label}", curses.A_REVERSE)
            else:
                safe_addstr(stdscr, line_pos, 2, f"  {label}")
        stdscr.refresh()
        key = stdscr.getch()
        if key == 27 and original_options[0] == "Cancel":
            return "Cancel"
        if (key == 27 or (key in (ord("q"), ord("Q")) and not search_enabled)) and include_back:
            return "Go Back"
        if key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            while filtered_options[current_row] in skip_items and current_row > 0:
                current_row -= 1
        elif key == curses.KEY_DOWN and current_row < len(filtered_options) - 1:
            current_row += 1
            while filtered_options[current_row] in skip_items and current_row < len(filtered_options) - 1:
                current_row += 1
        elif key in [curses.KEY_ENTER, 10, 13]:
            if filtered_options[current_row] in skip_items:
                continue
            return filtered_options[current_row]
        elif search_enabled and (32 <= key <= 126):
            search_query += chr(key)
            filtered_options = [opt for opt in original_options if search_query.lower() in label_for(opt).lower()]
            if not filtered_options:
                filtered_options = original_options
                search_query = ""
            current_row = 0
            scroll_pos = 0
        elif search_enabled and key in [curses.KEY_BACKSPACE, 127, 8]:
            search_query = search_query[:-1]
            filtered_options = [opt for opt in original_options if search_query.lower() in label_for(opt).lower()]
            if not filtered_options:
                filtered_options = original_options
                search_query = ""
            current_row = 0
            scroll_pos = 0

def clone_or_pull_repo(env_name, env_type, git_repo):
    """Stop before scanning if Git fails or the checkout belongs to another repo."""
    env_dir = os.path.join(BASE_DIR, f"{env_name}_{env_type}")
    operation = "prepare directory"
    details = f"Repository: {strip_credentials(git_repo)}\nDirectory: {env_dir}"

    def git(*args):
        return subprocess.run(
            ["git", *args], check=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace",
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        ).stdout

    try:
        os.makedirs(BASE_DIR, exist_ok=True)
        if os.path.exists(env_dir):
            if not os.path.exists(os.path.join(env_dir, ".git")):
                raise RuntimeError(f"Error: destination exists without .git.\n{details}")
            operation = "config --get remote.origin.url"
            origin = git("-C", env_dir, "config", "--get", "remote.origin.url").strip()
            if strip_credentials(origin) != strip_credentials(git_repo):
                raise RuntimeError(
                    f"Error: existing origin differs from config.ini. Pull skipped.\n"
                    f"{details}\nExisting origin: {strip_credentials(origin)}"
                )
            operation = "pull"
            git("-C", env_dir, "pull")
        else:
            operation = "clone"
            git("clone", "--", git_repo, env_dir)
    except subprocess.CalledProcessError as exc:
        output = exc.stdout or "No output from Git."
        output = re.sub(r"(\w+://)[^/\s]*@", r"\1", output)
        output = re.sub(r"(\w+://[^\s?#]+)[?#][^\s]*", r"\1", output)
        raise RuntimeError(
            f"Error: git {operation} failed (exit {exc.returncode}).\n{details}\n\n{output}"
        ) from None
    except OSError as exc:
        raise RuntimeError(f"Error during {operation}: {exc}\n{details}") from None
    return env_dir

def find_kubernetes_namespaces(repo_dir):
    """Scans the repository for Kubernetes Namespace YAML files."""
    namespaces = set()
    for root, _, files in os.walk(repo_dir):
        for file in files:
            if file.endswith(".yaml") or file.endswith(".yml"):
                file_path = os.path.join(root, file)
                try:
                    with open(file_path, "r", encoding="utf-8") as yaml_file:
                        docs = list(yaml.safe_load_all(yaml_file))
                        for doc in docs:
                            if isinstance(doc, dict) and doc.get("kind") == "Namespace":
                                metadata = doc.get("metadata", {})
                                if "name" in metadata:
                                    namespaces.add(metadata["name"])
                except Exception:
                    pass
    return sorted(namespaces)

def find_application_conf(repo_dir, namespace):
    """Searches all subdirectories for application.conf files that belong to the namespace."""
    for root, _, files in os.walk(repo_dir):
        if "application.conf" not in files:
            continue
        rel_path = os.path.relpath(root, repo_dir)
        path_parts = rel_path.split(os.sep)
        if namespace in path_parts:
            return os.path.join(root, "application.conf")
    return None

def find_smdp_yaml(repo_dir, namespace):
    """Searches all subdirectories for smdp.yaml files that belong to the namespace."""
    for root, _, files in os.walk(repo_dir):
        if "smdp.yaml" not in files:
            continue
        rel_path = os.path.relpath(root, repo_dir)
        path_parts = rel_path.split(os.sep)
        if namespace in path_parts:
            return os.path.join(root, "smdp.yaml")
    return None

def parse_smdp_yaml(conf_path):
    """Parses smdp.yaml to extract environment variables."""
    try:
        with open(conf_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        env_dict = {}
        if ("spec" in data and "template" in data["spec"] and
            "spec" in data["spec"]["template"] and
            "containers" in data["spec"]["template"]["spec"]):
            containers = data["spec"]["template"]["spec"]["containers"]
            if containers and isinstance(containers, list):
                env_list = containers[0].get("env", [])
                for item in env_list:
                    if "name" in item and "value" in item:
                        env_dict[item["name"]] = item["value"]
        return env_dict
    except Exception:
        return {}

def mysql_command(host, port, username, password, database):
    args = ["mysql", "-h", str(host), "-P", str(port), "-u", str(username), f"-p{password}"]
    if database:
        args.extend(["-D", str(database)])
    return shlex.join(args)


def deployment_mysql_command(env):
    missing = [key for key in ("DB_URL", "DB_USERNAME", "DB_PASSWORD")
               if env.get(key) in (None, "")]
    if missing:
        return "Missing or indirect values (valueFrom): " + ", ".join(missing)
    url = str(env["DB_URL"]).strip()
    url = re.sub(r"^(?:jdbc:|r2dbcs?:(?:pool:)?)(?=(?:mysql|mariadb)://)", "",
                 url, flags=re.IGNORECASE)
    try:
        parts = urlsplit(url if "://" in url else "//" + url)
        if parts.scheme not in ("", "mysql", "mariadb") or not parts.hostname:
            raise ValueError
        port = parts.port or 3306
    except ValueError:
        return "Invalid DB_URL. Expected mysql://host[:port]/database with optional jdbc:, r2dbc: or r2dbcs:pool: prefix"
    return mysql_command(parts.hostname, port, env["DB_USERNAME"], env["DB_PASSWORD"],
                         unquote(parts.path.lstrip("/")))


def deployment_environments(repo_dir, namespace, *, scan_all=False):
    """Keep each container's credentials together, including multi-document manifests."""
    standard = {"deployment.yaml", "deployment.yml"}
    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = [name for name in dirs if name != ".git"]
        for filename in sorted(files):
            if filename not in standard and not (scan_all and filename.endswith((".yaml", ".yml"))):
                continue
            path = os.path.join(root, filename)
            if scan_all and os.path.islink(path):
                continue
            in_namespace = namespace in os.path.relpath(root, repo_dir).split(os.sep)
            try:
                with open(path, encoding="utf-8") as stream:
                    for doc in yaml.safe_load_all(stream):
                        if not isinstance(doc, dict) or doc.get("kind", "Deployment" if filename in standard else None) != "Deployment":
                            continue
                        metadata = doc.get("metadata") or {}
                        ns = metadata.get("namespace")
                        if (ns and ns != namespace) or (not ns and not in_namespace):
                            continue
                        containers = doc.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
                        for container in containers:
                            env = {item["name"]: item.get("value") for item in container.get("env") or []
                                   if isinstance(item, dict) and "name" in item}
                            label = container.get("name", "container")
                            yield f"{path} ({label})", env
            except (OSError, yaml.YAMLError, UnicodeError, AttributeError, TypeError):
                if in_namespace:
                    yield path, None


def deployment_mysql_records(repo_dir, namespace):
    for label, env in deployment_environments(repo_dir, namespace):
        if env is None:
            yield label, "Cannot read deployment configuration."
        elif "DB_URL" in env:
            yield label, deployment_mysql_command(env)


def gui_domains(repo_dir, namespace):
    domains = set()
    for _, env in deployment_environments(repo_dir, namespace, scan_all=True):
        value = (env or {}).get("FQDN_WHITELIST")
        if not isinstance(value, str):
            continue
        for item in value.split(","):
            host = item.strip().lower().removesuffix(".")
            labels = host.split(".")
            if (len(host) <= 253 and len(labels) >= 2 and not labels[-1].isdigit()
                    and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                            for part in labels)):
                domains.add(host)
    return sorted(domains)


def gui_menu(stdscr, repo_dir, namespace):
    show_progress(stdscr, "Reading FQDN_WHITELIST from deployments...")
    domains = gui_domains(repo_dir, namespace)
    if not domains:
        display_text(stdscr, "GUI", f"No valid domains in FQDN_WHITELIST for {namespace}. "
                     "Check literal env values in Deployment YAML. valueFrom is not resolved.")
        return
    while True:
        host = select_option(stdscr, "GUI / " + namespace, domains, str,
                             include_back=True, search_enabled=True)
        if host == "Go Back":
            return
        open_gui_url(stdscr, "https://" + host)


def open_gui_url(stdscr, url):
    try:
        if webbrowser.open_new_tab(url):
            return
    except (webbrowser.Error, OSError):
        pass
    display_text(stdscr, "Browser unavailable", f"Could not open the default browser. Open {url} manually.")


def load_web_links(section, schemes=("https",)):
    config = configparser.ConfigParser(interpolation=None)
    if section == "grafana":
        config.optionxform = str
    config.read(CONFIG_FILE)
    links = {}
    if section not in config:
        return links
    for name, url in config[section].items():
        try:
            parts = urlsplit(url)
            if (parts.scheme in schemes and parts.hostname and parts.username is None
                    and not any(c.isspace() for c in url)):
                _ = parts.port  # Reject malformed ports before opening the browser.
                links[name] = url
        except ValueError:
            continue
    return links


def deployment_mysql_entries(repo_dir, namespace):
    for label, command in deployment_mysql_records(repo_dir, namespace):
        yield f"{label}\n{command}"


def first_contact_point(tokens, env):
    """Select the first usable IP and optional native transport port."""
    values = iter(tokens)
    first = next(values, None)
    if first != "[":
        values = [first] if first else []
    for token in values:
        if token in ("]", "}"):
            break
        if token.startswith(("//", "#")) or token == ",":
            continue
        if token.startswith('"'):
            value = json.loads(token)
        elif token.startswith("${"):
            value = str(env.get(token[2:-1].lstrip("?"), ""))
        else:
            value = token
        for item in value.split(","):
            address = item.strip()
            port = None
            if address.startswith("[") or address.count(":") == 1:
                host, _, suffix = address.rpartition(":")
                if address.endswith("]"):
                    host = address
                elif suffix.isascii() and suffix.isdigit() and len(suffix) <= 5 and 1 <= int(suffix) <= 65535:
                    port = suffix
                else:
                    continue
                address = host.strip("[]")
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                continue
            if not ip.is_loopback and not ip.is_unspecified:
                return str(ip), port
    return None


def cassandra_settings(content, env):
    """Read scalar Cassandra settings, preserving nested blocks and substitutions."""
    aliases = {"hosts": "host", "host1": "host", "user": "username",
               "passwd": "password", "pass": "password", "pwd": "password"}
    fields = {"host", "port", "keyspace", "username", "password"}
    settings = {}
    for key, value in env.items():
        if key.startswith("CASSANDRA_") and value is not None:
            name = key[len("CASSANDRA_"):].lower()
            name = aliases.get(name, name)
            if name in fields:
                settings[name] = str(value)

    # Consume strings and variable references as single tokens so their braces
    # never change the section depth.
    tokens = re.findall(
        r'"(?:\\.|[^"\\])*"|\$\{[^}]*\}|//[^\n]*|#[^\n]*|\d+(?:\.\d+){3}:\d+|[{}=:,\[\]]|[^\s{}=:,\[\]#"]+',
        content)
    stack = []
    contact_point = None
    for i, token in enumerate(tokens):
        if token == "{":
            j = i - 1
            if j >= 0 and tokens[j] in ("=", ":"):
                j -= 1
            stack.append(tokens[j].strip('"').lower() if j >= 0 else "")
        elif token == "}" and stack:
            stack.pop()
        elif token in ("=", ":") and 0 < i < len(tokens) - 1:
            path = ".".join(stack + [tokens[i-1].strip('"').lower()]).split(".")
            if path[-3:] == ["datastax-java-driver", "basic", "contact-points"]:
                contact_point = first_contact_point(tokens[i+1:], env)
                continue
            key = aliases.get(path[-1], path[-1])
            driver_credentials = (
                len(path) >= 4 and path[-4] == "datastax-java-driver"
                and path[-3] in ("advance", "advanced")
                and path[-2] == "auth-provider"
                and key in ("username", "password")
            )
            if "cassandra" not in path[:-1] and not driver_credentials:
                continue
            raw = tokens[i+1]
            if key not in fields or raw.startswith(("{", "#", "//")):
                continue
            if raw.startswith('"'):
                value = json.loads(raw)
            elif raw.startswith("${"):
                value = env.get(raw[2:-1].lstrip("?"))
            else:
                value = raw
            if value is not None and value != "":
                settings[key] = str(value)
    if contact_point:
        settings["host"], port = contact_point
        if port:
            settings["port"] = port
    elif "host" in settings:
        settings["host"] = settings["host"].split(",")[0].strip()
    return settings


def cassandra_command(settings):
    missing = [key for key in ("username", "password") if not settings.get(key)]
    if missing:
        return ("Missing Cassandra " + ", ".join(missing) +
                ". Check application.conf and smdp.yaml (valueFrom references are not resolved).")
    if not settings.get("host") or settings["host"].lower() == "localhost":
        return "Missing Cassandra host. Check datastax-java-driver.basic.contact-points in application.conf."
    args = ["cqlsh", settings["host"], settings.get("port", "9042"),
            "-u", settings["username"], "-p", settings["password"]]
    if settings.get("keyspace"):
        args.extend(["-k", settings["keyspace"]])
    return shlex.join(args)


def run_az(*args):
    try:
        result = subprocess.run(["az", *args], check=True, capture_output=True,
                                text=True, errors="replace")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip() or (exc.stdout or "").strip()
        raise RuntimeError(f"Azure CLI error (exit {exc.returncode})\n{detail}") from None
    except OSError as exc:
        raise RuntimeError(f"Cannot run Azure CLI: {exc}") from None
    return result.stdout.strip()


VM_FIELDS = "{id:id,name:name,group:resourceGroup,state:powerState,public:publicIps,private:privateIps}"


def vm_details(*selector):
    return json.loads(run_az("vm", "show", "--show-details", *selector,
                             "--query", VM_FIELDS, "-o", "json"))


def vm_ips(vm):
    return {ip.strip() for field in ("private", "public")
            for ip in (vm.get(field) or "").split(",") if ip.strip()}


def environment_key(value):
    return re.sub(r"\s+", "", value.casefold())


def jumphost_inventory(environments, jump_hosts):
    """Match environment labels locally, then query only configured VM identities."""
    by_environment = defaultdict(list)
    for key, (_, _, _, _, environment) in jump_hosts.items():
        if environment:
            by_environment[environment_key(environment)].append(key)

    cache, grouped, errors = {}, {}, []
    for app, entries in environments.items():
        targets = dict.fromkeys(entry[2].rsplit("@", 1)[-1].lower() for entry in entries)
        for target in targets:
            named = target in jump_hosts
            candidates = by_environment.get(environment_key(app), [])
            if not candidates:
                errors.append(f"{app} ({target}): no matching [jump-hosts] entry. "
                              f"Set its fifth field to {app}.")
                continue

            matches = {}
            found_vm = False
            for key in candidates:
                sub, group, name, _, _ = jump_hosts[key]
                identity = (sub.casefold(), group.casefold(), name.casefold())
                if identity not in cache:
                    try:
                        cache[identity] = vm_details("--subscription", sub, "--resource-group", group,
                                                     "--name", name)
                    except (RuntimeError, ValueError) as exc:
                        errors.append(f"{key} ({sub}/{group}/{name}): {exc}")
                        cache[identity] = None
                vm = cache[identity]
                if not vm:
                    continue
                found_vm = True
                if (key == target if named else target in vm_ips(vm)):
                    matches[vm["id"]] = (sub, vm)

            if len(matches) > 1:
                errors.append(f"{app} ({target}): multiple matching VMs. Use an explicit "
                              "[jump-hosts] key in the fourth environment field.")
            elif matches:
                sub, vm = next(iter(matches.values()))
                labels = grouped.setdefault((target, sub, vm["id"]), ([], vm))[0]
                labels.append(app)
            elif found_vm:
                errors.append(f"{app}: target {target} does not match the key or IP "
                              "of the configured VM(s). Check config.ini or use a jump host key.")
    rows = [(", ".join(labels), target, sub, vm)
            for (target, sub, _), (labels, vm) in grouped.items()]
    return rows, errors


def vm_label(row):
    if isinstance(row, str):
        return row
    label, target, sub, vm = row
    return (f"{vm.get('state') or 'Unknown'} | {label} | {target} | {vm['name']} "
            f"| {sub} / {vm['group']}")


def vm_actions(vm):
    actions = ["Refresh status"]
    if vm.get("state") in ("VM stopped", "VM deallocated"):
        actions.append("Start VM")
    return actions


def show_progress(stdscr, message):
    if isinstance(stdscr, DesktopPort):
        return stdscr.progress(message)
    stdscr.clear()
    draw_title(stdscr, message)
    stdscr.refresh()


def jumphost_status(stdscr, environments, jump_hosts):
    if not environments:
        display_text(stdscr, "jumphost status", "No environments configured.")
        return
    while True:
        show_progress(stdscr, "Checking Azure VM power states...")
        try:
            rows, errors = jumphost_inventory(environments, jump_hosts)
        except (RuntimeError, ValueError) as exc:
            display_text(stdscr, "Azure VM lookup failed", str(exc))
            return
        options = rows + ["Refresh all"]
        if errors:
            options.insert(0, f"Lookup problems ({len(errors)})")
        while True:
            row = select_option(stdscr, "jumphost status", options, vm_label,
                                include_back=True, search_enabled=True)
            if row == "Go Back":
                return
            if row == "Refresh all":
                break
            if isinstance(row, str):
                display_text(stdscr, "Azure VM lookup", "\n\n".join(errors))
                continue
            _, target, sub, vm = row
            while True:
                action = select_option(stdscr, vm_label(row), vm_actions(vm), str, include_back=True)
                if action == "Go Back":
                    break
                try:
                    show_progress(stdscr, f"Checking {vm['name']}...")
                    current = vm_details("--ids", vm["id"])
                    vm.update(current)
                    if action == "Start VM" and action in vm_actions(vm):
                        if target not in jump_hosts and target not in vm_ips(vm):
                            raise RuntimeError("VM address changed. Refresh all before starting.")
                        choice = f"Start {vm['name']} / {vm['group']} / {sub}"
                        confirm = select_option(stdscr, f"Start VM for {target}? {vm['id']}",
                                                ["Cancel", choice], str)
                        if confirm != choice:
                            continue
                        show_progress(stdscr, f"Starting {vm['name']}...")
                        run_az("vm", "start", "--ids", vm["id"], "-o", "none")
                        vm["state"] = "Start requested"
                        vm.update(vm_details("--ids", vm["id"]))
                except (RuntimeError, ValueError) as exc:
                    display_text(stdscr, "Azure VM error", str(exc))


def resolve_jump_host(key, jump_hosts):
    if key not in jump_hosts:
        return key.rsplit("@", 1)[-1]
    subscription, group, name, _, _ = jump_hosts[key]
    addresses = run_az("vm", "show", "--show-details", "--subscription", subscription,
                       "--resource-group", group, "--name", name,
                       "--query", "publicIps || privateIps", "-o", "tsv")
    if not addresses or addresses == "None":
        raise RuntimeError(f"No IP address found for VM {name}.")
    return addresses.split(",")[0].strip()


def kubectl_command(context, namespace, *args):
    command = ["kubectl"]
    if context:
        command.extend(["--context", context])
    command.extend(["-n", namespace, *args])
    return shlex.join(command)


def azure_ssh_options(*args):
    """Pass OpenSSH arguments after a single Azure CLI separator."""
    options = ["-A"] if FORWARD_AGENT else []
    options.extend(args)
    return ["--", *options] if options else []


def run_kubectl(host, context, namespace, *args):
    return run_az("ssh", "vm", "--ip", host, *azure_ssh_options(kubectl_command(context, namespace, *args)))


def format_events(output):
    try:
        events = json.loads(output or '{"items": []}')["items"]
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("Cannot read Kubernetes events as JSON.") from exc

    def last_seen(event):
        return ((event.get("series") or {}).get("lastObservedTime")
                or event.get("lastTimestamp") or event.get("eventTime")
                or event.get("metadata", {}).get("creationTimestamp") or "")

    lines = []
    for event in sorted(events, key=lambda item: last_seen(item).rstrip("Z"), reverse=True):
        obj = event.get("involvedObject") or event.get("regarding") or {}
        count = (event.get("series") or {}).get("count") or event.get("count") or 1
        lines.append(f"{last_seen(event)}  {event.get('type', '')}  {event.get('reason', '')}  "
                     f"{obj.get('kind', '?')}/{obj.get('name', '?')}  (x{count})\n"
                     f"{event.get('message') or event.get('note') or ''}")
    return "\n\n".join(lines) or "No events found."


def health_report(host, context, namespace):
    # Mark each result and status separately, so a denied read doesn't hide the others.
    parts = []
    for name, args in kube.HEALTH_READS.items():
        cmd = kubectl_command(context, namespace, *args)
        parts.append(f"{cmd} 2>&1; printf '\\n__END_{name}__%s\\n' \"$?\"")
    output = run_az("ssh", "vm", "--ip", host, *azure_ssh_options("; ".join(parts)))
    data, errors = {}, []
    for name in kube.HEALTH_READS:
        block, marker, output = output.partition(f"__END_{name}__")
        if not marker:
            raise RuntimeError(f"Incomplete dashboard response at {name}.")
        code, _, output = output.partition("\n")
        if code.strip() != "0":
            errors.append(f"Warning  {name} unavailable: {block.strip()}")
            continue
        try:
            data[name] = block.strip() if name == "Usage" else json.loads(block)["items"]
        except (ValueError, KeyError, TypeError):
            errors.append(f"Warning  Invalid {name} response")
    return kube.dashboard(data, errors)


def kubernetes_action(stdscr, action, host, context, namespace):
    def execute(*args):
        return run_kubectl(host, context, namespace, *args)

    def stream(*args):
        cmd = kubectl_command(context, namespace, *args)
        interactive_session(stdscr, ["az", "ssh", "vm", "--ip", host, *azure_ssh_options("-tt", cmd)])

    def view(title, loader):
        display_text(stdscr, title, loader(), reload_view=loader, auto_seconds=5 if action == "rollout status" else 0)

    def choose(resource):
        listing = execute("get", resource, "-o", "custom-columns=NAME:.metadata.name", "--no-headers")
        names = [name.strip() for name in listing.splitlines() if name.strip()]
        if not names:
            display_text(stdscr, action, f"No {resource}s found.")
            return None
        name = select_option(stdscr, f"select a {resource}", names, str.lower,
                             include_back=True, search_enabled=True)
        return None if name == "Go Back" else name

    if action == "Health dashboard":
        def load():
            return health_report(host, context, namespace)
        while True:
            key = display_text(stdscr, action, load(), reload_view=load, dashboard=True)
            if key not in ("l", "d"):
                return
            kubernetes_action(stdscr, "show logs" if key == "l" else "describe pod", host, context, namespace)
    if action in kube.LISTS:
        title = action + (" (cluster-wide)" if action in ("PV", "storage classes") else "")
        view(title, lambda: execute(*kube.LISTS[action]) or "No resources found.")
        return
    if action in ("show events", "warning events"):
        filters = ["--field-selector=type=Warning"] if action == "warning events" else []
        view(f"Events / {namespace} (newest first)",
             lambda: format_events(execute("get", "events", *filters, "-o", "json")))
        return
    if action == "live events":
        return stream("get", "events", "--watch")
    if action == "show images":
        def images():
            items = json.loads(execute("get", "deployments", "-o", "json"))["items"]
            return "\n".join(f"{key[6:]}  {value}" for key, value in kube.snapshot(items).items()
                             if key.startswith("Image ")) or "No images found."
        return view(action, images)

    if action in kube.GROUPS["Deployments"]:
        resource = "deployment"
    elif action in kube.GROUPS["Jobs & CronJobs"]:
        resource = "job" if action in ("job logs", "describe job") else "cronjob"
    else:
        resource = {"config map YAML": "configmap", "secret keys": "secret"}.get(action, "pod")
    name = choose(resource)
    if not name:
        return
    ref = f"{resource}/{name}"
    title = f"{action} / {name}"
    if action in ("show logs", "previous logs", "live logs", "exec bash", "exec sh"):
        container = []
        names = execute("get", "pod", name, "-o",
                        "jsonpath={.spec.containers[*].name} {.spec.initContainers[*].name} {.spec.ephemeralContainers[*].name}").split()
        if len(names) > 1:
            selected = select_option(stdscr, "select container", names, str, include_back=True)
            if selected == "Go Back":
                return
            container = ["-c", selected]
            title += " / " + selected
        if action.startswith("exec"):
            return stream("exec", "-it", name, *container, "--", "/bin/" + action.split()[1])
        if action == "live logs":
            return stream("logs", "-f", name, *container)
        flags = ["--previous"] if action == "previous logs" else []
        return view(title, lambda: execute("logs", name, *container, *flags) or "No logs.")
    if action == "job logs":
        return view(title, lambda: execute("logs", ref, "--all-containers=true"))
    if action.startswith("describe"):
        return view(title, lambda: execute("describe", resource, name))
    if action in ("pod YAML", "config map YAML"):
        return view(title, lambda: execute("get", resource, name, "-o", "yaml"))
    if action == "secret keys":
        return view(title, lambda: execute("get", "secret", name, "-o",
                    'go-template={{range $key,$value := .data}}{{println $key}}{{end}}') or "No keys.")
    if action == "rollout status":
        return view(title, lambda: execute("rollout", "status", ref, "--watch=false"))
    if action == "rollout history":
        return view(title, lambda: execute("rollout", "history", ref))
    if action == "scale deployments":
        replicas = get_user_input(stdscr, f"{name} / number of replicas: ")
        if replicas is None:
            return
        replicas = replicas.strip()
        if not re.fullmatch("[0-9]+", replicas):
            return display_text(stdscr, action, "Enter a non-negative integer.")
        command = ["scale", resource, name, f"--replicas={replicas}"]
    elif action == "delete pod":
        command = ["delete", "pod", name]
    elif action == "rollout restart":
        command = ["rollout", "restart", ref]
    elif action == "rollback":
        history = execute("rollout", "history", ref)
        revisions = re.findall(r"^\s*(\d+)\s", history, re.M)
        if not revisions:
            return display_text(stdscr, title, history or "No revisions.")
        revision = select_option(stdscr, "Target revision", revisions, str, include_back=True)
        if revision == "Go Back":
            return
        command = ["rollout", "undo", ref, "--to-revision=" + revision]
    elif action == "run cronjob":
        command = ["create", "job", "--from=" + ref, f"{name[:45]}-manual-{int(time.time())}"]
    elif action in ("suspend cronjob", "resume cronjob"):
        patch = json.dumps({"spec": {"suspend": action == "suspend cronjob"}})
        command = ["patch", ref, "--type=merge", "-p", patch]
    else:
        raise ValueError(f"Unknown action: {action}")
    confirm = "Confirm " + shlex.join(command)
    if select_option(stdscr, f"Change {namespace} / {context or 'current context'}?",
                     ["Cancel", confirm], str) == confirm:
        display_text(stdscr, title, execute(*command))


def get_user_input(stdscr, prompt):
    """Read on a clean terminal line, including during search."""
    if isinstance(stdscr, DesktopPort):
        return stdscr.prompt(prompt)
    rows, width = stdscr.getmaxyx()
    stdscr.move(rows - 1, 0)
    stdscr.clrtoeol()
    safe_addstr(stdscr, rows - 1, 0, prompt[:width - 2])
    curses.echo()
    try:
        return stdscr.getstr(rows - 1, min(len(prompt), width - 2), 128).decode(errors="replace")
    finally:
        curses.noecho()


STATUS_COLORS = re.compile(
    r"\b(?P<error>Error|Failed\w*|CrashLoopBackOff|OOMKilled|ErrImagePull|ImagePullBackOff|NotReady|Evicted)"
    r"\b|\b(?P<warning>Warning|Pending|Unknown|Terminating|ContainerCreating)\b"
    r"|\b(?P<success>Success|Running|Completed|Normal|Bound|Succeeded)\b", re.I)


def display_text(stdscr, title, text, *, reload_view=None, dashboard=False, auto_seconds=0):
    """Scroll and search a view. Only read-only callbacks can be refreshed."""
    interval = 10 if dashboard else auto_seconds
    if isinstance(stdscr, DesktopPort):
        return stdscr.view(title, text, reload_view, dashboard, interval)
    start, query, width = 0, "", 0
    updated = time.monotonic()
    lines = []
    while True:
        rows, cols = stdscr.getmaxyx()
        if cols != width:
            width = cols
            lines = []
            for line in text.splitlines():
                lines.extend(textwrap.wrap(line, width=max(1, width - 2), drop_whitespace=False) or [""])
        stdscr.erase()
        top = draw_title(stdscr, title)
        height = max(1, rows - top - 1)
        end = max(0, len(lines) - height)
        start = min(end, max(0, start))
        for y, line in enumerate(lines[start:start + height], top):
            safe_addstr(stdscr, y, 0, line)
            for match in STATUS_COLORS.finditer(line):
                safe_addstr(stdscr, y, match.start(), match[0], curses.color_pair(match.lastindex))
        hint = "Q back"
        if dashboard:
            hint += "  L logs  D describe"
        if reload_view:
            hint += f"  R refresh  A auto:{str(interval)+'s' if interval else 'off'}"
        hint += "  / search  N next  arrows/PgUp/PgDn"
        safe_addstr(stdscr, rows - 1, 0, hint[:cols-1], curses.A_DIM)
        stdscr.refresh()
        if interval:
            stdscr.timeout(max(1, int((updated + interval - time.monotonic()) * 1000)))
        try:
            key = stdscr.getch()
        finally:
            stdscr.timeout(-1)
        if key == curses.KEY_RESIZE:
            continue
        if key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
            start += {curses.KEY_UP: -1, curses.KEY_DOWN: 1,
                      curses.KEY_PPAGE: -height, curses.KEY_NPAGE: height}[key]
        elif key in (curses.KEY_END, curses.KEY_HOME):
            start = end if key == curses.KEY_END else 0
        elif key in (ord('/'), ord('n'), ord('N')):
            if key == ord('/'):
                query = get_user_input(stdscr, "Search: ").casefold()
            if query and lines:
                begin = start + (key != ord('/'))
                for offset in range(len(lines)):
                    idx = (begin + offset) % len(lines)
                    if query in lines[idx].casefold():
                        start = idx
                        break
                else:
                    curses.beep()
        elif reload_view and key in (ord('a'), ord('A')):
            interval = {0: 5, 5: 10, 10: 0}[interval]
            updated = time.monotonic()
        elif reload_view and key in (-1, ord('r'), ord('R')):
            text = reload_view()
            updated, width = time.monotonic(), 0
        elif dashboard and key in map(ord, "lLdD"):
            return chr(key).lower()
        else:
            return


def login_menu(stdscr, title, environments, jump_hosts):
    database = title == "jumphost DB"
    choices = []
    login_hosts = {}
    if database:
        config = configparser.ConfigParser(interpolation=None)
        config.read(CONFIG_FILE)
    for name, entries in environments.items():
        for kind, _, host, _ in entries:
            label = f"{name} / {kind}"
            if not database:
                address = host.rpartition("@")[2].lower()
                login_hosts.setdefault(address, {})[label] = None
                continue
            environment = f"{name} {kind}"
            for client, engine in (("mysql", "MySQL"), ("cqlsh", "Cassandra")):
                _, target = database_target(config, environment, client)
                if target:
                    choices.append((f"{label} / {engine} ({target})", host, environment, client))
    for address, labels in login_hosts.items():
        description = " | ".join(labels)
        choices.append((f"{description} ({address})", address, None, None))
    if not choices:
        hint = ("[db-ssh]\nMyApp prod = user@db-tools" if database else
                "[environments]\nenv1 = MyApp, prod, repo, jump1")
        display_text(stdscr, title, f"No hosts configured. Example for config.ini:\n{hint}")
        return

    selected = select_option(stdscr, title, choices,
                             lambda item: item if isinstance(item, str) else item[0],
                             include_back=True, search_enabled=True)
    if selected == "Go Back":
        return
    _, host, environment, client = selected
    try:
        if database:
            azure, target = database_route(environment, host, jump_hosts, client, config=config)
            remote = shlex.join(["exec", "ssh", "-tt", target])
            command = [*azure, *azure_ssh_options("-tt", remote)]
        else:
            command = [*azure_login_command(host, jump_hosts), *azure_ssh_options()]
    except RuntimeError as exc:
        display_text(stdscr, title, str(exc))
        return
    interactive_session(stdscr, command)


def azure_login_command(target, jump_hosts):
    host = target.rpartition("@")[2]
    if not host or any(c.isspace() for c in target):
        raise RuntimeError("Invalid target in config.ini. Expected an IP or jump host key.")
    address = resolve_jump_host(host.lower() if host.lower() in jump_hosts else host, jump_hosts)
    return ["az", "ssh", "vm", "--ip", address]


def interactive_session(stdscr, command, *, database=False):
    if isinstance(stdscr, DesktopPort):
        return stdscr.terminal(command, database)
    curses.def_prog_mode()
    curses.endwin()
    try:
        try:
            if database:
                print("Connecting to the database through Azure SSH...", flush=True)
            elif ACTIVE_SCOPE:
                app, kind, namespace, context = ACTIVE_SCOPE
                print(f"{kind.upper()}  {app}  |  {namespace}  |  {context or 'current context'}", flush=True)
            result = subprocess.run(command, check=True)
            if not database:
                return
            print(f"\nAzure SSH exited with code {result.returncode}.")
        except subprocess.CalledProcessError as exc:
            print(f"\nSSH session exited with code {exc.returncode}.")
        except OSError as exc:
            print(f"Cannot start SSH session: {exc}")
        except KeyboardInterrupt:
            if not database:
                return
            print("\nDatabase session interrupted.")
        input("Press Enter to return to the menu...")
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        curses.reset_prog_mode()
        stdscr.clear()
        stdscr.refresh()


def database_target(config, environment, client):
    section = {"mysql": "db-ssh-mysql", "cqlsh": "db-ssh-cassandra"}[client]
    if not config.has_option(section, environment) and config.has_option("db-ssh", environment):
        section = "db-ssh"
    return section, config.get(section, environment, fallback="").strip()


def database_route(environment, environment_host, jump_hosts, client, *, config=None):
    if config is None:
        config = configparser.ConfigParser(interpolation=None)
        config.read(CONFIG_FILE)
    section, target = database_target(config, environment, client)
    if not re.fullmatch(r"(?:[\w.][\w.-]*@)?[\w][\w.-]*", target):
        reason = "Invalid SSH target" if target else "Missing SSH target"
        raise RuntimeError(
            f"Second hop: {reason} in {os.path.abspath(CONFIG_FILE)}.\n"
            f"Expected entry (without the ssh command):\n[{section}]\n{environment} = user@db-tools")
    try:
        azure = azure_login_command(environment_host, jump_hosts)
    except RuntimeError as exc:
        raise RuntimeError(f"First hop: Azure jump host for {environment}.\n{exc}") from exc
    return azure, target


# Keep the SSH argument on one line. Verbose SSH output may echo continuation
# lines of a multi-line command, including arguments after the script.
DB_TOOLS_SCRIPT = " ".join(r"""
export HISTFILE=/dev/null;
set +x;
if [ -n "${BASH_VERSION:-}" ]; then set +o history; fi;
db_host=$1;
shift;
here="$(id -un)@$(hostname)";
printf '[2/2] DB tools: %s | starting %s | database host: %s\n' "$here" "$1" "$db_host";
db_client=$1;
shift;
case "$db_client" in
    mysql) mysql "$@" ;;
    cqlsh) cqlsh "$@" ;;
    *) exit 127 ;;
esac;
rc=$?;
if [ "$rc" -ne 0 ]; then
    printf '%s exited with code %s on %s\n' "$db_client" "$rc" "$here";
    if command -v getent >/dev/null 2>&1; then
        if getent ahosts -- "$db_host" >/dev/null; then
            printf 'Host lookup succeeded on %s for %s\n' "$here" "$db_host";
        else
            printf 'Host lookup failed on %s for %s\n' "$here" "$db_host";
        fi;
    else
        echo 'Host lookup skipped: getent unavailable.';
    fi;
    printf 'Press Enter to disconnect from %s...' "$here";
    IFS= read -r answer;
fi;
exit "$rc"
""".strip().splitlines())


def database_session(route, command):
    azure, target = route
    args = shlex.split(command)
    if any("\n" in arg or "\r" in arg for arg in args):
        raise ValueError("Database arguments cannot contain line breaks.")
    if not args or args[0] not in ("mysql", "cqlsh"):
        raise ValueError("Unsupported database client")
    if args[0] == "mysql" and (len(args) < 8 or not args[7].startswith("-p") or args[7] == "-p"):
        raise ValueError("Missing MySQL password. Check the database configuration.")
    if args[0] == "cqlsh" and (len(args) < 7 or args[5] != "-p" or not args[6]):
        raise ValueError("Missing Cassandra password. Check the database configuration.")
    # Only the tools host runs the client. The Azure shell ends with exec ssh.
    prefix = "HISTFILE=/dev/null exec "
    identity = '$(id -un)@$(hostname)'
    db_host = args[2] if args[0] == "mysql" else args[1]
    # Expand SHELL only after SSH authenticates on the tools host.
    client = ('HISTFILE=/dev/null exec "${SHELL:-/bin/sh}" -ilc '
              + shlex.join([DB_TOOLS_SCRIPT, "db-session", db_host, *args]))
    remote = (f'echo "[1/2] Azure: {identity} | SSH to {target}"; '
              + prefix + shlex.join(["ssh", "-tt", target, client]))
    return [*azure, *azure_ssh_options("-tt", remote)]


def database_menu(stdscr, environment, environment_host, jump_hosts, entries):
    choices = [(label, cmd) for label, cmd in entries if cmd.startswith(("mysql ", "cqlsh "))]
    while True:
        actions = ["show commands"] + (["connect"] if choices else [])
        action = select_option(stdscr, f"databases / {environment}", actions, str, include_back=True)
        if action == "Go Back":
            return
        if action == "show commands":
            output = "\n\n".join(f"{label}\n{cmd}" for label, cmd in entries)
            display_text(stdscr, "Database commands (includes passwords)", output or "No database settings found.")
            continue
        selected = select_option(stdscr, "select database", choices,
                                 lambda row: row[0], include_back=True)
        if selected == "Go Back":
            continue
        try:
            client = selected[1].split(maxsplit=1)[0]
            route = database_route(environment, environment_host, jump_hosts, client)
            interactive_session(stdscr, database_session(route, selected[1]), database=True)
        except (RuntimeError, ValueError) as exc:
            display_text(stdscr, "Database connection error", str(exc))


def az_login(stdscr):
    """
    Suspends curses mode and runs 'az login --use-device-code' interactively.
    """
    if isinstance(stdscr, DesktopPort):
        return stdscr.terminal(["az", "login", "--use-device-code"], False)
    curses.endwin()  # suspend curses so the terminal behaves normally
    try:
        subprocess.run("az login --use-device-code", shell=True)
    except subprocess.CalledProcessError as e:
        print(f"Error during az login: {e}")
    input("Press Enter to return to the menu...")
    curses.reset_prog_mode()  # restore curses mode
    stdscr.clear()

def az_account_list(stdscr):
    """
    Runs 'az account list', pretty prints the JSON output,
    and displays it in the curses UI.
    """
    try:
        result = subprocess.run("az account list --output json", shell=True, check=True, text=True, stdout=subprocess.PIPE)
        accounts_json = result.stdout.strip()
        accounts_data = json.loads(accounts_json)
        pretty_accounts = json.dumps(accounts_data, indent=4)
    except Exception as e:
        pretty_accounts = f"Error executing az account list: {e}"
    display_text(stdscr, "Azure Account List", pretty_accounts)

def list_vwan_vpn(stdscr):
    """
    Runs an az CLI command to list S2S VPN connections.
    Resource group is hardcoded as "vwan-connectivity-shared-francecentral-001".
    """
    az_cmd = "az network vpn-connection list --resource-group vwan-connectivity-shared-francecentral-001 --output table"
    try:
        result = subprocess.run(az_cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE)
        output = result.stdout.strip()
    except subprocess.CalledProcessError as e:
        output = f"Error executing az command: {e}"
    display_text(stdscr, "vwan - vpn (s2s connections)", f"command: {az_cmd}\n\noutput:\n{output}")

def namespace_state(app, kind, selected=None):
    """Persist only namespace names, never repository URLs or credentials."""
    path = os.path.join(BASE_DIR, ".idetui-namespaces.json")
    key = json.dumps([app, kind])
    try:
        try:
            with open(path, encoding="utf-8") as file:
                state = json.load(file)
        except (FileNotFoundError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        if selected is None:
            return state.get(key)
        state[key] = selected
        with tempfile.NamedTemporaryFile(mode="w", dir=BASE_DIR, delete=False) as file:
            json.dump(state, file)
        os.replace(file.name, path)
    except OSError:
        return None


def compare_environments(stdscr, app, left, entries, namespace, repo, jump_hosts):
    kind = left[0]
    other = [entry for entry in entries if entry[0] != kind]
    if not other:
        return display_text(stdscr, "Compare", "No other environment configured for this application.")
    right = select_option(stdscr, "Compare with", other, lambda entry: entry[0], include_back=True)
    if right == "Go Back":
        return
    show_progress(stdscr, f"Loading {right[0]} repository...")
    other_repo = clone_or_pull_repo(app, right[0], right[1])
    choices = find_kubernetes_namespaces(other_repo)
    if not choices:
        return display_text(stdscr, "Compare", "No namespaces found in the target repository.")
    other_ns = select_option(stdscr, f"Namespace in {right[0]}", choices, str,
                             include_back=True, search_enabled=True, initial=namespace)
    if other_ns == "Go Back":
        return
    show_progress(stdscr, "Comparing Git and live resources...")
    result = [f"Left: {kind}/{namespace}   ->   Right: {right[0]}/{other_ns}", ""]
    before, skipped_a = kube.git_snapshot(repo, namespace)
    after, skipped_b = kube.git_snapshot(other_repo, other_ns)
    result.extend(["GIT  (local checkouts)", kube.differences(before, after)])
    if skipped_a or skipped_b:
        result.append(f"Warning: skipped unreadable files: {skipped_a} left, {skipped_b} right")
    for resource in ("deployments", "configmaps"):
        result.append(f"\nLIVE  {resource}")
        snapshots = []
        for entry, ns in ((left, namespace), (right, other_ns)):
            try:
                host = resolve_jump_host(entry[2], jump_hosts)
                output = run_kubectl(host, entry[3], ns, "get", resource, "-o", "json")
                snapshots.append(kube.snapshot(json.loads(output)["items"]))
            except (RuntimeError, ValueError, KeyError) as exc:
                result.append(f"Warning: {entry[0]} unavailable: {exc}")
                break
        if len(snapshots) == 2:
            result.append(kube.differences(*snapshots))
    display_text(stdscr, "Environment comparison", "\n".join(result))


def kubernetes_menu(stdscr, app, entry, entries, namespace, repo, jump_hosts):
    global ACTIVE_SCOPE
    kind, _, target, context = entry
    groups = ["Health dashboard", *kube.GROUPS, "resource usage", "Compare environments"]
    group = None
    previous = None
    host = None
    while True:
        if group is None:
            selected = select_option(stdscr, "Kubernetes", groups, str, include_back=True,
                                     initial=previous)
            if selected == "Go Back":
                return
            previous = selected
            if selected in kube.GROUPS:
                group = selected
                continue
            action = selected
        else:
            action = select_option(stdscr, group, kube.GROUPS[group], str, include_back=True)
            if action == "Go Back":
                group = None
                continue
        try:
            if action == "Compare environments":
                compare_environments(stdscr, app, (kind, entry[1], target, context), entries, namespace, repo, jump_hosts)
            else:
                show_progress(stdscr, f"Loading {action}...")
                host = host or resolve_jump_host(target, jump_hosts)
                if not context:
                    context = run_kubectl(host, None, namespace, "config", "current-context")
                    if not context or "\n" in context:
                        context = None
                        raise RuntimeError("Unable to identify current kubectl context.")
                    ACTIVE_SCOPE = (app, kind, namespace, context)
                kubernetes_action(stdscr, action, host, context, namespace)
        except (RuntimeError, ValueError, KeyError) as exc:
            host = None
            display_text(stdscr, "Kubernetes error", str(exc))
        except KeyboardInterrupt:
            continue


def main(stdscr):
    global ACTIVE_SCOPE
    ACTIVE_SCOPE = None
    if isinstance(stdscr, DesktopPort):
        return application(stdscr)
    curses.start_color()
    curses.init_pair(1, curses.COLOR_RED, curses.COLOR_BLACK)
    curses.init_pair(2, curses.COLOR_YELLOW, curses.COLOR_BLACK)
    curses.init_pair(3, curses.COLOR_GREEN, curses.COLOR_BLACK)
    return application(stdscr)


def application(stdscr):
    global ACTIVE_SCOPE

    try:
        environments, warnings = load_config()
        jump_hosts = load_jump_hosts()
        shared_ui = load_web_links("shared-ui")
        confluence = load_web_links("confluence").get("search_url", "")
        grafana = load_web_links("grafana", ("https", "http"))
    except (configparser.Error, UnicodeError) as exc:
        line = getattr(exc, "lineno", None)
        display_text(stdscr, "Configuration error",
                     f"{os.path.abspath(CONFIG_FILE)}: {type(exc).__name__}, line {line or 'unknown'}")
        return
    if warnings:
        display_text(stdscr, os.path.abspath(CONFIG_FILE), "\n".join(warnings))

    if isinstance(stdscr, DesktopPort):
        stdscr.environments = environments
    env_list = list(environments.keys())
    divider = "--------------------"
    main_menu = env_list + [divider, "Grafana", "jumphost", "jumphost DB", "jumphost status", "jumphost jit",
                            "az login", "az account list"]

    while True:
        selected_main = select_option(stdscr, "select environment", main_menu, lambda e: e, include_exit=True, skip_items=[divider])
        if selected_main == "Exit":
            return
        elif selected_main in ("jumphost", "jumphost DB"):
            login_menu(stdscr, selected_main, environments, jump_hosts)
            continue
        elif selected_main == "Grafana":
            if not grafana:
                display_text(stdscr, "Grafana", "No valid Grafana links. Example for config.ini:\n"
                             "[grafana]\nPREPROD = https://grafana.example.org")
                continue
            while True:
                name = select_option(stdscr, "Grafana", list(grafana), str,
                                     include_back=True, search_enabled=True)
                if name == "Go Back":
                    break
                open_gui_url(stdscr, grafana[name])
            continue
        elif selected_main == "jumphost status":
            jumphost_status(stdscr, environments, jump_hosts)
            continue
        elif selected_main == "jumphost jit":
            jump_keys = list(jump_hosts.keys())
            selected_jump = select_option(stdscr, "select jump host", jump_keys,
                                          lambda e: f"{e} ({jump_hosts[e][4]})", include_back=True)
            if selected_jump == "Go Back":
                continue
            external_ip = get_external_ip()
            if not external_ip:
                display_text(stdscr, "external ip error", "unable to retrieve external ip.")
                continue
            az_cmd, output = run_jit(jump_hosts[selected_jump], external_ip)
            display_text(stdscr, f"jit for jump host '{selected_jump}'", f"command: {az_cmd}\n\noutput:\n{output}")
            continue
        elif selected_main == "az login":
            az_login(stdscr)
            continue
        elif selected_main == "az account list":
            az_account_list(stdscr)
            continue

        # Process selected environment normally.
        while True:
            env_options = environments[selected_main]
            selected_env_type_tuple = select_option(
                stdscr,
                "select environment type",
                env_options,
                lambda e: f"{e[0].lower()} ({strip_credentials(e[1]).lower()})",
                include_back=True
            )
            if selected_env_type_tuple == "Go Back":
                break
            selected_env_type, selected_git_repo, jumphost_key, context = selected_env_type_tuple
            show_progress(stdscr, "Cloning or pulling repository...")
            try:
                repo_dir = clone_or_pull_repo(selected_main, selected_env_type, selected_git_repo)
            except RuntimeError as exc:
                display_text(stdscr, "Repository error", str(exc))
                continue
            namespaces = find_kubernetes_namespaces(repo_dir)
            if not namespaces:
                display_text(stdscr, "Namespace scan",
                             f"Git succeeded in {repo_dir}. No Kubernetes Namespace definitions found in YAML files.")
                break
            selected_namespace = None
            while True:
                if selected_namespace is None:
                    selected_namespace = select_option(
                        stdscr, f"{selected_main} / {selected_env_type} / namespace",
                        namespaces, str, include_back=True, search_enabled=True,
                        initial=namespace_state(selected_main, selected_env_type))
                    if selected_namespace == "Go Back":
                        break
                    namespace_state(selected_main, selected_env_type, selected_namespace)
                    ACTIVE_SCOPE = (selected_main, selected_env_type, selected_namespace, context)
                options = ["kubernetes", "databases", "GUI"]
                shared_url = shared_ui.get(selected_namespace)
                if shared_url:
                    options.append("shared GUI")
                if "{namespace}" in confluence:
                    options.append("Confluence")
                selected_option = select_option(
                    stdscr,
                    "select an option",
                    options,
                    str,
                    include_back=True
                )
                if selected_option == "Go Back":
                    ACTIVE_SCOPE = None
                    selected_namespace = None
                    continue
                if selected_option == "kubernetes":
                    kubernetes_menu(stdscr, selected_main, selected_env_type_tuple, env_options,
                                    selected_namespace, repo_dir, jump_hosts)
                elif selected_option == "GUI":
                    gui_menu(stdscr, repo_dir, selected_namespace)
                elif selected_option == "Confluence":
                    url = confluence.replace("{namespace}", quote(selected_namespace, safe=""))
                    open_gui_url(stdscr, url)
                elif selected_option == "shared GUI":
                    open_gui_url(stdscr, shared_url)
                elif selected_option == "databases":
                    conf_path = find_application_conf(repo_dir, selected_namespace)
                    smdp_path = find_smdp_yaml(repo_dir, selected_namespace)
                    env_dict = parse_smdp_yaml(smdp_path) if smdp_path else {}
                    content = ""
                    if not conf_path:
                        if any(k in env_dict for k in ("DB_HOST", "DB_USER", "DB_PASSWD", "DB_NAME")):
                            reporting = {
                                "host": env_dict.get("DB_HOST", "localhost"),
                                "port": env_dict.get("DB_PORT", "3306"),
                                "username": env_dict.get("DB_USER", "root"),
                                "password": env_dict.get("DB_PASSWD", ""),
                                "dbname": env_dict.get("DB_NAME", "")
                            }
                        else:
                            reporting = {}
                    else:
                        try:
                            with open(conf_path, "r", encoding="utf-8") as f:
                                content = f.read()
                        except OSError as exc:
                            display_text(stdscr, "Configuration error", str(exc))
                            continue
                        reporting = {}
                        rep_match = re.search(r"reporting\s*\{(.*?)\}", content, re.DOTALL)
                        if rep_match:
                            rep_block = rep_match.group(1)
                            for line in rep_block.splitlines():
                                line = line.strip()
                                if line and not line.startswith("#"):
                                    kv = re.match(r"(\w+)\s*=\s*(\".*?\"|\S+)", line)
                                    if kv:
                                        key = kv.group(1)
                                        val = kv.group(2).strip('"')
                                        reporting[key] = val
                    try:
                        cassandra_cmd = cassandra_command(cassandra_settings(content, env_dict))
                    except ValueError:
                        cassandra_cmd = "Invalid quoted value in Cassandra configuration."
                    entries = []
                    if reporting:
                        entries.append((f"MySQL / {conf_path or smdp_path}", mysql_command(
                            reporting.get("host", "localhost"), reporting.get("port", "3306"),
                            reporting.get("username", "root"), reporting.get("password", ""),
                            reporting.get("dbname", ""))))
                    for label, command in deployment_mysql_records(repo_dir, selected_namespace):
                        entries.append((f"MySQL / {os.path.relpath(label, repo_dir)}", command))
                    if conf_path or smdp_path:
                        paths = ", ".join(os.path.relpath(p, repo_dir) for p in (conf_path, smdp_path) if p)
                        entries.append((f"Cassandra / {paths}", cassandra_cmd))
                    database_menu(stdscr, f"{selected_main} {selected_env_type}", jumphost_key,
                                  jump_hosts, entries)
            # End of Namespace Selection loop.
            break  # Go back to main menu after finishing one environment type selection.
        # End of environment type loop.
    # End of main menu loop.

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ideTUI operations console")
    parser.add_argument("-gui", "--gui", action="store_true", help="Open the Linux GTK desktop interface")
    if parser.parse_args().gui:
        try:
            import desktop
        except (ImportError, ValueError) as exc:
            sys.exit(f"GUI requires PyGObject, GTK 3 and VTE 2.91 ({exc}). "
                     "See README.md for Linux installation instructions.")
        desktop.run(sys.modules[__name__])
    else:
        curses.wrapper(main)
