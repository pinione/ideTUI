# ideTUI Operator Guide

English edition · 18 December 2026 · Application revision `cc834dc`

## Find your starting point

ideTUI is a terminal interface for teams that keep environment manifests in Git and reach Kubernetes and database systems through Azure jump hosts. Start with the task you want to perform.

| Task | Route from the main menu |
| --- | --- |
| Investigate a service | Application > environment > namespace > kubernetes > Health dashboard |
| Open a pod shell | Application > environment > namespace > kubernetes > Pods > exec bash or exec sh |
| Review release differences | Application > environment > namespace > kubernetes > Compare environments |
| Connect to a database | Application > environment > namespace > databases > connect |
| Get a shell on a VM | jumphost for the Azure VM or jumphost DB for the second host |
| Check whether a VM is on | jumphost status > select the VM |
| Request temporary access | jumphost jit > select a configured VM |
| Sign in or check accounts | az login or az account list |

### Where commands run

```text
Workstation     Git checkout + config.ini + ideTUI
    |
    +-- Azure SSH --> Environment VM
                         |
                         +-- kubectl --> Kubernetes API
                         |
                         +-- SSH --> Tools VM --> mysql or cqlsh
```

Git supplies the namespace list and connection settings. The Azure VM supplies the Kubernetes context. The tools VM supplies the database client and resolves the database address. A successful connection to one layer does not verify the next.

> Before changing anything, read the environment, namespace and context. A production label is a visual cue. Your Azure, SSH, Kubernetes and database identities determine what you can actually do.

## Install and run

Use a color-capable terminal on a Unix-like workstation. The application reads config.ini from the current working directory. Start it from the project root.

### Prepare each machine

| Location | Requirements |
| --- | --- |
| Workstation | Python 3 with curses and PyYAML, Git, Azure CLI with the SSH extension, OpenSSH and curl for JIT. Allow local writes under ~/env_repos. |
| Azure jump host | kubectl, a working kubeconfig, cluster network access and permission for the chosen operations. SSH access to the tools host is required for database sessions. |
| Database tools host | A compatible login shell, mysql for MySQL or MariaDB, or cqlsh for Cassandra. Check database DNS and routing here. |

### First installation

```bash
git clone https://github.com/pinione/ideTUI.git
cd ideTUI
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install PyYAML
python3 -c "import curses, yaml"
az extension show --name ssh
# If the SSH extension is missing
az extension add --name ssh
cp -n config.example.ini config.ini
```

Edit config.ini using the next page. Replace all sample targets. Configure Git credentials for the environment repositories before opening the app.

```bash
python3 tui.py
```

### First read-only check

Choose az login and complete the device-code flow. Check az account list. Open a preprod application and select a namespace. Choose kubernetes > Pods > show pods. Verify the header and pod names against the intended cluster before exploring other actions.

> The workstation does not need a local kubeconfig for these operations. The remote Azure user must be able to run kubectl on the selected VM.

## Configure an environment

The following example defines two environments for one application. Replace the sample repository URLs, addresses, subscription ID, VM information and contexts with your own values. Keep each entry on one line.

```ini
[environments]
env1 = Shop, preprod, https://example.org/shop-test.git, jump1, aks-test
env2 = Shop, prod, https://example.org/shop-prod.git, 10.0.0.8, aks-prod

[jump-hosts]
jump1 = SUBSCRIPTION_ID, rg-test, vm-jump-test, francecentral, Test VM

[db-ssh]
Shop preprod = ops@tools-test.internal

[db-ssh-mysql]
Shop prod = sql@mysql-tools.internal

[db-ssh-cassandra]
Shop prod = cass@cql-tools.internal
```

### How the entries fit together

| Field or section | Interpretation |
| --- | --- |
| env1, env2 | Unique INI keys. The first two values supply the application name and environment type. Keep each pair unique. |
| Repository | Third value. Git clones or updates this URL. A comma separates fields, so do not put literal commas inside values. |
| Azure host | Fourth value. Use an IP or a key in [jump-hosts]. For user@IP the application uses the IP and Azure sign-in. |
| Kubernetes context | Optional fifth value. Omit it to use the current context on the Azure host. Explicit contexts help distinguish clusters. |
| [jump-hosts] | Subscription, resource group, VM name, region and optional description. Use the subscription ID for JIT. |
| [db-ssh] | Default second SSH host. The key joins the application and type with one space. |
| Engine overrides | [db-ssh-mysql] and [db-ssh-cassandra] take precedence for the matching engine. The old [jump-hosts-db] section is ignored. |

