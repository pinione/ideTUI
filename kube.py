"""Namespace views and read-only comparisons for the terminal UI."""
import os
import re
from pathlib import Path

import yaml


GROUPS = {
    "Pods": ["show pods", "show logs", "live logs", "previous logs", "describe pod",
             "exec bash", "exec sh", "resource usage", "pod YAML", "delete pod"],
    "Deployments": ["show deployments", "show images", "describe deployment", "replica sets",
                    "scale deployments", "rollout restart", "rollout status", "rollout history", "rollback"],
    "Networking": ["services", "ingress", "endpoints", "network policies"],
    "Configuration": ["config maps", "config map YAML", "secrets", "secret keys"],
    "Storage": ["PVC", "PV", "storage classes"],
    "Jobs & CronJobs": ["jobs", "cronjobs", "job logs", "describe job", "describe cronjob",
                        "run cronjob", "suspend cronjob", "resume cronjob"],
    "Events": ["show events", "warning events", "live events"],
}

LISTS = {
    "show pods": ("get", "pods", "--no-headers"),
    "show deployments": ("get", "deploy", "-o", "wide"),
    "resource usage": ("top", "pods"),
    "replica sets": ("get", "rs", "-o", "wide"),
    "services": ("get", "services", "-o", "wide"),
    "ingress": ("get", "ingress", "-o", "wide"),
    "endpoints": ("get", "endpoints", "-o", "wide"),
    "network policies": ("get", "networkpolicies", "-o", "wide"),
    "config maps": ("get", "configmaps"),
    "secrets": ("get", "secrets"),
    "PVC": ("get", "pvc", "-o", "wide"),
    "PV": ("get", "pv"),
    "storage classes": ("get", "storageclasses"),
    "jobs": ("get", "jobs", "-o", "wide"),
    "cronjobs": ("get", "cronjobs", "-o", "wide"),
}

# A single SSH connection runs all the independent dashboard reads.
HEALTH_READS = {
    "Pods": ("get", "pods", "-o", "json"),
    "Deployments": ("get", "deployments", "-o", "json"),
    "PVC": ("get", "pvc", "-o", "json"),
    "Jobs": ("get", "jobs", "-o", "json"),
    "Warnings": ("get", "events", "--field-selector=type=Warning", "-o", "json"),
    "Usage": ("top", "pods", "--no-headers"),
}


def usage_summary(text):
    cpu = memory = count = 0
    for line in text.splitlines():
        fields = line.split()
        if len(fields) != 3:
            continue
        c = re.fullmatch(r"([0-9.]+)([num]?)", fields[1])
        m = re.fullmatch(r"([0-9.]+)([KMGT]i)?", fields[2])
        if c and m:
            cpu += float(c[1]) * {"n": 1e-6, "u": .001, "m": 1, "": 1000}[c[2]]
            memory += float(m[1]) * {None: 2**-20, "Ki": 2**-10, "Mi": 1, "Gi": 1024, "Ti": 2**20}[m[2]]
            count += 1
    if not count:
        return "No pod metrics available"
    return f"CPU {cpu:g}m    Memory {memory:g} MiB    ({count} pods reporting)"


