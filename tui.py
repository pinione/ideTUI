import ipaddress
import curses
import configparser
import os
import subprocess
import re
import yaml  # Requires PyYAML installed
import shlex
from urllib.parse import unquote, urlsplit
import json
import textwrap
from collections import defaultdict

CONFIG_FILE = "config.ini"
BASE_DIR = os.path.expanduser("~/env_repos")  # Base directory for repositories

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
    warnings = []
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
    Each jump host is defined with: subscription, resourcegroup, vm name, localization, description.
    Returns a dictionary mapping jump host key to a tuple.
    """
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG_FILE)
    jump_hosts = {}
    if "jump-hosts" in config:
        for key, value in config["jump-hosts"].items():
            parts = [p.strip() for p in value.split(",")]
            if len(parts) >= 5:
                subscription, resourcegroup, vm_name, localization, description = parts[:5]
                jump_hosts[key] = (subscription, resourcegroup, vm_name, localization, description)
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

def select_option(stdscr, title, options, get_label, include_back=False, include_exit=False, search_enabled=False, skip_items=None):
    """
    Displays a scrollable selection menu.
    Optional parameter skip_items is a list of items that are visible but not selectable.
    """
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
    current_row = 0
    scroll_pos = 0
    max_rows, _ = stdscr.getmaxyx()
    max_visible_items = max_rows - 4

    while True:
        stdscr.clear()
        safe_addstr(stdscr, 0, 2, title, curses.A_BOLD | curses.A_UNDERLINE)
        if search_enabled:
            safe_addstr(stdscr, 1, 2, f"Search: {search_query}_", curses.A_DIM)
        if current_row >= scroll_pos + max_visible_items:
            scroll_pos = current_row - max_visible_items + 1
        elif current_row < scroll_pos:
            scroll_pos = current_row
        visible_options = filtered_options[scroll_pos:scroll_pos + max_visible_items]
        for idx, option in enumerate(visible_options):
            label = get_label(option) if option not in ["Go Back", "Exit"] else option
            line_pos = idx + 3
            if scroll_pos + idx == current_row:
                safe_addstr(stdscr, line_pos, 2, f"> {label}", curses.A_REVERSE)
            else:
                safe_addstr(stdscr, line_pos, 2, f"  {label}")
        stdscr.refresh()
        key = stdscr.getch()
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
            filtered_options = [opt for opt in original_options if search_query.lower() in get_label(opt).lower()]
            if not filtered_options:
                filtered_options = original_options
                search_query = ""
            current_row = 0
            scroll_pos = 0
        elif search_enabled and key in [curses.KEY_BACKSPACE, 127, 8]:
            search_query = search_query[:-1]
            filtered_options = [opt for opt in original_options if search_query.lower() in get_label(opt).lower()]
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


def deployment_mysql_records(repo_dir, namespace):
    """Keep each container's credentials together, including multi-document manifests."""
    for root, _, files in os.walk(repo_dir):
        for filename in sorted(set(files) & {"deployment.yaml", "deployment.yml"}):
            path = os.path.join(root, filename)
            in_namespace = namespace in os.path.relpath(root, repo_dir).split(os.sep)
            try:
                with open(path, encoding="utf-8") as stream:
                    for doc in yaml.safe_load_all(stream):
                        if not isinstance(doc, dict) or doc.get("kind", "Deployment") != "Deployment":
                            continue
                        metadata = doc.get("metadata") or {}
                        ns = metadata.get("namespace")
                        if (ns and ns != namespace) or (not ns and not in_namespace):
                            continue
                        containers = doc.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
                        for container in containers:
                            env = {item["name"]: item.get("value") for item in container.get("env") or []
                                   if isinstance(item, dict) and "name" in item}
                            if "DB_URL" not in env:
                                continue
                            label = container.get("name", "container")
                            yield f"{path} ({label})", deployment_mysql_command(env)
            except (OSError, yaml.YAMLError, UnicodeError, AttributeError, TypeError):
                if in_namespace:
                    yield path, "Cannot read deployment configuration."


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