> Restart ideTUI after editing config.ini. Git ignores the local file. Keep credentials out of the tracked example and avoid putting passwords in repository URLs.

## Navigate the terminal

Use the main menu to choose an application or a jump host action. Inside an application, choose its environment type, namespace and either kubernetes or databases.

### Keyboard reference

| Key | Where it works |
| --- | --- |
| Up / Down, Enter | Move through a menu and activate the highlighted entry. |
| Esc, Go Back | Leave a submenu. Esc also cancels a confirmation. Select Exit at the main menu to quit. |
| Type, Backspace | Filter a searchable list, then edit the filter. If no entry matches, the filter clears. |
| Q | Close a text view or return from a menu without a search box. In a search box, Q is a character. |
| Arrows, PgUp / PgDn | Scroll a text view. Home and End jump to the first and last pages. |
| /, N | Enter a case-insensitive search, then advance to the next match. |
| R, A | Refresh a supported view or cycle automatic refresh through off, 5 seconds and 10 seconds. |
| L, D | From Health dashboard, choose a pod for logs or describe. |
| Ctrl+C, exit | Stop a live stream with Ctrl+C. Type exit inside a remote shell to leave it. |

### Read the header

```text
PROD  Shop  |  checkout  |  aks-prod
Pods
```

After namespace selection the header identifies the environment type, application, namespace and context. The types prod and production appear in red. Without a configured context, the header initially says current context. The first regular cluster action reads the remote context and reuses it within that Kubernetes menu session.

The last namespace is preselected separately for each application and environment. The selection still requires Enter. ideTUI stores the names in ~/env_repos/.idetui-namespaces.json.

> Automatic refresh runs only while the view is open. Dashboard refresh starts at 10 seconds and rollout status at 5 seconds. Other refreshable views start with automatic refresh off.

## Azure access and VM status

Use az login for device-code authentication. The az account list screen displays account information as JSON. Both are available without opening a Git repository.

### Choose the right shell

| Menu | What happens after selection |
| --- | --- |
| jumphost | Select an application and type. ideTUI resolves the fourth environment field and opens an interactive Azure SSH session. |
| jumphost DB | Select the application, type and engine. ideTUI opens the environment VM and then runs SSH to the tools host. It stops at a shell prompt. |
| jumphost status | Look up the Azure VMs from [environments]. The second SSH hosts are outside this inventory. |

A named jump host is resolved with az vm show. The SSH route prefers the first public address and falls back to a private address. For a specific private route, put the intended IP in the environment entry.

### Check or start a VM

1. Open jumphost status. For direct IPs, ideTUI searches public and private IPs in enabled subscriptions. Named hosts use the configured VM identity.
2. Check the subscription, resource group and VM name. Repeated private addresses can produce multiple matches. Lookup problems lists missing hosts and failed subscription queries.
3. Choose Refresh status to check a single VM or Refresh all to rediscover the inventory.
4. For VM stopped or VM deallocated, choose Start VM. Review the target and confirm. The tool rechecks the state and, for IP entries, the address before it offers confirmation.
5. Wait for Azure to complete the start request and refresh the status. A running VM may still be starting SSH or waiting for network access.

### Missing IP after deallocation

If a dynamic public IP has been released, the old address may no longer locate the machine. Configure a named entry under [jump-hosts] and reference its key from [environments].

> Starting a VM can incur charges. The menu offers no stop or deallocate action. Follow your team's process for returning temporary VMs to their normal state.

## Temporary access and Git

### Request just-in-time access

The jumphost jit menu uses named entries from [jump-hosts]. Selecting the VM starts the request immediately. Check its name and description before pressing Enter.

1. ideTUI runs curl against v2.com7.pl/IP/ to obtain the workstation's external IP. This is a third-party endpoint called over plain HTTP.
2. It asks Azure for access to port 22 for one hour from that IP using az rest and the default JIT policy in the configured region.
3. The screen shows the request command and Azure response. Check the result before attempting SSH. The request does not start a stopped VM.

The implementation supplies the fixed justification "testing a new version of the product". If that does not describe the activity, or the IP service is unsuitable for your network, use your organization's approved JIT workflow instead.

### Understand the environment checkout

