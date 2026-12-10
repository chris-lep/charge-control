# Security policy

Charge Control runs a small helper as root through `pkexec`. If you find a way to make it
write anything it shouldn't, or run code as root, please report it privately through
[GitHub](https://github.com/chris-lep/charge-control/security/advisories/new) instead of
opening an issue.

The helper runs from wherever the app is installed, usually a clone in the user's home
directory. Software that can already write to that clone can change what runs as root at the
next authentication, as with any program the user starts. Keep the clone in a directory only
its owner can write to.
