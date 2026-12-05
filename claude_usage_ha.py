#!/usr/bin/env python3
"""Publish Claude Code plan usage (5-hour session and 7-day weekly limits) to
Home Assistant over MQTT, with MQTT discovery so the sensors appear on their own.

The usage numbers come from the same endpoint Claude Code's own /usage view
uses. It is undocumented and may change without notice. The access token is
read from the credentials file Claude Code keeps after `claude login`; it is
only ever sent to api.anthropic.com and is never logged or published.

Configuration is by environment variables (see README.md).
"""
from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import paho.mqtt.client as mqtt

__version__ = "0.1.0"

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
BETA_HEADER = "oauth-2025-04-20"
MIN_INTERVAL = 60

log = logging.getLogger("claude-usage-ha")


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


class Config:
    def __init__(self) -> None:
        self.credentials = Path(os.path.expanduser(env("CLAUDE_CREDENTIALS", "~/.claude/.credentials.json")))
        self.interval = max(MIN_INTERVAL, int(env("POLL_INTERVAL", "300")))
        self.mqtt_host = env("MQTT_HOST", "localhost")
        self.mqtt_port = int(env("MQTT_PORT", "1883"))
        self.mqtt_user = env("MQTT_USERNAME")
        password_file = env("MQTT_PASSWORD_FILE")
        self.mqtt_password = (
            Path(os.path.expanduser(password_file)).read_text().strip() if password_file else env("MQTT_PASSWORD")
        )
        self.discovery_prefix = env("DISCOVERY_PREFIX", "homeassistant")
        self.device_id = env("DEVICE_ID", "claude_usage")
        self.device_name = env("DEVICE_NAME", "Claude usage")
        self.base = f"claude_usage/{self.device_id}"


def read_token(path: Path) -> str:
    data = json.loads(path.read_text())
    oauth = data.get("claudeAiOauth") or {}
    token = oauth.get("accessToken")
    if not token:
        raise RuntimeError(f"no access token in {path} - is Claude Code logged in?")
    expires_ms = oauth.get("expiresAt")
    if expires_ms and expires_ms / 1000 < time.time():
        raise RuntimeError("Claude Code access token has expired - run Claude Code once to refresh it")
    return token


def fetch_usage(token: str) -> dict:
    request = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": BETA_HEADER,
            "User-Agent": f"claude-usage-ha/{__version__}",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def to_state(usage: dict) -> dict:
    def window(key: str) -> tuple[float | None, str | None]:
        block = usage.get(key) or {}
        value = block.get("utilization")
        return (round(float(value), 1) if value is not None else None, block.get("resets_at"))

    session, session_reset = window("five_hour")
    weekly, weekly_reset = window("seven_day")
    return {
        "session": session,
        "session_resets_at": session_reset,
        "session_resets_local": local_time(session_reset, "%H:%M"),
        "weekly": weekly,
        "weekly_resets_at": weekly_reset,
        "weekly_resets_local": local_time(weekly_reset, "%a %H:%M"),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def local_time(iso: str | None, fmt: str) -> str | None:
    """Reset time in this machine's local time zone, for places that can't convert
    a timestamp themselves (e.g. a Stream Deck key label)."""
    if not iso:
        return None
    # resets_at is often a fraction of a second before the minute (13:39:59.9)
    when = datetime.fromisoformat(iso) + timedelta(seconds=30)
    return when.astimezone().strftime(fmt)


SENSORS = [
    # key, name, unit, device_class, icon
    ("session", "Session usage", "%", None, "mdi:timer-sand"),
    ("session_resets_at", "Session resets", None, "timestamp", "mdi:timer-refresh-outline"),
    ("weekly", "Weekly usage", "%", None, "mdi:calendar-week"),
    ("weekly_resets_at", "Weekly resets", None, "timestamp", "mdi:calendar-refresh-outline"),
]


def publish_discovery(client: mqtt.Client, cfg: Config) -> None:
    device = {
        "identifiers": [cfg.device_id],
        "name": cfg.device_name,
        "manufacturer": "claude-usage-ha",
        "sw_version": __version__,
    }
    for key, name, unit, device_class, icon in SENSORS:
        payload = {
            "name": name,
            "unique_id": f"{cfg.device_id}_{key}",
            "state_topic": f"{cfg.base}/state",
            "value_template": f"{{{{ value_json.{key} }}}}",
            "availability_topic": f"{cfg.base}/availability",
            "icon": icon,
            "device": device,
        }
        if key in ("session", "weekly"):
            payload["json_attributes_topic"] = f"{cfg.base}/state"
            payload["json_attributes_template"] = (
                f'{{{{ {{"resets_local": value_json.{key}_resets_local}} | tojson }}}}'
            )
        if unit:
            payload["unit_of_measurement"] = unit
            payload["state_class"] = "measurement"
        if device_class:
            payload["device_class"] = device_class
        client.publish(f"{cfg.discovery_prefix}/sensor/{cfg.device_id}/{key}/config", json.dumps(payload), retain=True)


def main() -> int:
    logging.basicConfig(level=env("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"claude-usage-ha-{cfg.device_id}")
    if cfg.mqtt_user:
        client.username_pw_set(cfg.mqtt_user, cfg.mqtt_password)
    client.will_set(f"{cfg.base}/availability", "offline", retain=True)

    def on_connect(c, _userdata, _flags, reason, _props):
        if reason.is_failure:
            log.error("MQTT connect failed: %s", reason)
            return
        log.info("connected to MQTT %s:%s", cfg.mqtt_host, cfg.mqtt_port)
        publish_discovery(c, cfg)

    client.on_connect = on_connect
    client.connect(cfg.mqtt_host, cfg.mqtt_port, keepalive=60)
    client.loop_start()

    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    while not stopping:
        try:
            state = to_state(fetch_usage(read_token(cfg.credentials)))
            if state["session"] is None and state["weekly"] is None:
                raise RuntimeError("usage reply had no five_hour/seven_day figures")
            client.publish(f"{cfg.base}/state", json.dumps(state), retain=True)
            client.publish(f"{cfg.base}/availability", "online", retain=True)
            log.info("session %s%% weekly %s%%", state["session"], state["weekly"])
        except urllib.error.HTTPError as err:
            log.warning("usage endpoint returned HTTP %s", err.code)
            client.publish(f"{cfg.base}/availability", "offline", retain=True)
        except Exception as err:  # keep running; report and retry next cycle
            log.warning("update failed: %s", err)
            client.publish(f"{cfg.base}/availability", "offline", retain=True)
        for _ in range(cfg.interval):
            if stopping:
                break
            time.sleep(1)

    client.publish(f"{cfg.base}/availability", "offline", retain=True)
    client.loop_stop()
    client.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(main())
