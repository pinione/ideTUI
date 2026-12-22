# ideTUI

[Operator Guide (PDF)](output/pdf/ideTUI-Operator-Guide.pdf) · [Editable guide (Markdown)](docs/operator-guide.md)

## Local configuration

For a new checkout, run `cp -n config.example.ini config.ini` in the project
directory. Edit `config.ini` with your own environment and host settings.
Git ignores this local file. Keep only sample values in `config.example.ini`.

If upgrading from a version that tracked `config.ini`, back up your local
configuration outside the repository before pulling and restore it afterwards.

## Interactive jump hosts

Run `az login` first. Use the existing JIT menu if the VM requires temporary access.
Both login menus open an interactive Azure SSH session without cloning repositories.
Type `exit` to return to the main menu.

- **jumphost** shows one entry per configured IP, listing all matching applications and environment types from `[environments]`.
  The fourth field is an IP or a key from `[jump-hosts]`. The optional fifth field
  selects a kubectl context.
- **jumphost DB** lists configured environments and engines. Select MySQL or
  Cassandra to open a shell on the same second host used by **databases → connect**.
  No database client starts. The old `[jump-hosts-db]` section is ignored.

Example config.ini entries (replace sample values and merge existing sections):

```ini
[environments]
env1 = MyApp, prod, https://github.com/example/repo.git, jump1

[jump-hosts]
jump1 = subscription, resourceGroup, vmName, francecentral, MyApp

[db-ssh]
MyApp prod = dbadmin@db-tools.internal
```

## Database sessions

Select a namespace, then **databases**. **show commands** displays the generated
commands including passwords. **connect** lists usable clients by source.
**connect** passes the configured password to mysql or cqlsh automatically.
Both remote shells set HISTFILE to /dev/null before running the next command.
Passwords in arguments can still appear in process listings and command logs.
Exit the client and press Enter to return to the menu.

Use the application name and environment type separated by a space as the key.
For separate MySQL/MariaDB and Cassandra tools hosts, add these sections to config.ini:

```ini
[db-ssh-mysql]
MyApp prod = dbadmin@mysql-tools.internal

[db-ssh-cassandra]
MyApp prod = cassadmin@cassandra-tools.internal
```

If the selected client has no entry for that environment, the existing
`[db-ssh]` entry for the same environment is used. You can keep a shared
default and override only Cassandra.

The first hop always uses the fourth field of the selected `[environments]` entry,
just like **jumphost**.
The second hop uses regular SSH from that VM to the configured tools host.
Configure SSH access on the Azure VM and install mysql or cqlsh on the tools host.
The tools host needs network access to the database. Leave database passwords
out of config.ini.

## Jump host power status

Open **jumphost status** after Azure login. Match the first field in
`[environments]` with the fifth field in `[jump-hosts]`. Only the application
name is used for this match. Spaces and case are ignored. Both environment
types below use a single VM lookup and share one status row.

```ini
[environments]
env1 = Uttobi1, prod, https://example.org/prod.git, 10.0.0.10
env2 = Uttobi1, preprod, https://example.org/test.git, 10.0.0.10

[jump-hosts]
jump1 = subscription, resourceGroup, vmName, francecentral, Uttobi1
```

The fourth environment field still verifies the IP or explicit jump host key.
For VM status, supply the application name even when using an explicit key.
Database SSH routes still use the application and environment type together.

The status menu queries each candidate once with az vm show and checks the
configured IP against its private and public addresses. It never enumerates
subscriptions or all VMs. Missing, ambiguous or mismatched mappings appear in
**Lookup problems**. Use explicit keys for overlapping private networks.

Select a VM to refresh its status or choose **Start VM** for stopped or
deallocated machines. Confirm the VM before starting it. The menu waits for
Azure to finish and refreshes the state. **Refresh all** repeats discovery.
A released dynamic IP cannot identify a deallocated VM. Use a named jump
host in that case. Starting a VM requires permission and can incur charges.

## Kubernetes

Select an environment and namespace, then **kubernetes**. The header shows the
environment, namespace and context. Production is marked in red. Without a
configured context, the first cluster action reads the current context on the
Azure host and uses it for the rest of that menu session. The last namespace
is preselected per application and environment in
`~/env_repos/.idetui-namespaces.json`.

