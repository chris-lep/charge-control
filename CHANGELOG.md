# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.1] - 2026-12-27

### Fixed

- Taking out a battery with saved limits no longer blocks saving or removing the limits of
  another one. The limits of the missing battery stay saved.
- **Restore limits** works on drivers that don't accept a start threshold of 0, such as Dell's.
- Limits are written in an order that also suits drivers with a minimum distance between start
  and stop. If the driver changes a value, the app says so, and if it rejects one, the old
  limits are put back.
- Typed limits can be applied without pressing Enter first, and the regular refresh no longer
  resets them while typing.
- **Restore limits** is still available after a reboot if the limit is still lifted. Before,
  the previous limits were lost when **Keep after reboot** was off.
- The boot unit goes on after a failed write, so a missing battery no longer keeps the others
  from being limited. It still fails visibly if a stop threshold isn't in force. A unit written
  by 0.1.0 is updated the next time you change the limits or switch **Keep after reboot** off
  and on.
- If the root helper stops, the app becomes read-only and shows **Unlock** again.
- The app no longer stops refreshing when the driver adds thresholds while it is open.
- The app opens on systems whose battery name contains `-`, `.` or `:`.
- "No battery found" is shown at startup instead of an empty window.
- **Full charge until reboot** shows an error if the current limits can't be remembered.
- An error while starting or stopping the root helper no longer leaves the app waiting.

## [0.1.0] - 2026-12-10

### Added

- GTK 4 app that lists the system batteries in `/sys/class/power_supply` (not those of mice,
  keyboards or headsets).
- Charge limits: start and stop thresholds (stop only, for drivers without a start
  threshold), with presets *Maximum lifespan*, *Balanced* and *Full capacity*. Thresholds are
  written in an order the drivers accept.
- **Keep after reboot**: one generated systemd unit that restores the limits at boot and
  resets the charging behaviour to *Normal*.
- **Full charge until reboot**, with **Restore limits**; the previous limits survive closing
  the app.
- Charging behaviour (`charge_behaviour`) with readable names and a note for the non-default
  modes.
- Battery health: capacity compared with design, charge cycles, chemistry.
- Warnings when TLP, UPower's charge limit or a boot script, udev rule or tmpfiles.d entry
  also sets thresholds.
- Asks for the password once (polkit) and keeps a small validating root helper for the
  session; opens read-only if cancelled, with **Unlock** to retry.
- `make install` / `make uninstall`: per-user launcher, menu entry and icon.

[Unreleased]: https://github.com/chris-lep/charge-control/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/chris-lep/charge-control/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/chris-lep/charge-control/releases/tag/v0.1.0
