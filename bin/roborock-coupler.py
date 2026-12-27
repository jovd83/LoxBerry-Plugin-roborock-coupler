#!/usr/bin/env python3
"""Roborock Coupler daemon for LoxBerry.

Publishes Roborock vacuum state to MQTT and accepts optional MQTT command
topics. The daemon is intentionally tolerant: missing Roborock credentials or
missing optional python-roborock support produce a clean log message instead of
a boot-time crash loop.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import logging
import os
import queue
import re
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

try:
    import paho.mqtt.client as mqtt
except Exception as exc:  # pragma: no cover - exercised on under-provisioned hosts
    mqtt = None  # type: ignore[assignment]
    PAHO_IMPORT_ERROR = exc
else:
    PAHO_IMPORT_ERROR = None


PLUGIN_NAME = "roborock-coupler"
VERSION = "1.1.2"
TOPIC_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_.-]+")
STOP_EVENT = threading.Event()
MAX_COMMAND_QUEUE_SIZE = 100
MAX_COMMAND_PAYLOAD_BYTES = 1024
COMMAND_QUEUE: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=MAX_COMMAND_QUEUE_SIZE)
LEGACY_DEMO_DEVICE_IDS = {"main", "alpha", "nono"}
ROBOROCK_REGION_BASE_URLS = {
    "US": "https://usiot.roborock.com",
    "EU": "https://euiot.roborock.com",
    "RU": "https://ruiot.roborock.com",
    "CN": "https://cniot.roborock.com",
}

SCRIPT_PATH = Path(__file__).resolve() if "__file__" in globals() else Path(".")
BASE_DIR = SCRIPT_PATH.parents[1] if "__file__" in globals() else Path(".")


def installed_lbhomedir(script_path: Path) -> Path | None:
    try:
        if (
            script_path.parent.name == PLUGIN_NAME
            and script_path.parent.parent.name == "plugins"
            and script_path.parent.parent.parent.name == "bin"
        ):
            return script_path.parent.parent.parent.parent
    except IndexError:
        return None
    return None


INSTALLED_LBHOMEDIR = installed_lbhomedir(SCRIPT_PATH)
LBHOMEDIR = Path(os.environ.get("LBHOMEDIR") or INSTALLED_LBHOMEDIR or "/opt/loxberry")
CONFIG_DIR = Path(
    os.environ.get("LBPCONFIGDIR")
    or (str(INSTALLED_LBHOMEDIR / "config" / "plugins" / PLUGIN_NAME) if INSTALLED_LBHOMEDIR else str(BASE_DIR / "config"))
)
DATA_DIR = Path(
    os.environ.get("LBPDATADIR")
    or (str(INSTALLED_LBHOMEDIR / "data" / "plugins" / PLUGIN_NAME) if INSTALLED_LBHOMEDIR else str(BASE_DIR / "data"))
)
LOG_DIR = Path(
    os.environ.get("LBPLOGDIR")
    or (str(INSTALLED_LBHOMEDIR / "log" / "plugins" / PLUGIN_NAME) if INSTALLED_LBHOMEDIR else str(BASE_DIR / "logs"))
)
USER_CONFIG_FILE = (
    LBHOMEDIR / "data" / "system" / PLUGIN_NAME / "user.json"
    if os.environ.get("LBHOMEDIR") or INSTALLED_LBHOMEDIR
    else CONFIG_DIR / "user.json"
)
STATUS_FILE = DATA_DIR / "status.json"
RETAINED_TOPICS_FILE = DATA_DIR / "retained_topics.json"

SAFE_COMMANDS = {"start", "pause", "stop", "dock", "locate", "fan_power"}
FULL_COMMANDS = SAFE_COMMANDS | {"room_clean", "zone_clean", "mop_mode"}
COMMAND_NAME_MAP = {
    "start": "app_start",
    "pause": "app_pause",
    "stop": "app_stop",
    "dock": "app_charge",
    "locate": "find_me",
    "fan_power": "set_custom_mode",
    "room_clean": "app_segment_clean",
    "zone_clean": "app_zoned_clean",
    "mop_mode": "set_water_box_custom_mode",
}
DEVICE_DATAPOINTS = (
    "name",
    "group",
    "state",
    "battery",
    "error_code",
    "error_text",
    "dock_status",
    "fan_power",
    "water_box_mode",
    "clean_area_m2",
    "clean_time_min",
    "main_brush_left_h",
    "side_brush_left_h",
    "filter_left_h",
    "sensor_dirty_left_h",
    "last_update_epoch",
    "api_latency_ms",
)


def handle_signal(signum: int, _frame: Any) -> None:
    logging.getLogger(PLUGIN_NAME).info("Received signal %s, shutting down", signum)
    STOP_EVENT.set()


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def setup_logging(debug: bool = False) -> logging.Logger:
    ensure_dirs()
    logger = logging.getLogger(PLUGIN_NAME)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    logfile = LOG_DIR / f"{PLUGIN_NAME}.log"
    file_handler = logging.FileHandler(logfile, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)
    return logger


def redact(value: Any) -> str:
    text = str(value)
    text = re.sub(r"(?i)(password|token|secret|hash)=([^&\s]+)", r"\1=<redacted>", text)
    text = re.sub(r"(?i)(email|mail)=([^&\s]+)", r"\1=<redacted>", text)
    text = re.sub(r"(?i)([A-Z0-9._%+\-]{2})[A-Z0-9._%+\-]*@([A-Z0-9.\-]+\.[A-Z]{2,})", r"\1***@\2", text)
    return text


def write_status(status: str, message: str = "", device_count: int = 0) -> None:
    ensure_dirs()
    body = {
        "status": status,
        "message": redact(message),
        "device_count": device_count,
        "updated_at": int(time.time()),
    }
    try:
        STATUS_FILE.write_text(json.dumps(body, indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def read_retained_topics() -> set[str]:
    try:
        raw = json.loads(RETAINED_TOPICS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    if not isinstance(raw, list):
        return set()
    return {str(item) for item in raw if isinstance(item, str) and item.strip()}


def write_retained_topics(topics: set[str]) -> None:
    ensure_dirs()
    try:
        RETAINED_TOPICS_FILE.write_text(
            json.dumps(sorted(topics), indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def classify_error(exc: Exception) -> str:
    # Calibrated against python-roborock 5.x error messages.
    # Verify these substring patterns when upgrading python-roborock past 5.x.
    text = str(exc).lower()
    if "backoff" in text:
        return "auth_backoff"
    if "two step" in text or "2031" in text or "verification" in text:
        return "auth_needs_verification"
    if "maximum requests" in text or "rate" in text or "too many" in text:
        return "auth_rate_limited"
    if "credential" in text or "password" in text or "unauthorized" in text or "login" in text:
        return "auth_error"
    if "python-roborock" in text:
        return "dependency_error"
    return "error"


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def strip_credentials(cfg: dict[str, Any]) -> None:
    roborock = cfg.setdefault("roborock", {})
    if isinstance(roborock, dict):
        for key in ("email", "password", "region"):
            roborock[key] = str(roborock.get(key, "")).strip()
    mqtt_cfg = cfg.setdefault("mqtt", {})
    if isinstance(mqtt_cfg, dict):
        for key in ("host", "username", "password", "topic_prefix"):
            mqtt_cfg[key] = str(mqtt_cfg.get(key, "")).strip()


def roborock_base_url(region: Any) -> str | None:
    return ROBOROCK_REGION_BASE_URLS.get(str(region or "auto").strip().upper())


def roborock_auth(cfg: dict[str, Any]) -> dict[str, Any]:
    auth = (cfg.get("roborock") or {}).get("auth")
    return auth if isinstance(auth, dict) else {}


def roborock_user_data(cfg: dict[str, Any]) -> dict[str, Any]:
    user_data = roborock_auth(cfg).get("user_data")
    return user_data if isinstance(user_data, dict) and user_data else {}


def has_verified_roborock_login(cfg: dict[str, Any]) -> bool:
    return bool((cfg.get("roborock") or {}).get("email") and roborock_user_data(cfg))


def sanitize_segment(value: Any, fallback: str) -> str:
    cleaned = TOPIC_SEGMENT_RE.sub("_", str(value or "").strip().strip("/"))
    cleaned = cleaned.strip("_").lower()
    return cleaned or fallback


def sanitize_prefix(value: Any) -> str:
    return sanitize_segment(value, PLUGIN_NAME)


def bool_from_config(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"0", "false", "no", "off", ""}:
        return False
    if text in {"1", "true", "yes", "on"}:
        return True
    return bool(value)


def clean_label(value: Any, fallback: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or fallback


def normalize_device_entry(device: Any, index: int = 0) -> dict[str, Any] | None:
    if not isinstance(device, dict):
        return None
    source_id = str(device.get("source_id") or "").strip()
    default_id = sanitize_segment(
        device.get("default_topic_id") or source_id or device.get("id") or device.get("name"),
        f"vacuum_{index + 1}",
    )
    topic_id = sanitize_segment(device.get("id") or default_id, default_id)
    name = clean_label(device.get("name"), topic_id)
    group = clean_label(device.get("group"), "all")
    model = clean_label(device.get("model"), "")
    normalized: dict[str, Any] = {
        "id": topic_id,
        "name": name,
        "group": group,
        "enabled": bool_from_config(device.get("enabled"), True),
        "default_topic_id": default_id,
    }
    if source_id:
        normalized["source_id"] = source_id
    if model:
        normalized["model"] = model
    return normalized


def legacy_demo_device_list(devices: list[dict[str, Any]]) -> bool:
    if not devices:
        return False
    for device in devices:
        if device.get("source_id"):
            return False
        if sanitize_segment(device.get("id"), "") not in LEGACY_DEMO_DEVICE_IDS:
            return False
    return True


def merge_device_config(existing: Any, discovered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    existing_devices = [
        normalized
        for index, device in enumerate(existing or [])
        if (normalized := normalize_device_entry(device, index)) is not None
    ]
    discovered_devices = [
        normalized
        for index, device in enumerate(discovered or [])
        if (normalized := normalize_device_entry(device, index)) is not None
    ]

    if discovered_devices and legacy_demo_device_list(existing_devices):
        existing_devices = []

    by_source = {device.get("source_id"): device for device in existing_devices if device.get("source_id")}
    by_topic = {device.get("default_topic_id") or device.get("id"): device for device in existing_devices}
    by_topic.update({device.get("id"): device for device in existing_devices})

    merged: list[dict[str, Any]] = []
    matched: set[int] = set()
    for discovered_device in discovered_devices:
        prior = None
        source_id = discovered_device.get("source_id")
        if source_id:
            prior = by_source.get(source_id)
        if prior is None:
            prior = by_topic.get(discovered_device.get("default_topic_id")) or by_topic.get(discovered_device.get("id"))
        row = dict(discovered_device)
        row["id"] = sanitize_segment(prior.get("id") if prior else row.get("id"), row.get("default_topic_id") or "device")
        row["name"] = clean_label(prior.get("name") if prior else row.get("name"), row["id"])
        row["group"] = clean_label(prior.get("group") if prior else row.get("group"), "all")
        row["enabled"] = bool_from_config(prior.get("enabled") if prior else row.get("enabled"), True)
        row["discovered"] = True
        merged.append(row)
        if prior is not None:
            matched.add(id(prior))

    if not legacy_demo_device_list(existing_devices):
        for device in existing_devices:
            if id(device) not in matched and not any(
                device.get("source_id") and device.get("source_id") == row.get("source_id") for row in merged
            ):
                merged.append(device)

    if not merged:
        merged.append({"id": "main", "name": "Main vacuum", "group": "all", "enabled": True, "default_topic_id": "main"})
    return merged


def device_identity(device: Any, index: int) -> dict[str, Any]:
    identity = object_to_dict(device)
    for nested_key in ("device_info", "device", "info", "data"):
        nested = identity.get(nested_key)
        if isinstance(nested, dict):
            for key, value in nested.items():
                identity.setdefault(str(key), value)

    source_id = str(
        first_present(
            identity,
            ("duid", "device_id", "deviceId", "id", "serial_number", "serialNumber", "sn", "mac", "name"),
            f"vacuum_{index + 1}",
        )
    ).strip()
    default_topic_id = sanitize_segment(source_id, f"vacuum_{index + 1}")
    name = clean_label(
        first_present(identity, ("name", "nickname", "display_name", "product_name", "model", "device_model"), default_topic_id),
        default_topic_id,
    )
    model = clean_label(first_present(identity, ("model", "product_model", "device_model", "category"), ""), "")
    result: dict[str, Any] = {
        "source_id": source_id,
        "default_topic_id": default_topic_id,
        "id": default_topic_id,
        "name": name,
        "group": "all",
        "enabled": True,
        "discovered": True,
    }
    if model:
        result["model"] = model
    return result


def save_discovered_devices(discovered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    user = load_user_config()
    roborock_user = user.setdefault("roborock", {})
    roborock_user["discovered_devices"] = discovered
    user["devices"] = merge_device_config(user.get("devices") or [], discovered)
    save_user_config(user)
    return user["devices"]


def apply_device_config(cfg: dict[str, Any], snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    devices = [
        normalized
        for index, device in enumerate(cfg.get("devices") or [])
        if (normalized := normalize_device_entry(device, index)) is not None
    ]
    if not devices:
        return snapshots

    by_key: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, snapshot in enumerate(snapshots):
        for key in (
            snapshot.get("_source_id"),
            snapshot.get("_default_topic_id"),
            snapshot.get("id"),
        ):
            if key:
                by_key.setdefault(str(key), (index, snapshot))

    used: set[int] = set()
    mapped: list[dict[str, Any]] = []
    for device in devices:
        if not bool_from_config(device.get("enabled"), True):
            continue
        found: tuple[int, dict[str, Any]] | None = None
        for key in (device.get("source_id"), device.get("default_topic_id"), device.get("id")):
            if key and str(key) in by_key:
                found = by_key[str(key)]
                break
        if found is None or found[0] in used:
            continue
        used.add(found[0])
        snapshot = dict(found[1])
        snapshot["id"] = sanitize_segment(device.get("id"), "device")
        snapshot["name"] = device.get("name") or snapshot["id"]
        snapshot["group"] = device.get("group") or "all"
        mapped.append(snapshot)
    return mapped


def load_config() -> dict[str, Any]:
    defaults = load_json(CONFIG_DIR / "default.json")
    legacy_user = load_json(CONFIG_DIR / "user.json")
    user = deep_merge(legacy_user, load_json(USER_CONFIG_FILE))
    cfg = deep_merge(defaults, user)
    strip_credentials(cfg)

    cfg["enabled"] = bool(cfg.get("enabled", False))
    cfg["demo_mode"] = bool(cfg.get("demo_mode", False))
    cfg["poll_interval_seconds"] = clamp_int(cfg.get("poll_interval_seconds"), 30, 10, 3600)
    cfg["timeout_seconds"] = clamp_int(cfg.get("timeout_seconds"), 15, 5, 120)
    cfg["integration_mode"] = str(cfg.get("integration_mode") or "standalone").strip().lower()
    cfg["command_mode"] = str(cfg.get("command_mode") or "safe").strip().lower()
    if cfg["command_mode"] not in {"monitor-only", "safe", "full"}:
        cfg["command_mode"] = "safe"

    mqtt_cfg = cfg.setdefault("mqtt", {})
    if not isinstance(mqtt_cfg, dict):
        mqtt_cfg = cfg["mqtt"] = {}
    mqtt_cfg["topic_prefix"] = sanitize_prefix(mqtt_cfg.get("topic_prefix") or PLUGIN_NAME)
    mqtt_cfg["port"] = clamp_int(mqtt_cfg.get("port"), 1883, 1, 65535)
    mqtt_cfg["use_loxberry_broker"] = bool(mqtt_cfg.get("use_loxberry_broker", True))
    mqtt_cfg["register_mqtt_subscription"] = bool(mqtt_cfg.get("register_mqtt_subscription", True))

    roborock_cfg = cfg.setdefault("roborock", {})
    if not isinstance(roborock_cfg, dict):
        roborock_cfg = cfg["roborock"] = {}
    discovered = roborock_cfg.get("discovered_devices")
    if not isinstance(discovered, list):
        discovered = []
    devices = cfg.get("devices")
    if not isinstance(devices, list):
        devices = []
    cfg["devices"] = merge_device_config(devices, discovered)
    return cfg


def load_loxberry_mqtt_creds() -> dict[str, Any] | None:
    candidates = [
        Path(os.environ.get("LBSCONFIG", "")) / "general.json" if os.environ.get("LBSCONFIG") else None,
        LBHOMEDIR / "config" / "system" / "general.json",
    ]
    for path in candidates:
        if not path:
            continue
        try:
            with path.open(encoding="utf-8-sig") as handle:
                mqtt_cfg = (json.load(handle).get("Mqtt") or {})
        except (OSError, json.JSONDecodeError):
            continue
        if mqtt_cfg.get("Brokerhost") and mqtt_cfg.get("Brokerport"):
            return {
                "host": str(mqtt_cfg["Brokerhost"]),
                "port": int(mqtt_cfg["Brokerport"]),
                "username": str(mqtt_cfg.get("Brokeruser") or ""),
                "password": str(mqtt_cfg.get("Brokerpass") or ""),
            }
    return None


def register_mqtt_subscription(prefix: str, logger: logging.Logger) -> None:
    target = CONFIG_DIR / "mqtt_subscriptions.cfg"
    body = f"{prefix}/#\n"
    try:
        if target.exists() and target.read_text(encoding="utf-8") == body:
            return
        target.write_text(body, encoding="utf-8")
        logger.info("Registered LoxBerry MQTT Gateway subscription %s/#", prefix)
    except OSError as exc:
        logger.warning("Could not write %s: %s", target, exc)


def mqtt_settings(cfg: dict[str, Any]) -> dict[str, Any]:
    configured = cfg.get("mqtt") or {}
    if configured.get("use_loxberry_broker", True):
        discovered = load_loxberry_mqtt_creds()
        if discovered:
            return discovered
    return {
        "host": configured.get("host") or "localhost",
        "port": int(configured.get("port") or 1883),
        "username": configured.get("username") or "",
        "password": configured.get("password") or "",
    }


def create_mqtt_client(client_id: str, logger: logging.Logger):
    if mqtt is None:
        raise RuntimeError(f"paho-mqtt is unavailable: {PAHO_IMPORT_ERROR}")
    client_kwargs: dict[str, Any] = {"client_id": client_id}
    if hasattr(mqtt, "CallbackAPIVersion"):
        client_kwargs["callback_api_version"] = mqtt.CallbackAPIVersion.VERSION2
    client = mqtt.Client(**client_kwargs)
    client.on_connect = lambda _client, _userdata, *args: logger.info("Connected to MQTT broker: %s", args[0] if args else "ok")
    client.on_disconnect = lambda _client, _userdata, *args: logger.info("Disconnected from MQTT broker: %s", args[0] if args else "ok")
    client.on_message = on_mqtt_message
    return client


def connect_mqtt(client: Any, settings: dict[str, Any], logger: logging.Logger) -> None:
    if settings.get("username"):
        client.username_pw_set(settings.get("username"), settings.get("password") or None)
    logger.info("Connecting to MQTT broker %s:%s", settings["host"], settings["port"])
    client.connect(settings["host"], int(settings["port"]), keepalive=60)
    client.loop_start()


def publish_raw(client: Any, topic: str, value: Any, retain: bool = True) -> str | None:
    if isinstance(value, (dict, list)):
        payload = json.dumps(value, separators=(",", ":"), sort_keys=True)
    elif isinstance(value, bool):
        payload = "1" if value else "0"
    elif value is None:
        payload = ""
    else:
        payload = str(value)
    client.publish(topic, payload, qos=0, retain=retain)
    return topic if retain else None


def publish_value(client: Any, prefix: str, device_id: str, datapoint: str, value: Any, retain: bool = True) -> str | None:
    safe_device = sanitize_segment(device_id, "device")
    safe_datapoint = sanitize_segment(datapoint, "value")
    return publish_raw(client, f"{prefix}/{safe_device}/{safe_datapoint}", value, retain=retain)


def publish_health(client: Any, prefix: str, status: str, devices: list[dict[str, Any]], last_error: str = "") -> set[str]:
    active_count = 0
    any_error = False
    all_docked = bool(devices)
    for item in devices:
        state = str(item.get("state", "")).lower()
        active_count += int(state in {"cleaning", "returning", "washing", "mopping", "spot_cleaning", "room_cleaning", "zone_cleaning"})
        any_error = any_error or bool(item.get("error_code") not in (None, "", 0, "0"))
        all_docked = all_docked and state in {"docked", "charging", "idle"}

    now = int(time.time())
    topics: set[str] = set()
    for topic in (
        publish_raw(client, f"{prefix}/_status", status),
        publish_raw(client, f"{prefix}/_device_count", len(devices)),
        publish_raw(client, f"{prefix}/_last_poll_epoch", now),
        publish_raw(client, f"{prefix}/_active_count", active_count),
        publish_raw(client, f"{prefix}/_any_error", any_error),
        publish_raw(client, f"{prefix}/_all_docked", all_docked),
        publish_raw(client, f"{prefix}/_last_error", redact(last_error)),
    ):
        if topic:
            topics.add(topic)
    return topics


def publish_device_snapshot(client: Any, prefix: str, snapshot: dict[str, Any]) -> set[str]:
    device_id = snapshot.get("id") or "device"
    topics: set[str] = set()
    for datapoint in DEVICE_DATAPOINTS:
        if datapoint in snapshot:
            topic = publish_value(client, prefix, device_id, datapoint, snapshot.get(datapoint))
            if topic:
                topics.add(topic)
    return topics


def retained_topics_for_device(prefix: str, device_id: str) -> set[str]:
    safe_device = sanitize_segment(device_id, "device")
    topics = {f"{prefix}/{safe_device}/{datapoint}" for datapoint in DEVICE_DATAPOINTS}
    topics.add(f"{prefix}/{safe_device}/command_result")
    return topics


def clear_device_retained_topics(client: Any, prefix: str, device_ids: set[str], logger: logging.Logger) -> None:
    topics: set[str] = set()
    for device_id in device_ids:
        topics.update(retained_topics_for_device(prefix, device_id))
    cleared = 0
    for topic in sorted(topics):
        client.publish(topic, b"", qos=0, retain=True)
        cleared += 1
    if cleared:
        logger.info("Cleared %s legacy retained MQTT topic(s)", cleared)


def clear_stale_retained_topics(client: Any, prefix: str, current_topics: set[str], active_device_ids: set[str], logger: logging.Logger) -> None:
    had_topic_ledger = RETAINED_TOPICS_FILE.exists()
    stale_topics = read_retained_topics() - current_topics

    # Versions before 0.1.0 did not keep a retained-topic ledger. Clear the
    # original default device id once a user has configured named vacuums.
    if not had_topic_ledger and "main" not in active_device_ids:
        stale_topics.update(f"{prefix}/main/{datapoint}" for datapoint in DEVICE_DATAPOINTS)
    stale_topics -= current_topics
    cleared = 0
    for topic in sorted(stale_topics):
        client.publish(topic, b"", qos=0, retain=True)
        cleared += 1
    if cleared:
        logger.info("Cleared %s stale retained MQTT topic(s)", cleared)
    write_retained_topics(current_topics)


def on_mqtt_message(_client: Any, _userdata: Any, msg: Any) -> None:
    raw_payload = bytes(msg.payload or b"")
    logger = logging.getLogger(PLUGIN_NAME)
    if len(raw_payload) > MAX_COMMAND_PAYLOAD_BYTES:
        logger.warning("Rejected oversized MQTT command payload on %s", msg.topic)
        return
    payload = raw_payload.decode("utf-8", errors="replace").strip()
    try:
        COMMAND_QUEUE.put_nowait({"topic": msg.topic, "payload": payload, "received_at": int(time.time())})
    except queue.Full:
        logger.warning("Dropped MQTT command on %s because the command queue is full", msg.topic)


def parse_command(prefix: str, message: dict[str, Any]) -> dict[str, Any] | None:
    topic = str(message.get("topic") or "")
    if not topic.startswith(f"{prefix}/"):
        return None
    parts = topic.split("/")
    if len(parts) < 4:
        return None
    if parts[1] == "_fleet" and len(parts) >= 4 and parts[2] == "set":
        return {"fleet": True, "device_id": "_fleet", "command": parts[3], "payload": parse_payload(message.get("payload"))}
    if parts[2] != "set":
        return None
    return {"fleet": False, "device_id": parts[1], "command": parts[3], "payload": parse_payload(message.get("payload"))}


def parse_payload(payload: Any) -> Any:
    text = str(payload or "").strip()
    if text == "":
        return {}
    if text in {"1", "true", "on"}:
        return {"value": True}
    if text in {"0", "false", "off"}:
        return {"value": False}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def payload_size(payload: Any) -> int:
    try:
        return len(json.dumps(payload, separators=(",", ":"), sort_keys=True))
    except (TypeError, ValueError):
        return len(str(payload))


def single_value_payload(payload: Any) -> tuple[bool, Any]:
    if payload in ({}, None):
        return True, None
    if isinstance(payload, dict):
        if set(payload.keys()) == {"value"}:
            return True, payload.get("value")
        return False, None
    if isinstance(payload, (str, int, float, bool)):
        return True, payload
    return False, None


def int_like(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        int(str(value).strip())
    except (TypeError, ValueError):
        return False
    return True


def validate_simple_payload(payload: Any) -> tuple[bool, str]:
    ok, value = single_value_payload(payload)
    if not ok:
        return False, "payload must be empty or a simple on/off value"
    if value is None or isinstance(value, bool):
        return True, "ok"
    if int_like(value) and int(str(value).strip()) in (0, 1):
        return True, "ok"
    if isinstance(value, str) and value.strip().lower() in {"", "0", "1", "true", "false", "on", "off"}:
        return True, "ok"
    return False, "payload must be empty or a simple on/off value"


def validate_mode_payload(payload: Any, command_name: str) -> tuple[bool, str]:
    ok, value = single_value_payload(payload)
    if not ok or value is None:
        return False, f"{command_name} requires a single mode value"
    if int_like(value):
        parsed = int(str(value).strip())
        if 0 <= parsed <= 10000:
            return True, "ok"
        return False, f"{command_name} numeric value is outside the allowed range"
    if isinstance(value, str) and re.match(r"^[A-Za-z0-9_. -]{1,64}$", value.strip()):
        return True, "ok"
    return False, f"{command_name} must be a short mode name or numeric value"


def validate_room_payload(payload: Any) -> tuple[bool, str]:
    segments = payload
    if isinstance(payload, dict):
        if set(payload.keys()) == {"segments"}:
            segments = payload.get("segments")
        elif set(payload.keys()) == {"value"}:
            segments = payload.get("value")
        else:
            return False, "room_clean payload must contain segments"
    if int_like(segments):
        segments = [segments]
    if not isinstance(segments, list) or not 1 <= len(segments) <= 32:
        return False, "room_clean requires 1 to 32 segment ids"
    for segment in segments:
        if not int_like(segment) or not 0 <= int(str(segment).strip()) <= 999999:
            return False, "room_clean segment ids must be numeric"
    return True, "ok"


def validate_zone_payload(payload: Any) -> tuple[bool, str]:
    zones = payload
    if isinstance(payload, dict):
        if set(payload.keys()) == {"zones"}:
            zones = payload.get("zones")
        elif set(payload.keys()) == {"value"}:
            zones = payload.get("value")
        else:
            return False, "zone_clean payload must contain zones"
    if isinstance(zones, list) and len(zones) == 5 and all(int_like(item) for item in zones):
        zones = [zones]
    if not isinstance(zones, list) or not 1 <= len(zones) <= 8:
        return False, "zone_clean requires 1 to 8 zones"
    for zone in zones:
        if not isinstance(zone, list) or len(zone) != 5 or not all(int_like(item) for item in zone):
            return False, "each zone must be [x1, y1, x2, y2, repeats]"
        coords = [int(str(item).strip()) for item in zone]
        if any(coord < 0 or coord > 100000 for coord in coords[:4]) or not 1 <= coords[4] <= 3:
            return False, "zone coordinates or repeat count are outside the allowed range"
    return True, "ok"


def validate_plan_payload(payload: Any) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "run_plan requires a JSON object payload"
    allowed = {"plan", "name"}
    if not set(payload.keys()).issubset(allowed):
        return False, "run_plan accepts only plan/name fields"
    plan_name = str(payload.get("plan") or payload.get("name") or "").strip()
    if not re.match(r"^[A-Za-z0-9_. -]{1,64}$", plan_name):
        return False, "run_plan requires a short plan name"
    return True, "ok"


def validate_command_payload(command: dict[str, Any]) -> tuple[bool, str]:
    name = str(command.get("command") or "")
    payload = command.get("payload")
    if payload_size(payload) > MAX_COMMAND_PAYLOAD_BYTES:
        return False, "payload is too large"
    if command.get("fleet"):
        if name in {"pause_all", "dock_all"}:
            return validate_simple_payload(payload)
        if name == "run_plan":
            return validate_plan_payload(payload)
    if name in {"start", "pause", "stop", "dock", "locate"}:
        return validate_simple_payload(payload)
    if name in {"fan_power", "mop_mode"}:
        return validate_mode_payload(payload, name)
    if name == "room_clean":
        return validate_room_payload(payload)
    if name == "zone_clean":
        return validate_zone_payload(payload)
    return True, "ok"


def command_value(payload: Any) -> Any:
    ok, value = single_value_payload(payload)
    return value if ok else payload


def command_params(name: str, payload: Any) -> Any:
    if name in {"start", "pause", "stop", "dock", "locate"}:
        return None
    if name in {"fan_power", "mop_mode"}:
        value = command_value(payload)
        return [value] if value is not None else None
    if name == "room_clean":
        segments = payload
        if isinstance(payload, dict):
            segments = payload.get("segments", payload.get("value", []))
        if int_like(segments):
            return [int(str(segments).strip())]
        if isinstance(segments, list):
            return [int(str(segment).strip()) for segment in segments]
        return segments
    if name == "zone_clean":
        zones = payload
        if isinstance(payload, dict):
            zones = payload.get("zones", payload.get("value", []))
        return zones
    return payload if isinstance(payload, (dict, list)) else {"value": payload}


def validate_command(command: dict[str, Any], mode: str) -> tuple[bool, str]:
    name = str(command.get("command") or "")
    if mode == "monitor-only":
        return False, "command mode is monitor-only"
    allowed = SAFE_COMMANDS if mode == "safe" else FULL_COMMANDS
    if command.get("fleet"):
        allowed = {"pause_all", "dock_all", "run_plan"} if mode == "full" else {"pause_all", "dock_all"}
    if name not in allowed:
        return False, f"command {name!r} is not allowed in {mode} mode"
    return validate_command_payload(command)


def demo_snapshots(cfg: dict[str, Any], command_states: dict[str, str]) -> list[dict[str, Any]]:
    now = int(time.time())
    snapshots: list[dict[str, Any]] = []
    for index, device in enumerate(cfg.get("devices") or []):
        if not isinstance(device, dict) or not bool_from_config(device.get("enabled"), True):
            continue
        device_id = sanitize_segment(device.get("id"), f"vacuum_{index + 1}")
        state = command_states.get(device_id, "docked")
        snapshots.append({
            "id": device_id,
            "name": device.get("name") or device_id,
            "group": device.get("group") or "all",
            "state": state,
            "battery": max(20, 91 - index * 7),
            "error_code": 0,
            "error_text": "none",
            "dock_status": "docked" if state in {"docked", "charging"} else "away",
            "fan_power": "balanced",
            "water_box_mode": "standard",
            "clean_area_m2": 0 if state == "docked" else 24 + index,
            "clean_time_min": 0 if state == "docked" else 18 + index,
            "last_update_epoch": now,
            "api_latency_ms": 1,
        })
    return snapshots


def apply_demo_command(command: dict[str, Any], command_states: dict[str, str]) -> str:
    device_id = str(command.get("device_id") or "")
    name = str(command.get("command") or "")
    if command.get("fleet"):
        if name == "pause_all":
            for key in list(command_states):
                command_states[key] = "paused"
            return "ok: fleet paused"
        if name == "dock_all":
            for key in list(command_states):
                command_states[key] = "returning"
            return "ok: fleet returning"
        if name == "run_plan":
            return "ok: demo plan accepted"
    if name == "start":
        command_states[device_id] = "cleaning"
    elif name == "pause":
        command_states[device_id] = "paused"
    elif name in {"stop", "dock"}:
        command_states[device_id] = "returning"
    elif name == "locate":
        command_states[device_id] = command_states.get(device_id, "docked")
    return f"ok: demo {name}"


def simple_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "name") and hasattr(value, "value"):
        return getattr(value, "name", str(value)).lower()
    if isinstance(value, (list, tuple)):
        return [simple_value(item) for item in value[:20]]
    if isinstance(value, dict):
        return {str(k): simple_value(v) for k, v in list(value.items())[:50]}
    return str(value)


def object_to_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return {str(k): simple_value(v) for k, v in value.items()}
    if dataclasses.is_dataclass(value):
        return {str(k): simple_value(v) for k, v in dataclasses.asdict(value).items()}
    for method in ("model_dump", "dict", "as_dict", "to_dict"):
        func = getattr(value, method, None)
        if callable(func):
            try:
                result = func()
                if isinstance(result, dict):
                    return {str(k): simple_value(v) for k, v in result.items()}
            except Exception as exc:
                logging.getLogger(PLUGIN_NAME).debug("object_to_dict %s.%s() failed: %s", type(value).__name__, method, exc)
    attrs = getattr(value, "__dict__", {})
    if isinstance(attrs, dict):
        return {str(k): simple_value(v) for k, v in attrs.items() if not str(k).startswith("_")}
    return {}


def first_present(data: dict[str, Any], keys: tuple[str, ...], default: Any = "") -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default


async def maybe_await(value: Any) -> Any:
    if asyncio.iscoroutine(value):
        return await value
    return value


async def call_maybe_async(func: Any, *args: Any, timeout: float | None = None) -> Any:
    result = func(*args)
    if asyncio.iscoroutine(result):
        if timeout is not None and timeout > 0:
            return await asyncio.wait_for(result, timeout=timeout)
        return await result
    return result


def load_user_config() -> dict[str, Any]:
    return load_json(USER_CONFIG_FILE)


def save_user_config(user: dict[str, Any]) -> None:
    USER_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = USER_CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(user, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.chmod(tmp, 0o600)
    tmp.replace(USER_CONFIG_FILE)


def roborock_api_client(email: str, region: str, pending: dict[str, Any] | None = None) -> Any:
    from roborock.web_api import RoborockApiClient  # type: ignore

    base_url = None
    if pending and pending.get("base_url"):
        base_url = str(pending.get("base_url"))
    else:
        base_url = roborock_base_url(region)
    client = RoborockApiClient(username=email, base_url=base_url)
    device_identifier = str((pending or {}).get("device_identifier") or "")
    if device_identifier:
        setattr(client, "_device_identifier", device_identifier)
    return client


def auth_result(ok: bool, message: str, **extra: Any) -> dict[str, Any]:
    result = {"ok": ok, "message": redact(message)}
    result.update(extra)
    return result


async def request_roborock_code() -> dict[str, Any]:
    cfg = load_config()
    roborock_cfg = cfg.get("roborock") or {}
    email = roborock_cfg.get("email") or ""
    region = roborock_cfg.get("region") or "auto"
    if not email:
        return auth_result(False, "Enter a Roborock email address first", status="not_configured")

    try:
        client = roborock_api_client(email, region)
        await maybe_await(client.request_code_v4())
        base_url = await maybe_await(client.base_url)
    except Exception as exc:
        return auth_result(False, str(exc), status=classify_error(exc))

    user = load_user_config()
    roborock_user = user.setdefault("roborock", {})
    auth = roborock_user.setdefault("auth", {})
    auth["method"] = "email_code"
    auth["pending"] = {
        "base_url": base_url,
        "device_identifier": getattr(client, "_device_identifier", ""),
        "region": region,
        "requested_at": int(time.time()),
    }
    auth.pop("last_error", None)
    save_user_config(user)
    return auth_result(True, "Verification code requested", status="code_requested", base_url=base_url)


async def verify_roborock_code(code: str) -> dict[str, Any]:
    code = str(code or "").strip()
    if not code:
        return auth_result(False, "Enter the verification code from the Roborock email", status="invalid_code")

    cfg = load_config()
    roborock_cfg = cfg.get("roborock") or {}
    email = roborock_cfg.get("email") or ""
    region = roborock_cfg.get("region") or "auto"
    if not email:
        return auth_result(False, "Enter a Roborock email address first", status="not_configured")
    pending = roborock_auth(cfg).get("pending")
    pending = pending if isinstance(pending, dict) else {}

    try:
        client = roborock_api_client(email, region, pending)
        user_data = await maybe_await(client.code_login_v4(code))
        base_url = await maybe_await(client.base_url)
    except Exception as exc:
        return auth_result(False, str(exc), status=classify_error(exc))

    user = load_user_config()
    roborock_user = user.setdefault("roborock", {})
    auth = roborock_user.setdefault("auth", {})
    auth["method"] = "email_code"
    auth["base_url"] = base_url
    auth["user_data"] = user_data.as_dict()
    auth["rruid"] = str(getattr(user_data, "rruid", "") or "")
    auth["authenticated_at"] = int(time.time())
    auth.pop("pending", None)
    auth.pop("last_error", None)
    roborock_user.pop("password", None)
    save_user_config(user)
    return auth_result(True, "Roborock account verified", status="verified", base_url=base_url)


def discover_roborock_devices() -> dict[str, Any]:
    cfg = load_config()
    if not has_verified_roborock_login(cfg):
        return auth_result(False, "Roborock login is not verified", status="not_configured")

    logger = logging.getLogger(f"{PLUGIN_NAME}.auth")
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    runtime = RoborockRuntime(cfg, logger)
    try:
        runtime.run_async(runtime.connect(), timeout=int(cfg.get("timeout_seconds") or 15))
    except Exception as exc:
        return auth_result(False, str(exc), status=classify_error(exc))

    discovered = [device_identity(device, index) for index, device in enumerate(runtime.devices)]
    configured = save_discovered_devices(discovered)
    return auth_result(
        True,
        f"Discovered {len(discovered)} Roborock device(s)",
        status="devices_discovered",
        device_count=len(discovered),
        configured_count=len(configured),
    )


def run_auth_command(argv: list[str]) -> int:
    if not argv:
        result = auth_result(False, "Missing auth command", status="usage_error")
        print(json.dumps(result, sort_keys=True))
        return 2
    command = argv[0]
    if command == "request-code":
        result = asyncio.run(request_roborock_code())
    elif command == "verify-code":
        result = asyncio.run(verify_roborock_code(argv[1] if len(argv) > 1 else ""))
    elif command == "discover-devices":
        result = discover_roborock_devices()
    else:
        result = auth_result(False, f"Unknown auth command {command}", status="usage_error")
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 2


class RoborockRuntime:
    def __init__(self, cfg: dict[str, Any], logger: logging.Logger) -> None:
        self.cfg = cfg
        self.logger = logger
        self.manager: Any = None
        self.devices: list[Any] = []
        self.next_connect_attempt = 0.0
        self.connect_failures = 0
        self.loop = asyncio.new_event_loop()

    def run_async(self, coro: Any, timeout: int | None = None) -> Any:
        previous_loop = None
        try:
            previous_loop = asyncio.get_event_loop()
        except RuntimeError:
            previous_loop = None
        asyncio.set_event_loop(self.loop)
        try:
            wrapped = asyncio.wait_for(coro, timeout=timeout) if timeout else coro
            return self.loop.run_until_complete(wrapped)
        finally:
            if previous_loop is not self.loop:
                asyncio.set_event_loop(previous_loop)

    def close(self) -> None:
        if self.loop.is_closed():
            return
        try:
            for task in asyncio.all_tasks(self.loop):
                task.cancel()
            self.loop.run_until_complete(asyncio.sleep(0))
        except Exception:
            pass
        self.loop.close()

    async def connect(self) -> None:
        if self.manager is not None:
            return
        now = time.monotonic()
        if now < self.next_connect_attempt:
            remaining = int(self.next_connect_attempt - now)
            raise RuntimeError(f"Roborock login backoff active; retry in {remaining} seconds")
        roborock_cfg = self.cfg.get("roborock") or {}
        email = roborock_cfg.get("email") or ""
        user_data_raw = roborock_user_data(self.cfg)
        if not email or not user_data_raw:
            raise RuntimeError("Roborock login is not verified; send and verify an email code on the plugin page")

        try:
            from roborock.devices.device_manager import create_device_manager  # type: ignore
            from roborock.devices.device_manager import UserParams  # type: ignore
            from roborock.data import UserData  # type: ignore
        except Exception as exc:
            raise RuntimeError(f"python-roborock is unavailable: {exc}") from exc

        self.logger.info("Connecting to Roborock account %s", redact(email))
        try:
            timeout = int(self.cfg.get("timeout_seconds") or 15)
            auth = roborock_auth(self.cfg)
            base_url = auth.get("base_url") or roborock_base_url(roborock_cfg.get("region"))
            user_data = UserData.from_dict(user_data_raw)
            user_params = UserParams(username=email, user_data=user_data, base_url=base_url or None)
            self.manager = await call_maybe_async(create_device_manager, user_params, timeout=timeout)
            self.devices = list(await call_maybe_async(self.manager.get_devices, timeout=timeout))
        except Exception as exc:
            self.connect_failures += 1
            delay = min(300 * (2 ** min(self.connect_failures - 1, 3)), 3600)
            if classify_error(exc) == "auth_rate_limited":
                delay = max(delay, 1800)
            self.next_connect_attempt = time.monotonic() + delay
            raise RuntimeError(f"{redact(exc)}; backing off Roborock login for {delay} seconds") from exc
        self.connect_failures = 0
        self.next_connect_attempt = 0.0
        self.logger.info("Discovered %s Roborock device(s)", len(self.devices))
        discovered = [device_identity(device, index) for index, device in enumerate(self.devices)]
        try:
            configured = save_discovered_devices(discovered)
            self.cfg.setdefault("roborock", {})["discovered_devices"] = discovered
            self.cfg["devices"] = configured
            self.logger.info("Saved %s discovered device row(s) to plugin configuration", len(discovered))
        except Exception as exc:
            self.logger.warning("Could not save discovered Roborock devices: %s", redact(exc))

    async def poll(self) -> list[dict[str, Any]]:
        await self.connect()
        snapshots: list[dict[str, Any]] = []
        started = time.monotonic()
        for index, device in enumerate(self.devices):
            try:
                snapshots.append(await self.snapshot_device(device, index, started))
            except Exception as exc:
                self.logger.warning("Skipping Roborock device %s after snapshot error: %s", index + 1, redact(exc))
        return snapshots

    async def snapshot_device(self, device: Any, index: int, started: float) -> dict[str, Any]:
        props = getattr(device, "v1_properties", None) or getattr(device, "properties", None)
        status_obj = getattr(props, "status", None) if props is not None else None
        consumable_obj = getattr(props, "consumable", None) if props is not None else None

        for obj in (status_obj, consumable_obj):
            refresh = getattr(obj, "refresh", None)
            if callable(refresh):
                if not inspect.iscoroutinefunction(refresh):
                    self.logger.debug("Skipping synchronous Roborock refresh for device %s", index + 1)
                    continue
                try:
                    refresh_timeout = max(1, min(5, int(self.cfg.get("timeout_seconds") or 15)))
                    await call_maybe_async(refresh, timeout=refresh_timeout)
                except asyncio.TimeoutError:
                    self.logger.warning("Roborock property refresh timed out for device %s", index + 1)
                except Exception as exc:
                    self.logger.debug("Roborock refresh warning: %s", redact(exc))

        status = object_to_dict(getattr(status_obj, "value", status_obj))
        consumable = object_to_dict(getattr(consumable_obj, "value", consumable_obj))

        device_info = device_identity(device, index)
        device_id = device_info["default_topic_id"]
        clean_area = first_present(status, ("clean_area", "clean_area_m2", "area"), "")
        if isinstance(clean_area, (int, float)) and clean_area > 1000:
            clean_area = round(float(clean_area) / 1_000_000.0, 2)
        clean_time = first_present(status, ("clean_time", "clean_time_min"), "")
        if isinstance(clean_time, (int, float)) and clean_time > 300:
            clean_time = round(float(clean_time) / 60.0, 1)

        return {
            "id": device_id,
            "_source_id": device_info.get("source_id"),
            "_default_topic_id": device_info.get("default_topic_id"),
            "name": device_info.get("name") or device_id,
            "group": device_info.get("group") or "all",
            "state": str(first_present(status, ("state", "state_name", "status"), "unknown")).lower(),
            "battery": first_present(status, ("battery", "battery_level", "battery_percent"), ""),
            "error_code": first_present(status, ("error_code", "error"), 0),
            "error_text": str(first_present(status, ("error_text", "error_message"), "none")).lower(),
            "dock_status": str(first_present(status, ("dock_status", "dock_type"), "unknown")).lower(),
            "fan_power": first_present(status, ("fan_power", "fan_power_name", "fan_mode"), ""),
            "water_box_mode": first_present(status, ("water_box_mode", "mop_mode"), ""),
            "clean_area_m2": clean_area,
            "clean_time_min": clean_time,
            "main_brush_left_h": first_present(consumable, ("main_brush_work_time", "main_brush_left_h"), ""),
            "side_brush_left_h": first_present(consumable, ("side_brush_work_time", "side_brush_left_h"), ""),
            "filter_left_h": first_present(consumable, ("filter_work_time", "filter_left_h"), ""),
            "sensor_dirty_left_h": first_present(consumable, ("sensor_dirty_time", "sensor_dirty_left_h"), ""),
            "last_update_epoch": int(time.time()),
            "api_latency_ms": int((time.monotonic() - started) * 1000),
        }

    async def send_command(self, device_id: str, name: str, payload: Any) -> str:
        await self.connect()
        target = await self.find_device(device_id)
        command_name = COMMAND_NAME_MAP.get(name, name)
        params = command_params(name, payload)
        timeout = int(self.cfg.get("timeout_seconds") or 15)

        # python-roborock exposes a single canonical entry point for raw V1
        # commands: device.v1_properties.command.send(method, params). The
        # status/consumable reads we already do go through the same RPC channel,
        # so if reads work this send works too. Call it directly and let any
        # RoborockException propagate to process_commands, which logs it and
        # publishes a command_result error instead of masking the real cause.
        send = self.device_command_sender(target)
        if send is None:
            raise RuntimeError(
                "Roborock command interface is unavailable on this device "
                "(no v1 command trait); the python-roborock version may be unsupported"
            )
        await call_maybe_async(send, command_name, params, timeout=timeout)
        return f"ok: {name}"

    @staticmethod
    def device_command_sender(target: Any) -> Any:
        props = getattr(target, "v1_properties", None) or getattr(target, "properties", None)
        command_trait = getattr(props, "command", None) if props is not None else None
        send = getattr(command_trait, "send", None) if command_trait is not None else None
        return send if callable(send) else None

    async def find_device(self, device_id: str) -> Any:
        await self.connect()
        requested = sanitize_segment(device_id, "device")
        configured = [
            normalized
            for index, device in enumerate(self.cfg.get("devices") or [])
            if (normalized := normalize_device_entry(device, index)) is not None
        ]
        for index, device in enumerate(self.devices):
            identity = device_identity(device, index)
            if sanitize_segment(identity.get("default_topic_id"), "device") == requested:
                return device
            for config_device in configured:
                if sanitize_segment(config_device.get("id"), "device") != requested:
                    continue
                if config_device.get("source_id") and config_device.get("source_id") == identity.get("source_id"):
                    return device
                if config_device.get("default_topic_id") and config_device.get("default_topic_id") == identity.get("default_topic_id"):
                    return device
        raise RuntimeError(f"Unknown Roborock device id {device_id!r}")


def process_commands(
    cfg: dict[str, Any],
    prefix: str,
    client: Any,
    runtime: RoborockRuntime | None,
    command_states: dict[str, str],
    logger: logging.Logger,
) -> None:
    while True:
        try:
            message = COMMAND_QUEUE.get_nowait()
        except queue.Empty:
            return

        command = parse_command(prefix, message)
        if not command:
            continue
        ok, reason = validate_command(command, cfg.get("command_mode", "safe"))
        device_id = str(command.get("device_id") or "_fleet")
        command_name = str(command.get("command") or "")
        result_topic = f"{prefix}/{sanitize_segment(device_id, 'device')}/command_result"
        if command.get("fleet"):
            result_topic = f"{prefix}/_fleet/command_result"
        if not ok:
            publish_raw(client, result_topic, {"status": "rejected", "reason": reason}, retain=False)
            logger.warning("Rejected command %s for %s: %s", command_name, device_id, reason)
            continue

        try:
            if cfg.get("demo_mode"):
                result = apply_demo_command(command, command_states)
            elif runtime is not None:
                result = runtime.run_async(
                    runtime.send_command(device_id, command_name, command.get("payload")),
                    timeout=int(cfg.get("timeout_seconds") or 15),
                )
            else:
                result = "error: no runtime configured"
            publish_raw(client, result_topic, {"status": "accepted", "message": result, "at": int(time.time())}, retain=False)
            logger.info("Command %s for %s accepted: %s", command_name, device_id, result)
        except Exception as exc:
            publish_raw(client, result_topic, {"status": "error", "message": redact(exc), "at": int(time.time())}, retain=False)
            logger.error("Command %s for %s failed: %s", command_name, device_id, redact(exc))


def subscribe_commands(client: Any, prefix: str, mode: str, logger: logging.Logger) -> None:
    if mode == "monitor-only":
        return
    for topic in (f"{prefix}/+/set/#", f"{prefix}/_fleet/set/#"):
        client.subscribe(topic, qos=0)
        logger.info("Subscribed to command topic %s", topic)


def wait_seconds(seconds: int) -> None:
    deadline = time.monotonic() + seconds
    while not STOP_EVENT.is_set() and time.monotonic() < deadline:
        time.sleep(min(1.0, deadline - time.monotonic()))


def run() -> int:
    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    cfg = load_config()
    logger = setup_logging(debug=bool(cfg.get("debug")))
    logger.info("Starting %s v%s", PLUGIN_NAME, VERSION)

    if not cfg.get("enabled"):
        logger.info("Plugin is disabled. Enable it on the LoxBerry plugin page.")
        write_status("disabled", "Plugin is disabled")
        return 0

    mqtt_cfg = cfg.get("mqtt") or {}
    prefix = mqtt_cfg.get("topic_prefix") or PLUGIN_NAME
    if mqtt_cfg.get("register_mqtt_subscription", True):
        register_mqtt_subscription(prefix, logger)

    try:
        client = create_mqtt_client(f"{PLUGIN_NAME}-{os.getpid()}", logger)
        settings = mqtt_settings(cfg)
        connect_mqtt(client, settings, logger)
        subscribe_commands(client, prefix, cfg.get("command_mode", "safe"), logger)
        if not cfg.get("demo_mode"):
            configured_ids = {
                sanitize_segment(device.get("id"), "device")
                for device in cfg.get("devices") or []
                if isinstance(device, dict) and bool_from_config(device.get("enabled"), True)
            }
            clear_device_retained_topics(client, prefix, LEGACY_DEMO_DEVICE_IDS - configured_ids, logger)
    except Exception as exc:
        logger.error("MQTT setup failed: %s", redact(exc))
        write_status("mqtt_error", str(exc))
        return 0

    runtime: RoborockRuntime | None = None
    if not cfg.get("demo_mode") and cfg.get("integration_mode") == "standalone":
        runtime = RoborockRuntime(cfg, logger)
        roborock_cfg = cfg.get("roborock") or {}
        if not roborock_cfg.get("email") or not has_verified_roborock_login(cfg):
            logger.info("Roborock login is not verified. Enable demo mode or verify the account with an email code on the plugin page.")
            publish_raw(client, f"{prefix}/_status", "not_configured")
            publish_raw(client, f"{prefix}/_last_error", "Roborock login is not verified")
            write_status("not_configured", "Roborock login is not verified")
            client.loop_stop()
            client.disconnect()
            return 0

    command_states = {device.get("id", "main"): "docked" for device in cfg.get("devices") or [] if isinstance(device, dict)}

    try:
        while not STOP_EVENT.is_set():
            started = time.monotonic()
            try:
                if runtime is not None and runtime.cfg.get("devices"):
                    cfg["devices"] = runtime.cfg["devices"]
                process_commands(cfg, prefix, client, runtime, command_states, logger)
                if cfg.get("demo_mode"):
                    snapshots = demo_snapshots(cfg, command_states)
                elif runtime is not None:
                    timeout = int(cfg.get("timeout_seconds") or 15)
                    device_count = max(1, len(cfg.get("devices") or []))
                    snapshots = runtime.run_async(runtime.poll(), timeout=max(timeout + 5, timeout * device_count))
                    snapshots = apply_device_config(runtime.cfg, snapshots)
                else:
                    snapshots = []
                retained_topics: set[str] = set()
                for snapshot in snapshots:
                    retained_topics.update(publish_device_snapshot(client, prefix, snapshot))
                retained_topics.update(publish_health(client, prefix, "online", snapshots))
                active_device_ids = {
                    sanitize_segment(snapshot.get("id"), "device")
                    for snapshot in snapshots
                    if isinstance(snapshot, dict)
                }
                clear_stale_retained_topics(client, prefix, retained_topics, active_device_ids, logger)
                write_status("online", "", len(snapshots))
                logger.info("Published %s vacuum snapshot(s) in %sms", len(snapshots), int((time.monotonic() - started) * 1000))
            except Exception as exc:
                status = classify_error(exc)
                message = redact(exc)
                logger.error("Polling cycle failed: %s", message)
                publish_raw(client, f"{prefix}/_status", status)
                publish_raw(client, f"{prefix}/_last_error", message)
                publish_raw(client, f"{prefix}/_last_poll_epoch", int(time.time()))
                write_status(status, message)
            wait_seconds(int(cfg.get("poll_interval_seconds") or 30))
    finally:
        try:
            publish_raw(client, f"{prefix}/_status", "offline")
            time.sleep(0.2)
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass
        if runtime is not None:
            runtime.close()
        logger.info("Stopped %s", PLUGIN_NAME)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        raise SystemExit(run_auth_command(sys.argv[2:]))
    raise SystemExit(run())