```text
~/env_repos/
    Shop_preprod/
        checkout/
            namespace.yaml
            application.conf
            deployment.yaml
    Shop_prod/
    .idetui-namespaces.json
```

Opening an environment clones the repository to ~/env_repos/APP_TYPE on first use. Later visits compare the configured URL with origin before running git pull. An existing directory without .git, a different origin or a failed operation stops discovery and opens an error screen.

### Make a namespace visible

The scanner walks .yaml and .yml files, including multi-document manifests, and collects unique names from Namespace objects. A deployment with only metadata.namespace does not add a menu item. Unreadable or invalid YAML may be skipped.

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: checkout
```

Git terminal prompts are disabled. Prepare a credential helper or SSH credentials in advance. Keep the checkout free from local edits that could block a pull.

## Health dashboard

Open kubernetes > Health dashboard for a first assessment. ideTUI runs six read commands over one Azure SSH connection per refresh. The following example illustrates how to interpret the display.

```text
NAMESPACE HEALTH
Pods          3/4 ready   1 pending   7 restarts
Deployments   1/2 available
PVC           1/1 bound
Jobs          0 failed / 2
Warnings      2 event records
Usage         CPU 430m    Memory 850 MiB    (3 pods reporting)

PROBLEMS
Error    Pod/worker-1  FailedScheduling
Warning  api-1         BackOff  Back-off restarting failed container
```

| Indicator | What it measures |
| --- | --- |
| Pods | Ready conditions among pods that have not succeeded. Completed pods are counted separately. Restart totals include init and regular containers in the remaining pods. |
| Deployments | Deployments whose available replicas meet the desired count. A deployment scaled to zero may be counted as available. |
| PVC and Jobs | Bound claims and Jobs with a true Failed condition. A retry in progress may not count as a failed Job. |
| Warnings | Warning event records currently returned by the API. One record can represent repeated occurrences. |
| Usage | Totals from kubectl top pods. Check the reporting count before interpreting CPU or memory as a namespace total. |

### Investigate a pod with repeated restarts

1. Press D, choose the pod and inspect the container state and recent events.
2. Open Pods > previous logs for the last terminated container instance. If several containers are listed, select the failing one.
3. For OOMKilled, review the memory limit in pod YAML and current resource usage. A current sample cannot show a past peak.
4. For Pending or FailedMount, check Events > warning events and Storage > PVC. For ImagePullBackOff, verify the image tag and the event message.

> A warning that a section is unavailable means the read failed. Do not interpret missing metrics, denied requests or an incomplete report as a healthy result.

## Pods, logs and shell access

Open kubernetes > Pods. Choose an action first, then select a pod by name. When multiple containers are found, logs and shell actions offer a second selector that includes init and ephemeral containers.

| Action | Use and expected result |
| --- | --- |
| show pods | List pods in the current namespace. Readiness, phase and restarts help identify candidates for inspection. |
| show logs | Read the current container log in a searchable text view. |
| live logs | Stream new output with kubectl logs -f. Press Ctrl+C to stop following. |
| previous logs | Read the last terminated instance using --previous. It may have no retained logs. |
| describe pod | Inspect conditions, container states, mounts and events. |
| exec bash / exec sh | Open an interactive /bin/bash or /bin/sh through Azure SSH. The chosen shell must exist in the running container. |
| resource usage | Run kubectl top pods. The same action is available at the Kubernetes menu root. |
| pod YAML | View the live pod specification and status, including values that may be sensitive. |
| delete pod | Confirm deletion of the selected pod. The owning controller determines whether a replacement appears. |

### Equivalent commands on the Azure host

```bash
kubectl --context aks-test -n checkout logs api-1 -c app --previous
kubectl --context aks-test -n checkout exec -it api-1 -c app -- /bin/sh
kubectl --context aks-test -n checkout get pod api-1 -o yaml
kubectl --context aks-test -n checkout top pods
```

The examples use a sample namespace and pod. Replace both before testing. If a pod disappears during selection, refresh show pods and select its replacement.

> An interactive shell can change the running container. The TUI does not review commands entered inside it. Avoid deleting a standalone pod unless you have a separate recovery plan.

## Deployments and rollouts

Use kubernetes > Deployments to inspect release state or change a selected Deployment. Review the namespace, context and resource name before confirming a write.

### Inspect a release

| Action | What to check |
| --- | --- |
| show deployments | Compare desired, ready, updated and available replicas in the wide listing. |
| show images | Review image references for containers and init containers in live Deployment templates. |
| describe deployment | Inspect conditions, replicas and events for a selected Deployment. |
| replica sets | Review ReplicaSets and their replica counts, including older sets from previous releases. |
| rollout status | Read the latest rollout status. The view repeats the check every five seconds until you leave or disable refresh. |
| rollout history | Review the available revision numbers and change descriptions before choosing a rollback target. |

### Make a controlled change

| Action | Confirmation and effect |
| --- | --- |
| scale deployments | Enter a non-negative integer. Confirm the new replica count. Zero requests no running replicas. |
| rollout restart | Confirm a restart of the Deployment. Kubernetes replaces pods according to its rollout strategy. |
| rollback | Choose a revision from the history and confirm rollout undo for that revision. This changes the live Deployment. |

### Verify the outcome

1. Record the current revision and image references. Confirm you have selected the intended application and environment.
2. Review the proposed command. Cancel is selected initially. Move to Confirm and press Enter only for the intended action.
3. Return to rollout status, then check show pods and warning events. Use previous logs for containers that restart during rollout.
4. Compare the resulting state with the intended Git configuration. A separate deployment controller may reconcile the object again.

> Rollback does not revert a Git commit, database migration or external configuration. Treat those changes as separate recovery tasks.

## Networking, configuration and storage

Start from the selected namespace in kubernetes. Use the views below to trace a request from its entry point to a running pod, then check its configuration and storage.

### Networking

| Action | Diagnostic question |
| --- | --- |
| services | Does the Service expose the intended port and selector? |
| ingress | Are the expected hosts and ingress addresses present? |
| endpoints | Does the Service have backend addresses? Compare these with pod readiness. |
| network policies | Which policies exist in this namespace? The listing alone cannot prove that a connection is permitted. |

For a Service with no endpoints, compare its selector with the pod labels in pod YAML. Check describe pod for readiness failures. If the Service has endpoints but external traffic fails, check ingress and relevant network policies.

### Configuration

| Action | What is visible |
| --- | --- |
| config maps | ConfigMap names, key counts and age. |
| config map YAML | Full YAML of a selected ConfigMap. Treat its contents as potentially sensitive. |
| secrets | The standard Secret listing, including names, types and data counts. |
| secret keys | Names of keys in the selected Secret. The template runs on the Azure VM and prints only key names. |

Inspect referenced names and keys before assuming a missing value. The Secret views still need permission to read the underlying resources. Limit access and avoid sharing terminal captures containing configuration.

### Storage

PVC shows claims in the selected namespace. PV and storage classes are cluster-wide, even when a namespace appears in the header. Check a Pending claim against the expected storage class and inspect warning events for provisioning or mount failures.

> A Forbidden response on a cluster-wide view can coexist with working namespace views. Check the exact resource and operation before requesting access.

## Jobs, CronJobs and events

### Jobs & CronJobs

| Action | Behavior |
| --- | --- |
| jobs / cronjobs | List Jobs or scheduled CronJobs with the wide output format. |
| job logs | Select a Job and request logs from all containers of a pod selected by kubectl. A parallel Job can have additional pods. |
| describe job | Inspect Job conditions, completion counts and event messages. |
| describe cronjob | Review the schedule, suspension state and the last scheduled run. |
| run cronjob | Create a one-off Job from the selected CronJob template. The generated name includes a timestamp. |
| suspend cronjob | Set spec.suspend to true. A Job already running is a separate resource. |
| resume cronjob | Set spec.suspend to false. Check for missed schedules before resuming. |

Run, suspend and resume each require confirmation. Before a manual run, check for active executions and whether repeating the task could duplicate business operations.

### Events

| Action | Behavior |
| --- | --- |
| show events | Show records newest first using the latest observation time, last timestamp, event time or creation time, as available. |
| warning events | Apply the type=Warning field selector and display the same detailed format. |
| live events | Start kubectl get events --watch. Stop the live stream with Ctrl+C. |

### Trace a failed scheduled task

1. Read describe cronjob and identify the expected run time. Confirm the schedule is active.
2. Find the Job in jobs and inspect describe job. Review job logs for application errors.
3. If no pod started, use warning events to check for scheduling, image or volume problems. Inspect the relevant pod if one exists.
4. After resolving the issue, decide whether a manual run is appropriate. Verify the new Job and its completion count.

Event records can expire. An empty view does not establish that an incident never occurred.

## Compare environments

Compare environments checks two configured environments of the same application. It reads Git checkouts and live resources. No synchronization or deployment is performed.

### Run a comparison

1. Start in the source environment and select the source namespace.
2. Open kubernetes > Compare environments. Select the destination environment. ideTUI clones or updates its repository.
3. Select the destination namespace. The source name is preselected when it exists on both sides. Different namespace names are supported.
4. Check the Left and Right labels before interpreting additions and removals.

### Read the report

```text
Left: preprod/checkout  ->  Right: prod/checkout

