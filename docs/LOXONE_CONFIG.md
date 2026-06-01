# Loxone Config Setup for Roborock Coupler

This guide connects Roborock Coupler to a Loxone Miniserver through the LoxBerry MQTT Gateway.

## MQTT Gateway Setup

1. Install the plugin ZIP in LoxBerry.
2. Open `Plugins -> Roborock Coupler`.
3. For first verification, enable `Enabled` and `Demo mode`, then save.
4. Confirm the daemon shows `running`.
5. To use live Roborock data, enter the Roborock email and region, click `Send code`, enter the email code, and click `Verify`.
6. Select the discovered vacuums in the fleet table, adjust topic ids, names, and groups if needed, then save.
7. Disable `Demo mode`, save, and confirm the daemon shows `running`.
8. Open the LoxBerry MQTT Gateway incoming overview.
9. Confirm topics under `roborock-coupler/#` appear.
10. Convert the topics you need to Miniserver Virtual Inputs.

The plugin writes:

```text
/opt/loxberry/config/plugins/roborock-coupler/mqtt_subscriptions.cfg
```

with:

```text
roborock-coupler/#
```

The built-in LoxBerry MQTT Gateway should pick this up automatically.

## Suggested Virtual Inputs

Plugin health:

| MQTT topic | Suggested Virtual Input name |
|---|---|
| `roborock-coupler/_status` | `roborock-coupler/_status` |
| `roborock-coupler/_device_count` | `roborock-coupler/_device_count` |
| `roborock-coupler/_last_poll_epoch` | `roborock-coupler/_last_poll_epoch` |
| `roborock-coupler/_active_count` | `roborock-coupler/_active_count` |
| `roborock-coupler/_any_error` | `roborock-coupler/_any_error` |
| `roborock-coupler/_all_docked` | `roborock-coupler/_all_docked` |
| `roborock-coupler/_last_error` | `roborock-coupler/_last_error` |

Per vacuum:

| MQTT topic | Suggested Virtual Input name |
|---|---|
| `roborock-coupler/main/state` | `roborock-coupler/main/state` |
| `roborock-coupler/main/name` | `roborock-coupler/main/name` |
| `roborock-coupler/main/group` | `roborock-coupler/main/group` |
| `roborock-coupler/main/battery` | `roborock-coupler/main/battery` |
| `roborock-coupler/main/error_code` | `roborock-coupler/main/error_code` |
| `roborock-coupler/main/error_text` | `roborock-coupler/main/error_text` |
| `roborock-coupler/main/dock_status` | `roborock-coupler/main/dock_status` |
| `roborock-coupler/main/fan_power` | `roborock-coupler/main/fan_power` |
| `roborock-coupler/main/water_box_mode` | `roborock-coupler/main/water_box_mode` |
| `roborock-coupler/main/clean_area_m2` | `roborock-coupler/main/clean_area_m2` |
| `roborock-coupler/main/clean_time_min` | `roborock-coupler/main/clean_time_min` |
| `roborock-coupler/main/last_update_epoch` | `roborock-coupler/main/last_update_epoch` |
| `roborock-coupler/main/api_latency_ms` | `roborock-coupler/main/api_latency_ms` |

For additional vacuums, replace `main` with the topic id configured on the plugin page.

## Optional Commands

Use MQTT Virtual Outputs or another MQTT publisher to send commands.

Safe commands:

| MQTT topic | Payload |
|---|---|
| `roborock-coupler/main/set/start` | `1` |
| `roborock-coupler/main/set/pause` | `1` |
| `roborock-coupler/main/set/stop` | `1` |
| `roborock-coupler/main/set/dock` | `1` |
| `roborock-coupler/main/set/locate` | `1` |
| `roborock-coupler/main/set/fan_power` | mode or JSON payload |

Fleet commands:

| MQTT topic | Payload |
|---|---|
| `roborock-coupler/_fleet/set/pause_all` | `1` |
| `roborock-coupler/_fleet/set/dock_all` | `1` |
| `roborock-coupler/_fleet/set/run_plan` | configured plan id |

The daemon publishes command results to:

```text
roborock-coupler/main/command_result
roborock-coupler/_fleet/command_result
```

## Verification

- MQTT Gateway shows current values for `roborock-coupler/#`.
- Loxone Config Virtual Input names match the MQTT Gateway mapping exactly.
- Plugin logs show successful polling.
- No credentials appear in logs.
- Device topic timestamps such as `roborock-coupler/<device>/last_update_epoch` are fresh.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Topic visible in MQTT but not in Loxone | Virtual Input name mismatch | Copy the exact name from MQTT Gateway |
| No MQTT topics | Daemon stopped or MQTT connection failed | Check plugin page and logs |
| Old device id still appears | Retained MQTT value from an earlier plugin configuration | Restart the upgraded daemon and wait for one successful publish cycle; stale retained topics are cleared automatically |
| `_status` is `not_configured` | Missing verified Roborock login and demo mode off | Send and verify a Roborock email code or enable demo mode |
| `_status` is `auth_needs_verification` | Roborock requires email-code login | Send and verify a Roborock email code on the plugin page |
| `_status` is `auth_rate_limited` | Roborock rejected repeated login attempts | Stop the daemon or disable the plugin and wait before retrying |
| Commands rejected | Command mode too restrictive | Switch from monitor-only to safe or full |
