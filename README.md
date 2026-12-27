# Roborock Coupler

A LoxBerry 3.x plugin that connects one or more Roborock vacuum cleaners to a
Loxone Miniserver through the LoxBerry MQTT broker and MQTT Gateway.

![LoxBerry](https://img.shields.io/badge/LoxBerry-3.0%2B-green)
![License](https://img.shields.io/badge/license-Apache--2.0-blue)
![Version](https://img.shields.io/badge/version-1.1.2-orange)

See [CHANGELOG.md](CHANGELOG.md) for release history.

## What It Does

- Logs in to a Roborock account with an email verification code.
- Discovers Roborock vacuums from that account.
- Publishes vacuum state to retained MQTT topics.
- Lets you enable or disable discovered vacuums, choose stable MQTT topic ids, give them display names, and assign groups.
- Publishes fleet health topics such as `_status`, `_device_count`, `_active_count`, `_any_error`, and `_all_docked`.
- Accepts optional MQTT command topics for safe commands such as start, pause, dock, locate, and fan mode.
- Includes demo mode for installation checks without Roborock credentials.

The default integration mode is **Standalone Roborock API**. LoxBerry talks to
Roborock directly; Home Assistant is not required.

## Requirements

- LoxBerry 3.0 or newer.
- LoxBerry MQTT broker and MQTT Gateway.
- Internet access during plugin installation, so `python-roborock` can be installed into the plugin-local Python environment.
- A Roborock account that can see the vacuums in the Roborock app.

The plugin uses the reverse-engineered `python-roborock` library. Some values
and commands are model-dependent.

## Install

1. Download `roborock-coupler-1.1.2.zip` from the [latest GitHub Release](https://github.com/jovd83/LoxBerry-Plugin-roborock-coupler/releases/latest).
2. Open the LoxBerry web UI.
3. Go to **Plugin Management -> Plugin Install**.
4. Upload the ZIP file.
5. Wait until the installer has finished.
6. Open **Plugins -> Roborock Coupler**.

Once installed, the plugin page shows the daemon status and the **Roborock
account** section:

![Plugin page with daemon status and Roborock account section](screenshots/01-plugin-account.png)

During installation, LoxBerry installs the Debian packages listed in `dpkg/apt`:

```text
ca-certificates
python3-pip
python3-venv
```

The plugin then creates a Python virtual environment here:

```text
/opt/loxberry/data/plugins/roborock-coupler/venv
```

and installs the pinned dependency set from `bin/requirements-roborock.txt`,
including:

```text
python-roborock==5.13.0
```

If `python-roborock` cannot be installed because the LoxBerry host is offline,
demo mode can still run, but live Roborock mode will not work until the
dependency is installed.

## First Login

1. Open **Plugins -> Roborock Coupler**.
2. Check **Enabled**.
3. Leave **Integration mode** on **Standalone Roborock API**.
4. Enter the Roborock account email.
5. Leave **Region** on `auto` unless you know the account needs `US`, `EU`, `RU`, or `CN`.
6. Click **Send code**.
7. Check the email inbox for the Roborock verification code.
8. Enter the code in **Email code**.
9. Click **Verify**.

Enter the verification code, pick a **Region** (leave `auto` unless discovery
fails), and confirm the **Login status** reads `verified`:

![Email-code verification, region selection, and login status](screenshots/02-region-login-commands.png)

After verification, the plugin stores the Roborock session data locally. It does
not store the Roborock account password.

Credentials and settings are saved here:

```text
/opt/loxberry/data/system/roborock-coupler/user.json
```

The file is written with mode `0600`.

## Configure

After login, the plugin discovers the vacuums that are visible to the Roborock
account. They appear in the **Vacuum fleet** table.

### Main Settings

| Setting | What to use |
|---|---|
| Enabled | Turn on daemon and MQTT publishing |
| Demo mode | Only for testing without Roborock login; disable for real data |
| Integration mode | Use `Standalone Roborock API` for normal operation |
| Region | Keep `auto` unless login/discovery fails because of region |
| Commands | `Monitor only`, `Safe commands`, or `Full commands` |
| Poll interval | How often to publish values, default `30` seconds |
| Timeout | API/device timeout, default `15` seconds |

### MQTT Settings

| Setting | What to use |
|---|---|
| Use the built-in LoxBerry MQTT broker | Recommended |
| Broker host / port / username / password | Only needed when not using the built-in broker |
| Topic prefix | MQTT root topic, default `roborock-coupler` |
| Auto-register topic prefix | Recommended; writes the MQTT Gateway subscription automatically |

The plugin writes:

```text
/opt/loxberry/config/plugins/roborock-coupler/mqtt_subscriptions.cfg
```

with:

```text
roborock-coupler/#
```

### Vacuum Fleet Table

| Column | Meaning |
|---|---|
| Use | Publish this vacuum to MQTT when checked |
| Discovered device | Roborock-discovered device identity |
| Topic id | Stable MQTT device id, for example `vacuum_1`, `upstairs`, or `kitchen` |
| Name | Display name published to `<prefix>/<device>/name` |
| Group | Group label published to `<prefix>/<device>/group` |

Recommended topic id rules:

- Use lowercase letters, numbers, `_`, `.`, or `-`.
- Do not change topic ids after you have mapped them in Loxone unless you also update the Loxone Virtual Inputs.
- Use names such as `upstairs`, `downstairs`, `kitchen`, or `hallway` if those are more meaningful than `vacuum_1`.

The MQTT broker settings, topic prefix, and the discovered **Vacuum fleet**
mapping table look like this:

![MQTT broker settings and the vacuum fleet mapping table](screenshots/03-mqtt-broker-fleet.png)

After changing settings, click **Save and restart daemon**.

## Use Once It Works

A healthy setup looks like this on the plugin page:

- **Daemon:** running
- **Last daemon status:** `online`
- **Login status:** verified
- **Vacuum fleet:** at least one discovered device checked

Open the LoxBerry MQTT Gateway incoming overview and look for topics under:

```text
roborock-coupler/#
```

Then create Loxone Virtual Inputs from the topics you need. See
[docs/LOXONE_CONFIG.md](docs/LOXONE_CONFIG.md) for a topic-to-Loxone setup
guide.

## MQTT Topics

The published `roborock-coupler/*` topics appear as HTTP Virtual Inputs in the
LoxBerry MQTT Gateway, ready to map into Loxone:

![Published roborock-coupler topics in the LoxBerry MQTT Gateway](screenshots/04-mqtt-gateway-topics.png)

Plugin health:

```text
roborock-coupler/_status
roborock-coupler/_device_count
roborock-coupler/_last_poll_epoch
roborock-coupler/_active_count
roborock-coupler/_any_error
roborock-coupler/_all_docked
roborock-coupler/_last_error
```

Per vacuum:

```text
roborock-coupler/<device>/name
roborock-coupler/<device>/group
roborock-coupler/<device>/state
roborock-coupler/<device>/battery
roborock-coupler/<device>/error_code
roborock-coupler/<device>/error_text
roborock-coupler/<device>/dock_status
roborock-coupler/<device>/fan_power
roborock-coupler/<device>/water_box_mode
roborock-coupler/<device>/clean_area_m2
roborock-coupler/<device>/clean_time_min
roborock-coupler/<device>/main_brush_left_h
roborock-coupler/<device>/side_brush_left_h
roborock-coupler/<device>/filter_left_h
roborock-coupler/<device>/sensor_dirty_left_h
roborock-coupler/<device>/last_update_epoch
roborock-coupler/<device>/api_latency_ms
```

Command results:

```text
roborock-coupler/<device>/command_result
roborock-coupler/_fleet/command_result
```

State topics are retained so Loxone receives values immediately after restart.
The daemon keeps a retained-topic ledger and clears topics for removed device
ids after a successful publish cycle.

## Commands

Commands are controlled by the **Commands** setting.

### Monitor Only

No commands are accepted. Use this if Loxone should only display vacuum state.

### Safe Commands

Safe command topics:

```text
roborock-coupler/<device>/set/start
roborock-coupler/<device>/set/pause
roborock-coupler/<device>/set/stop
roborock-coupler/<device>/set/dock
roborock-coupler/<device>/set/locate
roborock-coupler/<device>/set/fan_power
```

Typical payloads:

```text
1
true
on
```

For `fan_power`, use a short mode name or numeric value supported by your vacuum
model. Oversized or nested command payloads are rejected before they are sent to
the Roborock library.

### Full Commands

Full mode additionally enables advanced commands such as room, zone, mop mode,
and fleet plan commands where supported. Use this only after basic status and
safe commands work.

Fleet command topics:

```text
roborock-coupler/_fleet/set/pause_all
roborock-coupler/_fleet/set/dock_all
roborock-coupler/_fleet/set/run_plan
```

## Logs

Useful files:

```bash
cat /opt/loxberry/log/plugins/roborock-coupler/roborock-coupler.log
cat /opt/loxberry/log/plugins/roborock-coupler/daemon-stderr.log
cat /opt/loxberry/log/plugins/roborock-coupler/postinstall.log
cat /opt/loxberry/log/system/plugininstall/roborock-coupler.log
```

Status file:

```bash
cat /opt/loxberry/data/plugins/roborock-coupler/status.json
```

Retained-topic ledger:

```bash
cat /opt/loxberry/data/plugins/roborock-coupler/retained_topics.json
```

## FAQ

### Which Roborock account should I use?

You can use the same account you use in the Roborock app. A dedicated automation
account is often cleaner: create a second Roborock account and share the vacuum
from your main account to that account in the Roborock app.

| Account choice | Pros | Cons |
|---|---|---|
| Main Roborock account | Usually sees every device and owner-only feature | Stores your main account session on LoxBerry |
| Dedicated shared account | Easier to revoke and separate from personal app login | Shared accounts can have fewer permissions |

### How long does the login stay valid?

The plugin does not set a fixed expiry. It keeps using the stored Roborock
session until Roborock rejects it. You may need to verify again if the password
changes, the session is revoked, the account region changes, or Roborock expires
the session server-side.

### I clicked Send code but no email arrives.

Check the Roborock app first with the same account. Accept any pending user
agreement and confirm the account can see the devices. Then retry with region
`auto`. If it still fails, try the explicit region used by the account. Avoid
clicking repeatedly; Roborock may rate-limit verification requests.

### Why do I see `Roborock login backoff active`?

The plugin backs off after failed login attempts to avoid hammering Roborock and
making rate limiting worse. Wait for the retry window, or disable the plugin
temporarily while you fix the account, code, or region.

### Why are some values numeric?

Roborock models and firmware expose different codes for state, fan power, water
mode, and dock status. The plugin publishes what the library returns. Some
models provide human-readable labels; others provide numeric codes.

### Can I rename devices later?

Yes. Change the **Name** field freely. Be more careful with **Topic id**: changing
it changes the MQTT path and requires updating Loxone Virtual Inputs that point
to the old topic.

### Can I use Home Assistant instead?

The normal mode is standalone. Use **Home Assistant assisted** only if Home
Assistant already owns your Roborock integration and you want LoxBerry to mirror
Home Assistant instead of logging into Roborock directly. That mode is intended
for custom setups and is not the default path.

### Does the plugin store my Roborock password?

No. Password login is not used by the current flow. The plugin stores the
verified Roborock session data returned after email-code verification.

### Where are settings stored?

User settings are stored here:

```text
/opt/loxberry/data/system/roborock-coupler/user.json
```

The shipped defaults are stored here:

```text
/opt/loxberry/config/plugins/roborock-coupler/default.json
```

### Why does the installer show an HTMLAUTH permission warning?

Some LoxBerry container installs print a warning while setting permissions on
HTMLAUTH files. The plugin post-install and validation steps set the CGI file
executable. If the plugin page opens normally, the warning is harmless.

## Troubleshooting

| Problem | Meaning | Action |
|---|---|---|
| Plugin page shows a LoxBerry error page | CGI or template problem | Check `/opt/loxberry/log/system/lighttpd/error.log` and confirm `index.cgi` is executable |
| Daemon is stopped | Plugin disabled, config incomplete, or dependency missing | Enable the plugin, verify login, and check `roborock-coupler.log` |
| `_status` is `not_configured` | Missing verified login or demo mode off | Send and verify an email code |
| `_status` is `auth_needs_verification` | Roborock requires a fresh email-code login | Send and verify a new code |
| `_status` is `auth_rate_limited` | Roborock rejected repeated requests | Stop retrying and wait before requesting another code |
| No MQTT topics | Daemon not publishing or Gateway not subscribed | Check daemon status, MQTT settings, and `mqtt_subscriptions.cfg` |
| Commands rejected | Command mode or model capability rejected the command | Switch from monitor-only to safe/full and verify model support |
| Loxone does not receive values | Virtual Input names do not match MQTT Gateway names | Copy exact topic names from MQTT Gateway into Loxone Config |

## Security Notes

- Do not commit real Roborock session data.
- Logs redact obvious email, password, token, and secret fields.
- The plugin page uses a form token for state-changing actions.
- Command topics are disabled in monitor-only mode.
- Command payloads are size-limited and shape-validated.
- Full room/zone/fleet commands should only be enabled when you really want Loxone to control cleaning behavior.

## License

Apache License 2.0. See [LICENSE](LICENSE).
