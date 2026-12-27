# Changelog

All notable changes to Roborock Coupler are documented here.

## [1.1.3] - Unreleased

### Added

### Changed

### Fixed

### Removed

## [1.1.2] - 2026-12-27

### Fixed

- Set `SYSTEM.ARCHITECTURE=false` so LoxBerry installs the plugin without a hardware restriction. The previous `all` value was interpreted as a literal architecture and rejected hosts such as `aarch64` and `x86_64`. Thanks to [@fdaller](https://github.com/fdaller) for reporting [#1](https://github.com/jovd83/LoxBerry-Plugin-roborock-coupler/issues/1) and [@stefan01220](https://github.com/stefan01220) for confirming the fix with the LoxBerry installer in demo mode.
- Updated the README version badge and installation filename to match the release.

### Added

- CI validation requiring the unrestricted architecture setting to prevent this installation regression.

## 1.1.1 - 2026-06-03

### Fixed

- **`postinstall.sh` / `preinstall.sh`**: Read the actual installed plugin folder from positional argument `$3` and `LBHOMEDIR` from `$5` (both provided by LoxBerry's installer) instead of hardcoding `PLUGIN="roborock-coupler"`. When LoxBerry detects a name conflict it appends an MD5 suffix (e.g. `_e6a`) to the folder and plugin name; the hardcoded path caused the venv to be created under the wrong directory, leaving the auth helper unable to import the `roborock` module and `Send Code` silently failing.
- **`daemon/daemon`**: Derives the installed plugin folder from `$(basename "$0")` at runtime (`PLUGIN_FOLDER`) while keeping the canonical Python script name (`PLUGINNAME=roborock-coupler`) separate. Previously, when the daemon file was installed as `roborock-coupler_e6a` it looked for `roborock-coupler_e6a.py` (which does not exist) and exited immediately.
- **`index.cgi` — daemon restart**: Daemon hook path is now derived from `$lbpbindir` (the LoxBerry-provided plugin directory variable) instead of being hardcoded as `/opt/loxberry/system/daemons/plugins/roborock-coupler`. The restart no longer silently fails when the plugin is installed under a suffixed folder name.
- **`index.cgi` — auth action form save**: "Send Code", "Verify Code", and "Refresh Devices" submissions now only persist the `roborock_email` and `roborock_region` fields, not the full settings form. Previously, clicking any of these buttons from a page rendered with stale or default values would overwrite `enabled`, `command_mode`, devices, and MQTT settings, delete the stored auth token when the email field was empty, and cause all subsequent auth helper calls to fail with "Roborock login is not verified".

## 1.1.0 - 2026-05-30

### Fixed

- Commands now dispatch immediately without triggering a full Roborock API poll first. `find_device` previously called `poll()` before every command, adding up to 15 seconds of blocking API latency per command. It now matches the device directly from the already-connected device list.
- Plugin configuration (`cfg["devices"]`) is refreshed from the runtime device list on each poll cycle. Previously, devices discovered after the daemon started were not recognised by the command router until the daemon restarted.
- Perl configuration file write is now atomic (write to a `.tmp` file, then rename). Previously a power loss or crash mid-write could corrupt `user.json`, destroying Roborock auth tokens and the MQTT password.
- `object_to_dict` reflection failures are now logged at DEBUG level instead of being silently discarded, making incomplete device snapshots diagnosable.

### Changed

- `daemon/daemon` is now the single authoritative daemon control script. `postinstall.sh` no longer contains a duplicate heredoc; LoxBerry's plugin installer copies `daemon/daemon` to the daemon hook location, then `postinstall.sh` sets permissions.
- Added `classify_error` calibration comment noting python-roborock 5.x as the reference version for the substring-matching patterns.

### Added

- `.github/workflows/validate.yml` CI workflow that validates `plugin.cfg` required fields, `release.cfg` HTTPS URL format, version consistency across `plugin.cfg` / `roborock-coupler.py` / `index.cgi` / `release.cfg`, and presence of all required plugin files.

## 1.0.1 - 2026-05-29

### Fixed

- MQTT commands (start, pause, stop, dock, locate, fan_power, room/zone clean, mop mode) reaching the robot. The command sender tried method names that do not exist on python-roborock's `CommandTrait` (which exposes only `send`), so every command fell through to a generic "not supported" error while the real exception was hidden at debug level. Commands now call the canonical `device.v1_properties.command.send(method, params)` entry point directly, and any underlying Roborock error propagates to the command result and log instead of being masked.

## 1.0.0 - 2026-05-27

### Added

- Roborock email-code login flow with stored session data instead of password login.
- Automatic device discovery after successful Roborock verification.
- Vacuum fleet table for enabling devices, choosing MQTT topic ids, naming devices, and assigning groups.
- Send-code confirmation pop-up and improved verification-code placement on the plugin page.
- Pinned plugin-local Python dependency set in `bin/requirements-roborock.txt`.
- CSRF token protection for state-changing plugin page actions.
- MQTT command payload size limits, queue bounds, and payload shape validation.

### Changed

- Reworked Roborock connection handling to keep a persistent async runtime and reduce repeated login attempts.
- Replaced demo/manual device textbox with discovered-device configuration rows.
- Preserved user settings and Roborock session data under `/opt/loxberry/data/system/roborock-coupler/user.json`.
- Moved upgrade backup data from predictable `/tmp` paths into the plugin-owned persistent data area.
- Recreated old plugin virtual environments without access to system site packages.
- Updated documentation for installation, login, configuration, MQTT usage, commands, logs, troubleshooting, and security notes.

### Fixed

- Fixed template parameter handling for pending Roborock auth timestamps.
- Fixed stale demo topics being cleared after successful live publishing.
- Fixed daemon restart and dependency-install behavior across Docker/LoxBerry installs.
- Fixed command handling so unsupported or malformed MQTT payloads are rejected before reaching the Roborock library.
