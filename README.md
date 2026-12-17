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
- **jumphost DB** lists independent labels from `[jump-hosts-db]`. Set each target
  to an IP or jump host key for the VM where you run `mysql` or `cqlsh`.
  Azure identity is the default. Use `user@IP` for a local VM account.
  Enter database commands yourself after login. Keep passwords out of config.ini.

Example config.ini entries (replace sample values and merge existing sections):

```ini
[environments]
env1 = MyApp, prod, https://github.com/example/repo.git, jump1

[jump-hosts]
jump1 = subscription, resourceGroup, vmName, francecentral

[jump-hosts-db]
MyApp prod = 10.0.0.20
MyApp preprod = dbadmin@10.0.0.21
Shared tools = jump1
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
just like **jumphost**. Only the standalone **jumphost DB** menu reads `[jump-hosts-db]`.
The second hop uses regular SSH from that VM to the configured tools host.
Configure SSH access on the Azure VM and install mysql or cqlsh on the tools host.
The tools host needs network access to the database. Leave database passwords
out of config.ini. The main **jumphost DB** menu still opens only the Azure session.
