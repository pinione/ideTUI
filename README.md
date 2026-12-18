# ideTUI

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

- **jumphost** lists application names and environment types from `[environments]`.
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
jump1 = subscription, resourceGroup, vmName, francecentral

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

Open **jumphost status** after Azure login. The fourth field in each
`[environments]` entry can be an IP, `user@IP`, or a `[jump-hosts]` key.
IP lookup checks public and private addresses across enabled subscriptions.
Named hosts are queried directly. If several VMs share an IP, check the
subscription and resource group before selecting one. **Lookup problems**
lists unmatched hosts and subscription errors.

Select a VM to refresh its status or choose **Start VM** for stopped or
deallocated machines. Confirm the VM before starting it. The menu waits for
Azure to finish and refreshes the state. **Refresh all** repeats discovery.
A released dynamic IP cannot identify a deallocated VM. Use a named jump
host in that case. Starting a VM requires permission and can incur charges.