def dashboard(data, errors):
    summary, issues = [], []
    if "Pods" in data:
        ready = restarts = pending = completed = 0
        for pod in data["Pods"]:
            name, status = pod["metadata"]["name"], pod.get("status", {})
            phase = status.get("phase", "Unknown")
            if phase == "Succeeded":
                completed += 1
                continue
            pending += phase == "Pending"
            healthy = any(c.get("type") == "Ready" and c.get("status") == "True"
                          for c in status.get("conditions", []))
            ready += healthy
            reasons = []
            for container in status.get("initContainerStatuses", []) + status.get("containerStatuses", []):
                restarts += container.get("restartCount", 0)
                state = container.get("state", {})
                reason = (state.get("waiting") or state.get("terminated") or {}).get("reason")
                if reason and reason != "Completed":
                    reasons.append(reason)
                if container.get("lastState", {}).get("terminated", {}).get("reason") == "OOMKilled":
                    reasons.append("previous OOMKilled")
            if not healthy or reasons:
                detail = ", ".join(dict.fromkeys(reasons)) or ("NotReady" if phase == "Running" else phase)
                issues.append(f"{'Warning' if healthy else 'Error'}  Pod/{name}  {detail}")
        summary.append(f"Pods          {ready}/{len(data['Pods'])-completed} ready   {pending} pending   "
                       f"{completed} completed   {restarts} restarts")
    for kind in ("Deployments", "PVC", "Jobs"):
        if kind not in data:
            continue
        problems = 0
        for obj in data[kind]:
            status, name = obj.get("status", {}), obj["metadata"]["name"]
            if kind == "Deployments":
                wanted = obj.get("spec", {}).get("replicas", 1)
                available = status.get("availableReplicas", 0)
                if available >= wanted:
                    continue
                detail = f"{available}/{wanted} available"
            elif kind == "PVC":
                detail = status.get("phase", "Unknown")
                if detail == "Bound":
                    continue
            else:
                if not any(c["type"] == "Failed" and c["status"] == "True"
                           for c in status.get("conditions", [])):
                    continue
                detail = "Failed"
            problems += 1
            issues.append(f"Error  {kind}/{name}  {detail}")
        total = len(data[kind])
        result = f"{problems} failed / {total}" if kind == "Jobs" else f"{total-problems}/{total} " + (
            "available" if kind == "Deployments" else "bound")
        summary.append(f"{kind:<14}{result}")
    if "Warnings" in data:
        summary.append(f"Warnings      {len(data['Warnings'])} event records")
        for event in data["Warnings"]:
            obj = event.get("involvedObject", {})
            issues.append(f"Warning  {obj.get('name', '?')}  {event.get('reason', '')}  {event.get('message', '')}")
    if "Usage" in data:
        summary.append("Usage         " + usage_summary(data["Usage"]))
    return "\n".join(["NAMESPACE HEALTH", *summary, "", *errors, "PROBLEMS",
                      *(issues or ["No problems found in available data."])])


def snapshot(objects):
    """Compare literal settings in memory, displaying only names for changed values."""
    result = {}
    for obj in objects:
        kind, meta = obj.get("kind"), obj.get("metadata") or {}
        if kind not in ("Deployment", "StatefulSet", "DaemonSet", "ConfigMap", "CronJob", "Job"):
            continue
        prefix = f"{kind}/{meta.get('name', '?')}"
        if kind == "ConfigMap":
            for key, value in (obj.get("data") or {}).items():
                result[f"{prefix}/{key}"] = value
            continue
        spec = obj.get("spec") or {}
        if kind == "CronJob":
            spec = spec.get("jobTemplate", {}).get("spec", {})
        pod = spec.get("template", {}).get("spec", {})
        for container in pod.get("containers", []) + pod.get("initContainers", []):
            base = f"{prefix}/{container['name']}"
            result[f"Image {base}"] = container.get("image", "?")
            for item in container.get("env") or []:
                result[f"{base}/env/{item['name']}"] = item
            for key in ("envFrom", "resources", "args", "command"):
                if key in container:
                    result[f"{base}/{key}"] = container[key]
    return result


def git_snapshot(directory, namespace):
    result, skipped = {}, 0
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d != ".git"]
        in_scope = namespace in Path(root).relative_to(directory).parts
        for name in files:
            path = Path(root, name)
            if path.is_symlink():
                continue
            try:
                if in_scope and name == "application.conf":
                    result["application.conf " + str(path.relative_to(directory)).split(namespace + os.sep, 1)[-1]] = path.read_bytes()
                if not name.endswith((".yaml", ".yml")):
                    continue
                for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
                    if not isinstance(doc, dict):
                        continue
                    ns = (doc.get("metadata") or {}).get("namespace")
                    if ns == namespace or (not ns and in_scope):
                        result.update(snapshot([doc]))
            except (OSError, UnicodeError, yaml.YAMLError, TypeError, KeyError, AttributeError):
                skipped += 1
    return result, skipped


def differences(left, right):
    rows = []
    for key in sorted(left.keys() | right.keys()):
        if key in left and key in right and left[key] == right[key]:
            continue
        if key.startswith("Image "):
            change = f"{left.get(key, '-')} -> {right.get(key, '-')}"
        elif key not in left:
            change = "only on right"
        elif key not in right:
            change = "only on left"
        else:
            change = "changed"
        rows.append(f"{key}  {change}")
    return "\n".join(rows) or "No differences in compared fields."
