# Charge Control

A small GTK 4 app for the battery charge settings the Linux kernel exposes in
`/sys/class/power_supply`. Keeping a laptop battery below 100 % most of the time makes it
wear out much more slowly, and most laptops can do that in firmware. Linux exposes the switch,
but most desktops don't show it.

![Charge Control: one battery with the Balanced preset, Keep after reboot on and its health](docs/screenshot.png)

For every battery you can:

- set the **charge limits**: stop charging at a level, and (where the driver has it) only
  start again below a lower level. Presets: *Maximum lifespan* (50–60 %), *Balanced*
  (75–80 %), *Full capacity* (0–100 %), or any custom pair;
- **keep the limits after a reboot** (one switch, see below);
- do a **full charge until reboot**, e.g. before a trip, without losing your limits;
  **Restore limits** brings them back early;
- change the **charging behaviour**: *Normal*, *Pause charging* while plugged in, or *Run on
  battery while plugged in* (useful to recalibrate the battery gauge);
- see the battery's **health**: capacity compared with the design capacity, charge cycles,
  chemistry.

The app also warns when other software sets charge thresholds too (TLP, UPower's own charge
limit, or a boot script, udev rule or tmpfiles.d entry in `/etc`), since that would override
the limits set here.

What it deliberately leaves out, because desktop power settings already cover it: the charge
level and time remaining as a battery meter, power profiles, suspend and lid actions, and
brightness. If your desktop already has a charge limit setting (for example KDE Plasma, or
GNOME 48 and newer), use only one of the two.

## Supported hardware

Any laptop whose kernel driver offers `charge_control_end_threshold` (and optionally
`charge_control_start_threshold` and `charge_behaviour`) in `/sys/class/power_supply/BAT*/`.
Among others, ThinkPads (`thinkpad_acpi`), ASUS (`asus-wmi`), Dell (`dell-laptop`), Huawei,
LG, Samsung, Toshiba, System76 and Framework laptops have such drivers, depending on model and
kernel version. Check yours with:

```sh
ls /sys/class/power_supply/BAT*/charge_control_* /sys/class/power_supply/BAT*/charge_behaviour
```

Drivers differ in what they accept: some only have a stop threshold, some only allow certain
values. If the driver rejects a value, the app shows an error and puts the old limits back. If
it changes a value instead (Dell, for example, has a minimum start of 50 %), the app shows the
limits you got. Batteries of mice, keyboards and headsets are not listed.

## Running

```sh
bin/charge-control       # straight from the repo, or after installing:
charge-control           # or "Charge Control" in your desktop's app menu
```

The app asks for your password once (polkit) and then runs a small root helper for the rest
of the session. If you cancel, it opens read-only. Click **Unlock** to try again.

Requirements:

- `/usr/bin/python3` (3.12 or newer) with PyGObject and GTK 4.12 or newer.
  Package names: `python3-gi gir1.2-gtk-4.0` (Debian/Ubuntu/Mint),
  `python3-gobject gtk4` (Fedora), `python-gobject gtk4` (Arch).
- polkit's `pkexec` and a polkit authentication agent, which every common desktop
  environment runs.
- systemd, for **Keep after reboot**.

The launcher always uses the system Python, because the Python of a virtual environment
usually has no GTK bindings.

## Install / uninstall (menu entry)

```sh
make install      # per user, into ~/.local; no root needed
make uninstall
```

`make install` creates:

| File | What |
|---|---|
| `~/.local/bin/charge-control` | Symlink to `bin/charge-control` in this repo |
| `~/.local/share/applications/io.github.chris_lep.ChargeControl.desktop` | Menu entry, generated from `data/*.desktop.in` |
| `~/.local/share/icons/hicolor/scalable/apps/io.github.chris_lep.ChargeControl.svg` | Icon |

