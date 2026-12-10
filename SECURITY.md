# Security policy

Charge Control runs a small helper as root (through `pkexec`) and can write a systemd unit to
`/etc/systemd/system`. A bug in either can affect the whole system, so security reports are
welcome.

## Reporting a vulnerability

Report it privately through GitHub:
[Report a vulnerability](https://github.com/chris-lep/charge-control/security/advisories/new).
Please do not open a public issue for it.

A useful report says which version or commit it affects, what an attacker can do and how to
reproduce it. Expect a first reply within a week. Fixes go into the next release, and the
advisory is published once that release is out.

## Supported versions

Only the latest release gets security fixes.

## What is in scope

- `src/chargecontrol/helper.py`, the root helper: anything that lets a request write outside
  the three threshold and behaviour files of a real battery, write values it should reject,
  or run code as root.
- The systemd unit the helper generates: anything that gets other content into it than
  validated battery names and numbers.
- How the app starts the helper (`src/chargecontrol/privileged.py`).

The helper runs from wherever the app is installed, usually a clone in the user's home
directory. Software that runs as that user can change the clone, and with it what runs as root
at the next authentication. The same applies to any program the user starts, so this does not
count as a vulnerability. Keep the clone in a directory that only its owner can write to.