GIT  (local checkouts)
Image Deployment/api/app  registry/api:2.5 -> registry/api:2.4
Deployment/api/app/env/LOG_LEVEL  changed

LIVE  deployments
Image Deployment/api/app  registry/api:2.5 -> registry/api:2.3

LIVE  configmaps
ConfigMap/routing/FEATURE_X  only on left
```

Git comparison examines plain YAML for Deployments, StatefulSets, DaemonSets, ConfigMaps, Jobs and CronJobs. It also checks application.conf files under namespace directories. It does not render Helm or Kustomize templates.

Live comparison requests Deployments and ConfigMaps from both clusters. The report matches workloads and containers by name. It shows image references and marks differences in environment variables, envFrom, resources, command, args and ConfigMap data without printing their values.

### Understand the limits

A changed image tag is shown in full. An application.conf change is reported at file level. Resource renames can appear as separate left-only and right-only entries. Check skipped-file and unavailable-resource warnings.

> Each section compares left with right. The tool does not calculate Git-to-live drift within one environment. A clean report covers only the fields inspected.

## Connect to a database

Choose the route that fits the task. Both routes use the environment's Azure VM as the first hop and a separate tools host as the second.

| Route | Result |
| --- | --- |
| Main menu > jumphost DB | Open an interactive shell on the tools host. No repository checkout or database login is required. |
| Namespace > databases > show commands | Display discovered commands, source files and parsing errors. Generated commands contain passwords in plain text. |
| Namespace > databases > connect | Select a generated MySQL or Cassandra command and run the client on the tools host. The menu appears when a command is available. |

### Follow the two SSH hops

```text
[1/2] Azure: operator@jump-test | SSH to sql@tools-test.internal
Enter passphrase for key ...
[2/2] DB tools: sql@tools-test | starting mysql | database host: db.test
```

The first line identifies the Azure session. Enter the private key passphrase if requested by the second SSH connection. The second line identifies the actual machine that launches the client, along with the database address.

The client uses the tools account's interactive login shell. MySQL uses [db-ssh-mysql] and Cassandra uses [db-ssh-cassandra]. Each can fall back to [db-ssh] when its environment entry is absent. A present but invalid entry needs correction.

### Close a session

Use the client's exit command and press Enter when prompted. On failure, the tools host prints the exit code and, when available, uses getent to check the database name. Read the result before disconnecting. A second prompt returns to the TUI.

> The client receives the database password as an argument. Both remote shells set HISTFILE to /dev/null, but process listings and command logs may still expose credentials. Use only trusted terminals and approved accounts. Do not copy command previews into tickets or screenshots.

## Database settings in Git

Discovery uses the selected checkout. Place application.conf and smdp.yaml under a directory whose name matches the namespace exactly. The first matching file of each kind is used. Deployment files are scanned separately.

### MySQL and MariaDB

| Source | Fields and precedence |
| --- | --- |
| application.conf | The reporting block supplies host, port, username, password and dbname. Use one assignment per line. Its presence as a file prevents the smdp.yaml reporting fallback. |
| smdp.yaml | If application.conf is absent, the first container's literal env values supply DB_HOST, DB_PORT, DB_USER, DB_PASSWD and DB_NAME. |
| deployment.yaml or .yml | Each Deployment container with DB_URL is evaluated separately using DB_USERNAME and DB_PASSWORD. An explicit metadata.namespace takes precedence over the directory name. |

```yaml
# Container fragment, illustrative values only
env:
  - {name: DB_URL, value: "r2dbcs:pool:mysql://db.test:3307/orders"}
  - {name: DB_USERNAME, value: "demo"}
  - {name: DB_PASSWORD, value: "EXAMPLE_ONLY"}