It then refreshes the desktop database and the user icon cache (the latter only if
`icon-theme.cache` already exists). Because the launcher is a symlink, code changes take
effect without reinstalling. After moving the repo, run `make install` again. Use
`make install PREFIX=/some/dir` to install somewhere else.

`make uninstall` doesn't touch the boot unit described below. Switch **Keep after reboot**
off in the app before uninstalling, or remove the unit by hand.

## Keep after reboot

Changes in the app take effect at once, but the kernel doesn't keep them. Some firmware
remembers the thresholds across reboots, and some resets them. **Keep after reboot** writes
one systemd unit, `/etc/systemd/system/charge-control.service`, and enables it. At boot the
unit writes the saved limits again. For a battery `BAT0` limited to 75–80 % it looks like
this:

```ini
# Managed by Charge Control. Change it in the app, or delete this file
# and run: systemctl daemon-reload
# charge-control: BAT0 start=75 end=80

[Unit]
Description=Restore battery charge limits (Charge Control)

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=-/bin/sh -c 'echo 100 > /sys/class/power_supply/BAT0/charge_control_end_threshold'
ExecStart=-/bin/sh -c 'echo 75 > /sys/class/power_supply/BAT0/charge_control_start_threshold'
ExecStart=-/bin/sh -c 'echo 80 > /sys/class/power_supply/BAT0/charge_control_end_threshold'
ExecStart=-/bin/sh -c 'echo auto > /sys/class/power_supply/BAT0/charge_behaviour'
ExecStart=/bin/sh -c 'grep -qx 80 /sys/class/power_supply/BAT0/charge_control_end_threshold'

[Install]
WantedBy=multi-user.target
```

- The stop threshold is first raised to 100. Drivers reject a start threshold above the
  current stop threshold, so this makes the following writes valid whatever the firmware kept.
- The `-` before a command lets the unit go on if a write fails, so a battery that is taken
  out doesn't affect the others. The `grep` at the end makes the unit fail if the stop
  threshold isn't the saved one.
- The charging behaviour goes back to *Normal*, so a forgotten *Pause charging* or *Run on
  battery* never outlives a reboot. (Only for batteries that have `charge_behaviour`.)
- While the switch is on, every change of limits in the app updates the unit. **Full charge
  until reboot** doesn't, because it is meant to be temporary.
- The unit is plain data: it runs no code from this repo. The app's root helper writes it
  only from validated battery names and numbers.

The unit runs once the system is up (`multi-user.target`). It assumes the battery driver has
loaded by then, which is normally the case. Some drivers add the threshold files well after
the battery itself appears, which is why the app doesn't use a udev rule or tmpfiles.d entry.
If the driver loads even later, the unit fails visibly:

```sh
systemctl status charge-control.service
journalctl -b -u charge-control.service
```

To remove it by hand:

```sh
sudo systemctl disable charge-control.service
sudo rm /etc/systemd/system/charge-control.service
sudo systemctl daemon-reload
```

### Moving from TLP or your own boot script

Several tools setting thresholds at boot override each other, and the last one wins. The app
lists the ones it finds above the battery. To let Charge Control manage the limits:

- **TLP:** comment out the `START_CHARGE_THRESH_*` and `STOP_CHARGE_THRESH_*` lines in
  `/etc/tlp.conf` or `/etc/tlp.d/*.conf`. TLP's other power settings keep working.
- **A hand-written service:** `sudo systemctl disable --now <name>.service`, then delete its
  file from `/etc/systemd/system/` and run `sudo systemctl daemon-reload`.
- **A udev rule, tmpfiles.d entry or `/etc/rc.local` line:** delete the line or file.
- **UPower / desktop charge limit:** switch it off in the desktop's power settings.

Then set your limits in the app and switch on **Keep after reboot**.

## Full charge until reboot

This lifts the limit (start 0 %, stop 100 %) and sets the charging behaviour to *Normal*.
The previous limits are remembered in `~/.cache/charge-control/override.json`, so
**Restore limits** works even after closing and reopening the app. A reboot also brings them
back when **Keep after reboot** is on. When it is off, the battery may still charge to 100 %
after a reboot, and **Restore limits** is still there. Setting new limits ends the full charge
too.