| View | Actions |
| --- | --- |
| Health dashboard | Readiness, restarts, waiting and termination reasons, replica availability, PVCs, failed jobs, warning events and pod metrics |
| Pods | Logs, live and previous logs, describe, Bash or sh, YAML, CPU and memory, delete |
| Deployments | Images, describe, replica sets, scale, restart, rollout status, history and rollback to a chosen revision |
| Networking | Services, ingresses, endpoints and network policies |
| Configuration | ConfigMaps and YAML, Secret names and key names |
| Storage | Namespace PVCs, cluster-wide PVs and storage classes |
| Jobs & CronJobs | Lists, details, job logs, run a new job from a CronJob, suspend and resume |
| Events | All events, warnings and live watch |
| Resource usage | CPU and memory by pod via kubectl top pods |

Use arrows and Enter to select, Esc to go back and type to filter searchable lists.
In text views use **/** to search, **N** for the next match, **Q** to return,
and arrows, PageUp, PageDown, Home or End to navigate. In refreshable views
**R** reloads and **A** cycles through off, 5 s and 10 s. The dashboard starts
at 10 s and rollout status at 5 s. Dashboard **L** and **D** open pod selection
for logs and describe. Stop live streams with Ctrl+C and leave a shell with exit.

The dashboard batches six reads into one SSH connection. Unavailable data
is reported separately. Metrics require the cluster metrics API. The user on
the jump host needs appropriate Kubernetes permissions. Review the target
and action before confirming any changes. Deleting a standalone pod may
remove it permanently. Secret values are excluded from the Secrets views.
Logs, ConfigMaps, describe and pod YAML can contain sensitive data.

### Compare environments

Compare the selected application and namespace with another configured
environment and namespace. Git comparison reads plain Kubernetes YAML in
both checkouts and checks namespace-local application.conf files for changes.
It does not render Helm or Kustomize. Live comparison reads Deployments and
ConfigMaps in each cluster. Images show both versions. Changes to environment
variables, envFrom, resources, command, args and ConfigMap data show field
names only. Workloads and containers are matched by name. This is a read-only
comparison of selected fields, not a full manifest diff.

## Application links

Select an application, environment and namespace, then **GUI**. Choose a domain
to open `https://<domain>` in the workstation's default browser. The list
stays open for more selections. No new config.ini settings are needed.

The list comes from literal container environment values in Deployment YAML
in the checked-out Git repository. An explicit metadata.namespace takes
precedence over the namespace directory. Example container fragment:

```yaml
env:
  - name: FQDN_WHITELIST
    value: "shop.example.org, admin.example.org"
```

The list is searchable and deduplicated. Use DNS hostnames without schemes,
ports, wildcards or paths. The scanner does not resolve valueFrom or render templates.

### Shared GUI

Add an HTTPS link per namespace to config.ini.

```ini
[shared-ui]
orders = https://shared.example.org
```

When you select the `orders` namespace, **shared GUI** appears beside **GUI**
and opens the configured link directly in your default browser. The same link
applies across environments with that namespace, regardless of FQDN_WHITELIST.

### SSH agent forwarding

To let SSH on the Azure jump host authenticate to DB tools using your local
agent, add the following to config.ini and restart the app.

```ini
[ssh]
forward_agent = true
```

This adds `-A` to every Azure SSH session, including Kubernetes commands.
Only enable it if you trust all Azure jump hosts. Users with access to the
forwarded agent socket can use your keys for authentication during the session.
The app does not request further forwarding to the DB tools host.

Run `ssh-add -l` locally and on the Azure jump host to check the available
keys. The app must inherit SSH_AUTH_SOCK and the SSH server must allow
forwarding. With false or no setting, the app leaves OpenSSH defaults unchanged.

### Grafana

Choose Grafana from the main menu to search by name and open a site or dashboard in the default browser. Add one HTTP or HTTPS URL per name in config.ini.

```ini

[grafana]
PREPROD = https://grafana-preprod.example.org
PROD = https://grafana-prod.example.org
```

### Confluence search

Search your Confluence site once in a browser. Copy the HTTPS results URL into
config.ini and replace the search term with `{namespace}`. For example:

```ini
[confluence]
search_url = https://your-team.atlassian.net/wiki/search?text={namespace}
```

Restart ideTUI and choose Confluence in the namespace menu. The default browser
opens the search using the selected namespace and your existing browser login.
The option stays hidden without a valid HTTPS template containing `{namespace}`.
