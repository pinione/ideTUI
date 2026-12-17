import curses
import configparser
import os
import shlex
import subprocess
import re
import yaml  # Requires PyYAML installed
import socket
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

def clone_or_pull_repo(env_name, env_type, git_repo, on_command=None):
    """Stop before scanning if Git fails or the checkout belongs to another repo."""
    env_dir = os.path.join(BASE_DIR, f"{env_name}_{env_type}")
    operation = "prepare directory"
    details = f"Repository: {strip_credentials(git_repo)}\nDirectory: {env_dir}"

    def git(*args):
        command = ["git", *args]
        if on_command:
            on_command(shlex.join(strip_credentials(arg) for arg in command))
        return subprocess.run(
            command, check=True, stdout=subprocess.PIPE,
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

def is_jumphost_available(jumphost):
    """
    Checks if the jumphost (using only the IP if in 'name@IP' format) is reachable on port 22.
    """
    if "@" in jumphost:
        host = jumphost.split("@")[-1]
    else:
        host = jumphost
    try:
        s = socket.create_connection((host, 22), timeout=5)
        s.close()
        return True
    except Exception:
        return False

def connect_and_run_kubectl(jumphost, context, namespace, command):
    """SSH to jumphost and run a kubectl command in the given namespace."""
    context_cmd = f"--context {context} " if context else ""
    kubectl_cmd = f"kubectl {context_cmd}-n {namespace} {command}"
    ssh_command = f"ssh {jumphost} '{kubectl_cmd}'"
    try:
        subprocess.run(ssh_command, shell=True, check=True)
    except subprocess.CalledProcessError as e:
        print(f"⚠️ Failed to execute command: {e}")

def run_kubectl_get_pods(jumphost, context, namespace):
    """SSH to jumphost and run 'kubectl get pods --no-headers'."""
    context_cmd = f"--context {context} " if context else ""
    kubectl_cmd = f"kubectl {context_cmd}-n {namespace} get pods --no-headers"
    ssh_command = f"ssh {jumphost} '{kubectl_cmd}'"
    try:
        result = subprocess.run(ssh_command, shell=True, check=True, text=True, stdout=subprocess.PIPE)
        return ssh_command, result.stdout.strip()
    except subprocess.CalledProcessError:
        return ssh_command, ""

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
    # Main menu now includes "jumphost jit", "az login", and "az account list"
    main_menu = env_list + [divider, "jumphost jit", "az login", "az account list"]

    while True:
        selected_main = select_option(stdscr, "select environment", main_menu, lambda e: e, include_exit=True, skip_items=[divider])
        if selected_main == "Exit":
            return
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
            commands = []

            def show_command(command):
                commands.append("$ " + command)
                stdscr.clear()
                safe_addstr(stdscr, 0, 0, "Running Git...", curses.A_BOLD)
                safe_addstr(stdscr, 2, 0, "\n".join(commands))
                stdscr.refresh()

            try:
                repo_dir = clone_or_pull_repo(selected_main, selected_env_type,
                                              selected_git_repo, show_command)
            except RuntimeError as exc:
                display_text(stdscr, "Repository error", "\n".join(commands + [str(exc)]))
                continue
            namespaces = find_kubernetes_namespaces(repo_dir)
            if not namespaces:
                commands.append("No Kubernetes Namespace definitions found in YAML files.")
            display_text(stdscr, "Git success", "\n".join(commands))
            if not namespaces:
                break
            if jumphost_key in jump_hosts:
                jump_ip = get_external_ip()  # For simplicity, using external ip as fallback
                jumphost = jump_ip if jump_ip else jumphost_key
            else:
                jumphost = jumphost_key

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
                    ["kubernetes", "mariadb", "cassandra"],
                    lambda e: e.lower(),
                    include_back=True
                )
                if selected_option == "Go Back":
                    break
                if selected_option == "kubernetes":
                    kubernetes_actions = ["show pods", "show logs", "describe pod", "show deployments", "scale deployments"]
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
                        if not is_jumphost_available(jumphost):
                            display_text(stdscr, "jumphost unavailable", 
                                           f"the jumphost {jumphost} is not reachable on port 22.\nplease ensure ssh is available.")
                            continue
                        if action == "show pods":
                            cmd_executed, output = run_kubectl_get_pods(jumphost, context, selected_namespace)
                            if not output:
                                output = "no pods found or error executing command."
                            display_text(stdscr, "kubectl get pods output", f"command: {cmd_executed}\n\noutput:\n{output}")
                        elif action == "show logs":
                            cmd_executed, pods_output = run_kubectl_get_pods(jumphost, context, selected_namespace)
                            pods = [line.split()[0] for line in pods_output.splitlines() if line.split()]
                            if not pods:
                                display_text(stdscr, "show logs", "no pods found.")
                                continue
                            selected_pod = select_option(
                                stdscr,
                                "select a pod for logs",
                                pods,
                                lambda e: e.lower(),
                                include_back=True,
                                search_enabled=True
                            )
                            if selected_pod == "Go Back":
                                continue
                            ssh_cmd = f"ssh {jumphost} 'kubectl " + (f"--context {context} " if context else "") + f"-n {selected_namespace} logs {selected_pod}'"
                            try:
                                result = subprocess.run(ssh_cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE)
                                logs_output = result.stdout.strip()
                            except subprocess.CalledProcessError as e:
                                logs_output = f"error retrieving logs: {e}"
                            display_text(stdscr, f"logs for pod: {selected_pod}", f"command: {ssh_cmd}\n\nlogs:\n{logs_output}")
                        elif action == "describe pod":
                            cmd_executed, pods_output = run_kubectl_get_pods(jumphost, context, selected_namespace)
                            pods = [line.split()[0] for line in pods_output.splitlines() if line.split()]
                            if not pods:
                                display_text(stdscr, "describe pod", "no pods found.")
                                continue
                            selected_pod = select_option(
                                stdscr,
                                "select a pod to describe",
                                pods,
                                lambda e: e.lower(),
                                include_back=True,
                                search_enabled=True
                            )
                            if selected_pod == "Go Back":
                                continue
                            ssh_cmd = f"ssh {jumphost} 'kubectl " + (f"--context {context} " if context else "") + f"-n {selected_namespace} describe pod {selected_pod}'"
                            try:
                                result = subprocess.run(ssh_cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE)
                                describe_output = result.stdout.strip()
                            except subprocess.CalledProcessError as e:
                                describe_output = f"error retrieving description: {e}"
                            display_text(stdscr, f"describe pod: {selected_pod}", f"command: {ssh_cmd}\n\noutput:\n{describe_output}")
                        elif action == "show deployments":
                            ssh_cmd = f"ssh {jumphost} 'kubectl " + (f"--context {context} " if context else "") + f"-n {selected_namespace} get deploy -o wide'"
                            try:
                                result = subprocess.run(ssh_cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE)
                                deploys_output = result.stdout.strip()
                            except subprocess.CalledProcessError as e:
                                deploys_output = f"error retrieving deployments: {e}"
                            display_text(stdscr, f"deployments in '{selected_namespace}'", f"command: {ssh_cmd}\n\noutput:\n{deploys_output}")
                        elif action == "scale deployments":
                            ssh_cmd = f"ssh {jumphost} 'kubectl " + (f"--context {context} " if context else "") + f"-n {selected_namespace} get deploy --no-headers'"
                            try:
                                result = subprocess.run(ssh_cmd, shell=True, check=True, text=True, stdout=subprocess.PIPE)
                                deploys_output = result.stdout.strip()
                            except subprocess.CalledProcessError as e:
                                deploys_output = f"error retrieving deployments: {e}"
                            deploy_names = [line.split()[0] for line in deploys_output.splitlines() if line.split()]
                            if not deploy_names:
                                display_text(stdscr, "scale deployments", "no deployments found.")
                                continue
                            selected_deploy = select_option(
                                stdscr,
                                "select a deployment to scale",
                                deploy_names,
                                lambda e: e.lower(),
                                include_back=True,
                                search_enabled=True
                            )
                            if selected_deploy == "Go Back":
                                continue
                            replicas = get_user_input(stdscr, "enter desired number of replicas: ")
                            ssh_cmd_scale = f"ssh {jumphost} 'kubectl " + (f"--context {context} " if context else "") + f"-n {selected_namespace} scale deployment {selected_deploy} --replicas={replicas}'"
                            try:
                                result = subprocess.run(ssh_cmd_scale, shell=True, check=True, text=True, stdout=subprocess.PIPE)
                                scale_output = result.stdout.strip()
                            except subprocess.CalledProcessError as e:
                                scale_output = f"error scaling deployment: {e}"
                            display_text(stdscr, f"scale deployment: {selected_deploy}", f"command: {ssh_cmd_scale}\n\noutput:\n{scale_output}")
                elif selected_option == "mariadb":
                    conf_path = find_application_conf(repo_dir, selected_namespace)
                    if not conf_path:
                        smdp_path = find_smdp_yaml(repo_dir, selected_namespace)
                        if smdp_path:
                            env_dict = parse_smdp_yaml(smdp_path)
                            reporting = {
                                "host": env_dict.get("DB_HOST", "localhost"),
                                "port": env_dict.get("DB_PORT", "3306"),
                                "username": env_dict.get("DB_USER", "root"),
                                "password": env_dict.get("DB_PASSWD", ""),
                                "dbname": env_dict.get("DB_NAME", "")
                            }
                            cassandra = {
                                "host": env_dict.get("CASSANDRA_HOST1", "localhost"),
                                "port": env_dict.get("CASSANDRA_PORT", "9042"),
                                "keyspace": env_dict.get("CASSANDRA_KEYSPACE", ""),
                                "username": env_dict.get("CASSANDRA_USER", ""),
                                "password": env_dict.get("CASSANDRA_PASSWD", "")
                            }
                            source = "smdp.yaml"
                        else:
                            reporting = {}
                            cassandra = {}
                            source = None
                    else:
                        source = "application.conf"
                        try:
                            with open(conf_path, "r", encoding="utf-8") as f:
                                content = f.read()
                        except Exception as e:
                            content = "error reading application.conf: " + str(e)
                        reporting = {}
                        cassandra = {}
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
                        cass_match = re.search(r"cassandra\s*\{(.*?)\}", content, re.DOTALL)
                        if cass_match:
                            cass_block = cass_match.group(1)
                            for line in cass_block.splitlines():
                                line = line.strip()
                                if line and not line.startswith("#"):
                                    kv = re.match(r"(\w+)\s*=\s*(\".*?\"|\S+)", line)
                                    if kv:
                                        key = kv.group(1)
                                        if key.lower() == "hosts":
                                            val = kv.group(2).strip('"')
                                            host = val.split(",")[0].strip() if val else "localhost"
                                            cassandra["host"] = host
                                        else:
                                            val = kv.group(2).strip('"')
                                            cassandra[key] = val
                        source = "application.conf"
                    if not source:
                        output = f"neither application.conf nor smdp.yaml found for namespace '{selected_namespace}'."
                    else:
                        mariadb_cmd = "not enough data to build mariadb command."
                        cassandra_cmd = "not enough data to build cassandra command."
                        if reporting:
                            host = reporting.get("host", "localhost")
                            port = reporting.get("port", "3306")
                            username = reporting.get("username", "root")
                            password = reporting.get("password", "")
                            dbname = reporting.get("dbname", "")
                            mariadb_cmd = f"mysql -h {host} -P {port} -u {username} -p{password} {dbname}"
                        if cassandra:
                            host = cassandra.get("host", "localhost")
                            port = cassandra.get("port", "9042")
                            keyspace = cassandra.get("keyspace", "")
                            username = cassandra.get("username", "")
                            password = cassandra.get("password", "")
                            cassandra_cmd = f"cqlsh {host} {port} -u {username} -p {password} {keyspace}"
                        output = (f"source: {source}\n\nmariadb connection command:\n{mariadb_cmd}\n\n"
                                  f"cassandra connection command:\n{cassandra_cmd}")
                    display_text(stdscr, "database connection commands", output)
                elif selected_option == "cassandra":
                    stdscr.clear()
                    safe_addstr(stdscr, 2, 2, "cassandra feature not implemented separately.", curses.A_BOLD)
                    stdscr.refresh()
                    stdscr.getch()
            # End of Namespace Selection loop.
            break  # Go back to main menu after finishing one environment type selection.
        # End of environment type loop.
    # End of main menu loop.

if __name__ == "__main__":
    curses.wrapper(main)
