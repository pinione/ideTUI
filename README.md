You know what you need to know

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