def jumphost_inventory(environments, jump_hosts):
    """Look up configured VMs and scan each subscription only once for direct IPs."""
    targets = defaultdict(list)
    for name, entries in environments.items():
        for kind, _, target, _ in entries:
            targets[target.rsplit("@", 1)[-1].lower()].append(f"{name} / {kind}")

    rows, errors, by_ip = [], [], defaultdict(list)
    if targets.keys() - jump_hosts.keys():
        subscriptions = json.loads(run_az("account", "list", "--query",
                                          "[?state=='Enabled'].{id:id,name:name}", "-o", "json"))
        if not subscriptions:
            raise RuntimeError("No enabled Azure subscriptions. Run az login.")
        for sub in subscriptions:
            try:
                machines = json.loads(run_az("vm", "list", "--show-details", "--subscription",
                                             sub["id"], "--query", "[]." + VM_FIELDS, "-o", "json"))
                for vm in machines:
                    for ip in vm_ips(vm):
                        if ip in targets:
                            by_ip[ip].append((sub["name"], vm))
            except (RuntimeError, ValueError) as exc:
                errors.append(f"{sub['name']}: {exc}")

    for target, labels in targets.items():
        label = ", ".join(labels)
        if target in jump_hosts:
            sub, group, name, _, _ = jump_hosts[target]
            try:
                vm = vm_details("--subscription", sub, "--resource-group", group, "--name", name)
                matches = [(sub, vm)]
            except (RuntimeError, ValueError) as exc:
                errors.append(f"{label}: {exc}")
                continue
        else:
            matches = by_ip[target]
        if not matches:
            errors.append(f"{label}: no VM found for {target} in accessible subscriptions.")
        for sub, vm in matches:
            rows.append((label, target, sub, vm))
    return rows, errors


def vm_label(row):
    if isinstance(row, str):
        return row
    label, target, sub, vm = row
    return (f"{vm.get('state') or 'Unknown'} | {vm['name']} | {sub} / {vm['group']} "
            f"| {target} | {label}")


def vm_actions(vm):
    actions = ["Refresh status"]
    if vm.get("state") in ("VM stopped", "VM deallocated"):
        actions.append("Start VM")
    return actions


def vm_progress(stdscr, message):
    stdscr.clear()
    safe_addstr(stdscr, 1, 1, message, curses.A_BOLD)
    stdscr.refresh()


def jumphost_status(stdscr, environments, jump_hosts):
    if not environments:
        display_text(stdscr, "jumphost status", "No environments configured.")
        return
    while True:
        vm_progress(stdscr, "Checking Azure VM power states...")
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
                    vm_progress(stdscr, f"Checking {vm['name']}...")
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
                        vm_progress(stdscr, f"Starting {vm['name']}...")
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


def run_kubectl(host, context, namespace, *args):
    return run_az("ssh", "vm", "--ip", host, "--", kubectl_command(context, namespace, *args))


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


def kubernetes_action(stdscr, action, host, context, namespace):
    def execute(*args):
        return run_kubectl(host, context, namespace, *args)

    if action == "show pods":
        output = execute("get", "pods", "--no-headers") or "No pods found."
    elif action == "show events":
        output = format_events(execute("get", "events", "-o", "json"))
        action = f"Events / {namespace} (newest first)"
    elif action == "show deployments":
        output = execute("get", "deploy", "-o", "wide") or "No deployments found."
    else:
        scaling = action == "scale deployments"
        resource = "deployment" if scaling else "pod"
        listing = execute("get", resource, "-o", "custom-columns=NAME:.metadata.name", "--no-headers")
        names = [name for name in listing.splitlines() if name.strip()]
        if not names:
            display_text(stdscr, action, f"No {resource}s found.")
            return
        selected = select_option(stdscr, f"select a {resource}", names, str.lower,
                                 include_back=True, search_enabled=True)
        if selected == "Go Back":
            return
        if action == "exec bash":
            command = kubectl_command(context, namespace, "exec", "-it", selected, "--", "/bin/bash")
            interactive_session(stdscr, ["az", "ssh", "vm", "--ip", host, "--", "-tt", command])
            return
        if scaling:
            replicas = get_user_input(stdscr, "enter desired number of replicas: ").strip()
            if not replicas.isdecimal():
                display_text(stdscr, action, "Enter a non-negative integer.")
                return
            output = execute("scale", "deployment", selected, f"--replicas={replicas}")
        elif action == "show logs":
            output = execute("logs", selected)
        else:
            output = execute("describe", "pod", selected)
        action = f"{action}: {selected}"
    display_text(stdscr, action, output)