```

Supported URL forms include mysql, mariadb, JDBC and pooled or unpooled R2DBC. The default port is 3306. URL query options are not passed to mysql. Even for r2dbcs the tool supplies no explicit SSL mode. Verify the client's TLS settings before connecting.

### Cassandra

```text
datastax-java-driver {
  basic.contact-points = ["10.0.0.11:9042", "10.0.0.12:9042"]
  advanced.auth-provider {
    username = "demo"
    password = "EXAMPLE_ONLY"
  }
}
cassandra { keyspace = orders }
```

The first valid non-loopback, non-unspecified IP wins. A supplied port overrides the configured port. The default is 9042. The parser also reads cassandra settings and smdp.yaml variables such as CASSANDRA_HOST1, CASSANDRA_PORT, CASSANDRA_KEYSPACE, CASSANDRA_USER and CASSANDRA_PASSWD. It supports selected substitutions, not full HOCON evaluation. Kubernetes valueFrom references are not resolved.

## Troubleshoot by connection layer

Start at the last successful step. Keep the environment, namespace, context, failing action and exact error in your notes. Remove passwords, tokens and sensitive infrastructure details before sharing them.

| Symptom | Next check |
| --- | --- |
| Environment missing | Read the startup warning. Verify the working directory, [environments] section, four required fields and unique INI keys. |
| Repository error | Verify Git credentials and the local origin. A changed URL does not retarget an existing checkout. Preserve local changes before moving an obsolete directory aside. |
| No namespaces | Look for a valid Namespace document containing metadata.name. A rendered cluster namespace alone is insufficient. |
| VM missing or unreachable | Check az account list, jumphost status and the address. Verify private network routing, port 22 and any JIT policy. |
| Azure SSH succeeds, then fails | Check the second target and SSH key from the Azure VM. A private key passphrase and a database password serve different logins. |
| Forbidden or missing metrics | Check the context and authorization for the exact resource. Verify that the metrics API is available before relying on top pods. |
| Previous logs unavailable | Confirm that the chosen container restarted and that a previous instance is still available. |
| Invalid DB_URL | Verify the scheme, host and numeric port. An unresolved port placeholder or a list of hosts can fail parsing. |
| Unknown server host (2005) | Use jumphost DB and check the exact database name from that tools VM. Check DNS and the source configuration before changing credentials. |
| Missing Cassandra host | Inspect basic.contact-points for a usable IP. Verify the selected namespace and the actual application.conf path. |

### Read-only checks on the appropriate host

```bash
# Azure jump host
kubectl config current-context
kubectl --context aks-test -n checkout auth can-i list pods