## Doing the same by hand

Everything the app does is a plain write to sysfs. Battery names vary; `ls
/sys/class/power_supply` lists yours.

```sh
cat /sys/class/power_supply/BAT0/charge_control_end_threshold
echo 80 | sudo tee /sys/class/power_supply/BAT0/charge_control_end_threshold
echo 75 | sudo tee /sys/class/power_supply/BAT0/charge_control_start_threshold
cat /sys/class/power_supply/BAT0/charge_behaviour          # [active] value in brackets
echo inhibit-charge | sudo tee /sys/class/power_supply/BAT0/charge_behaviour
```

## Layout

| Path | Purpose |
|---|---|
| `src/chargecontrol/sysfs.py` | Read batteries, thresholds, behaviour and health (no privileges) |
| `src/chargecontrol/helper.py` | Root helper: JSON lines on stdin/stdout, validates every write, writes the boot unit. Stdlib only, run with `python3 -I` |
| `src/chargecontrol/privileged.py` | Starts the helper via `pkexec` and talks to it |
| `src/chargecontrol/limits.py` | Presets, readable labels, status sentence, health rows |
| `src/chargecontrol/override.py` | Remembers the limits that **Full charge until reboot** lifted |
| `src/chargecontrol/conflicts.py` | Finds other software that sets thresholds |
| `src/chargecontrol/service.py` | GUI-independent operations |
| `src/chargecontrol/gui.py` | GTK 4 interface |
| `bin/charge-control` | Launcher |
| `data/` | Desktop entry template and icon |
| `Makefile` | install / uninstall / test / lint |

The helper only accepts battery names of letters, digits and `_.:-` whose `type` is
`Battery`, writes only `charge_control_start_threshold`, `charge_control_end_threshold` and
`charge_behaviour` (regular files, not symlinks), checks thresholds are whole numbers with
start below stop, and only accepts a behaviour the driver lists.

## Development

The only dev dependencies are pytest and ruff (`[dependency-groups] dev` in
`pyproject.toml`). Activate any Python environment that has them, then:

```sh
make test        # pytest
make test-all    # also the GUI tests, with the system Python (see below)
make lint        # ruff check + format check
```

Or use a specific interpreter without activating anything: `make test PYTHON=/path/to/python`.

For example, with a venv that can see the system's GTK bindings:

```sh
/usr/bin/python3 -m venv --system-site-packages .venv   # Debian/Ubuntu: needs python3-venv
. .venv/bin/activate
pip install pytest ruff                                  # or, with pip 25.1+: pip install --group dev
```

The GUI tests need the system's PyGObject/GTK 4. In an environment whose Python can't import
them, `make test` skips the GUI tests. `make test-all` runs them with the system Python,
borrowing pytest from your environment. This works only if both Python versions are the same.

All tests use fake `/sys/class/power_supply` and `/etc` trees in a temp directory and a fake
`systemctl`. None of them touch the real system or need root.

CI runs lint and all tests, including the GUI tests on a virtual display, on every push
([.github/workflows/ci.yml](.github/workflows/ci.yml)). Changes per version are listed in
[CHANGELOG.md](CHANGELOG.md), and the version lives in `pyproject.toml`.

To release: set the version in `pyproject.toml`, move the changelog entries from
*Unreleased* into a new version section with the date, update the links at the bottom of
the changelog, commit, then tag and push:

```sh
git tag -a v0.2.0 -m "Charge Control 0.2.0"
git push origin main v0.2.0
```

The release workflow ([.github/workflows/release.yml](.github/workflows/release.yml)) checks
that the tag matches `pyproject.toml` and runs lint and all tests. Then it creates the GitHub
release, with that version's changelog section as the release notes.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE).