def get_user_input(stdscr, prompt):
    """Prompts the user for input and returns the entered string."""
    curses.echo()
    safe_addstr(stdscr, 0, 0, prompt)
    stdscr.refresh()
    s = stdscr.getstr().decode()
    curses.noecho()
    return s

def display_text(stdscr, title, text):
    """
    Displays a scrollable text window with the given title and text.
    Highlights "error" in red, "warning" in yellow, and "success" in green.
    Supports scrolling, page navigation, and '/' for search.
    
    This version wraps each line (using textwrap) so that long output fits the screen width.
    """
    pattern = re.compile(r"(error|warning|success)", re.IGNORECASE)
    raw_lines = text.splitlines()
    max_rows, max_cols = stdscr.getmaxyx()
    lines = []
    for line in raw_lines:
        wrapped = textwrap.wrap(line, width=max_cols - 2)
        if wrapped:
            lines.extend(wrapped)
        else:
            lines.append(line)
    current_line = 0
    display_height = max_rows - 2

    while True:
        stdscr.clear()
        safe_addstr(stdscr, 0, 0, title, curses.A_BOLD | curses.A_UNDERLINE)
        for i in range(display_height):
            if current_line + i < len(lines):
                line = lines[current_line + i]
                col = 0
                pos = 0
                for match in pattern.finditer(line):
                    start, end = match.span()
                    if start > pos:
                        safe_addstr(stdscr, i + 1, col, line[pos:start][:max_cols - col - 1])
                        col += len(line[pos:start])
                    word = match.group(0).lower()
                    if word == "error":
                        color = curses.color_pair(1)
                    elif word == "warning":
                        color = curses.color_pair(2)
                    elif word == "success":
                        color = curses.color_pair(3)
                    else:
                        color = curses.A_NORMAL
                    keyword = line[start:end]
                    if col < max_cols - 1:
                        safe_addstr(stdscr, i + 1, col, keyword[:max_cols - col - 1], color)
                        col += len(keyword)
                    pos = end
                if pos < len(line) and col < max_cols - 1:
                    safe_addstr(stdscr, i + 1, col, line[pos:][:max_cols - col - 1])
        safe_addstr(stdscr, max_rows - 1, 0, "Up/Down: scroll  PageUp/PageDown: page  End: jump to end  '/': search  Any other key: exit", curses.A_DIM)
        stdscr.refresh()
        key = stdscr.getch()
        if key == curses.KEY_UP and current_line > 0:
            current_line -= 1
        elif key == curses.KEY_DOWN and current_line < len(lines) - display_height:
            current_line += 1
        elif key == curses.KEY_NPAGE:
            current_line = min(current_line + display_height, max(0, len(lines) - display_height))
        elif key == curses.KEY_PPAGE:
            current_line = max(current_line - display_height, 0)
        elif key == curses.KEY_END:
            current_line = max(0, len(lines) - display_height)
        elif key == ord('/'):
            safe_addstr(stdscr, max_rows - 1, 0, "Enter search query: ", curses.A_BOLD)
            stdscr.refresh()
            query = get_user_input(stdscr, "")
            found = False
            for idx in range(current_line, len(lines)):
                if query.lower() in lines[idx].lower():
                    current_line = idx
                    found = True
                    break
            if not found:
                safe_addstr(stdscr, max_rows - 2, 0, "Not found", curses.A_BOLD)
                stdscr.refresh()
                curses.napms(1000)
        else:
            break