# Database tools host
hostname
getent ahosts db.test
command -v mysql
command -v cqlsh
```

## Maintenance and handover

### Update the application

Run these commands from the ideTUI checkout. Keep the application repository separate from the environment repositories managed under ~/env_repos.

```bash
git status --short
git pull --ff-only
. .venv/bin/activate
python3 -B -m unittest
python3 tui.py
```

If Git reports local changes, review them before updating. For older installations that tracked config.ini, preserve a copy outside the checkout before migrating to the ignored local file. Compare config.example.ini after upgrades and merge only relevant settings.

### Project map

| File or directory | Purpose |
| --- | --- |
| tui.py | Entry point, curses interface, configuration, Azure and SSH commands, Git access and database discovery. |
| kube.py | Kubernetes menu definitions, dashboard calculations, resource snapshots and comparison logic. |
| config.example.ini | Tracked template with illustrative hosts. |
| config.ini | Local environment definitions and SSH routes. Excluded from Git. |
| test_tui.py, test_kube.py | Local unit tests, including simulated command execution, configuration parsing and menu behavior. |
| ~/env_repos/ | Environment checkouts and remembered namespace selections. The checkouts may contain sensitive application files. |

### Acceptance checklist after an update

1. Confirm the application starts without unexpected configuration warnings.
2. Use a preprod environment to verify the namespace and context. Open show pods and refresh the dashboard.
3. Check jumphost DB for both engines. Confirm the remote username and hostname before opening a database session.
4. Verify that Cancel returns from a change prompt without applying it. Leave production changes to a separately approved operation.

> This guide describes application revision cc834dc. Local automated tests exercise code paths and simulated clients. They cannot establish connectivity, permissions, policy compliance or successful execution on your infrastructure.