def login_menu(stdscr, title, environments, jump_hosts):
    database = title == "jumphost DB"
    choices = []
    if database:
        config = configparser.ConfigParser(interpolation=None)
        config.read(CONFIG_FILE)
    for name, entries in environments.items():
        for kind, _, host, _ in entries:
            label = f"{name} / {kind}"
            if not database:
                choices.append((f"{label} ({host})", host, None, None))
                continue
            environment = f"{name} {kind}"
            for client, engine in (("mysql", "MySQL"), ("cqlsh", "Cassandra")):
                _, target = database_target(config, environment, client)
                if target:
                    choices.append((f"{label} / {engine} ({target})", host, environment, client))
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
            command = [*azure, "--", "-tt", shlex.join(["exec", "ssh", "-tt", target])]
        else:
            command = azure_login_command(host, jump_hosts)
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
    curses.def_prog_mode()
    curses.endwin()
    try:
        try:
            if database:
                print("Connecting to the database through Azure SSH...", flush=True)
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
    return [*azure, "--", "-tt", remote]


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

def main(stdscr):
    curses.start_color()
    curses.init_pair(1, curses.COLOR_RED, curses.COLOR_BLACK)
    curses.init_pair(2, curses.COLOR_YELLOW, curses.COLOR_BLACK)
    curses.init_pair(3, curses.COLOR_GREEN, curses.COLOR_BLACK)

    try:
        environments, warnings = load_config()
        jump_hosts = load_jump_hosts()
    except (configparser.Error, UnicodeError) as exc:
        line = getattr(exc, "lineno", None)
        display_text(stdscr, "Configuration error",
                     f"{os.path.abspath(CONFIG_FILE)}: {type(exc).__name__}, line {line or 'unknown'}")
        return
    if warnings:
        display_text(stdscr, os.path.abspath(CONFIG_FILE), "\n".join(warnings))

    env_list = list(environments.keys())
    divider = "--------------------"
    main_menu = env_list + [divider, "jumphost", "jumphost DB", "jumphost status", "jumphost jit",
                            "az login", "az account list"]

    while True:
        selected_main = select_option(stdscr, "select environment", main_menu, lambda e: e, include_exit=True, skip_items=[divider])
        if selected_main == "Exit":
            return
        elif selected_main in ("jumphost", "jumphost DB"):
            login_menu(stdscr, selected_main, environments, jump_hosts)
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
            stdscr.clear()
            safe_addstr(stdscr, 2, 2, "cloning or pulling repository...", curses.A_BOLD)
            stdscr.refresh()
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
            jumphost = None

            while True:
                selected_namespace = select_option(
                    stdscr,
                    "select a kubernetes namespace",
                    namespaces,
                    lambda e: e.lower(),
                    include_back=True,
                    search_enabled=True
                )
                if selected_namespace == "Go Back":
                    break
                selected_option = select_option(
                    stdscr,
                    "select an option",
                    ["kubernetes", "databases"],
                    lambda e: e.lower(),
                    include_back=True
                )
                if selected_option == "Go Back":
                    break
                if selected_option == "kubernetes":
                    kubernetes_actions = ["show pods", "show events", "show logs", "describe pod", "exec bash",
                                          "show deployments", "scale deployments"]
                    while True:
                        action = select_option(
                            stdscr,
                            f"kubernetes actions for '{selected_namespace}'",
                            kubernetes_actions,
                            lambda e: e,
                            include_back=True
                        )
                        if action == "Go Back":
                            break
                        try:
                            if not jumphost:
                                jumphost = resolve_jump_host(jumphost_key, jump_hosts)
                            kubernetes_action(stdscr, action, jumphost, context, selected_namespace)
                        except RuntimeError as exc:
                            jumphost = None
                            display_text(stdscr, "Kubernetes error", str(exc))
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
    curses.wrapper(main)
