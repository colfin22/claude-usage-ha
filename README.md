# claude-usage-ha

Shows your Claude Code plan usage in Home Assistant: the 5-hour session limit
and the 7-day weekly limit, as percentages, with their reset times.

It runs on the machine where Claude Code is logged in, reads the usage numbers
every few minutes and publishes them over MQTT. Home Assistant's MQTT discovery
creates the sensors automatically.

| Sensor | Example |
|---|---|
| Session usage | `52 %` |
| Session resets | timestamp |
| Weekly usage | `74 %` |
| Weekly resets | timestamp |

The two usage sensors also carry a `resets_local` attribute: the reset time
already formatted in the local time zone of the machine running the script
(`13:40` for the session, `Wed 13:00` for the week). Handy for places that
can't format a timestamp themselves, such as a Stream Deck key label.

## How it works

- Reads the access token Claude Code stores after `claude login`
  (`~/.claude/.credentials.json` by default). Nothing else to log in to.
- Calls the same usage endpoint Claude Code's own `/usage` view uses. **This
  endpoint is undocumented** and could change or disappear; if it does, the
  sensors go `unavailable` and nothing else breaks.
- The token is only sent to `api.anthropic.com`. It is never logged and never
  published to MQTT. Home Assistant only receives the numbers.
- The script never refreshes or writes the token. If Claude Code hasn't been
  used for long enough that its token expired, the sensors show `unavailable`
  until Claude Code runs again.

## Unofficial

This is a community project, not made or supported by Anthropic. It reads your
own account's usage with your own Claude Code login.

## Requirements

- Python 3.10+
- `paho-mqtt` 2.x
- An MQTT broker that Home Assistant uses, and an account on it

## Install

```sh
git clone https://github.com/colfin22/claude-usage-ha ~/claude-usage-ha
cd ~/claude-usage-ha
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Configure

All settings are environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `MQTT_HOST` | `localhost` | Broker address |
| `MQTT_PORT` | `1883` | Broker port |
| `MQTT_USERNAME` | – | Broker user |
| `MQTT_PASSWORD_FILE` | – | File holding the broker password (preferred) |
| `MQTT_PASSWORD` | – | Broker password, if not using a file |
| `POLL_INTERVAL` | `300` | Seconds between updates (minimum 60) |
| `CLAUDE_CREDENTIALS` | `~/.claude/.credentials.json` | Claude Code credentials file |
| `DEVICE_NAME` | `Claude usage` | Device name in Home Assistant |
| `DEVICE_ID` | `claude_usage` | Used in entity IDs and topics |
| `DISCOVERY_PREFIX` | `homeassistant` | MQTT discovery prefix |

With the default device name Home Assistant creates
`sensor.claude_usage_session_usage`, `sensor.claude_usage_weekly_usage`,
`sensor.claude_usage_session_resets` and `sensor.claude_usage_weekly_resets`.

## Run as a service (systemd, per user)

The service file expects the clone at `~/claude-usage-ha`. Copy
`claude-usage-ha.service` to `~/.config/systemd/user/`, copy `env.example` to
`~/.config/claude-usage-ha/env` and fill it in, then:

```sh
systemctl --user daemon-reload
systemctl --user enable --now claude-usage-ha
loginctl enable-linger "$USER"   # keep it running when you're logged out
```

## Idea: usage bars on a Stream Deck

![Stream Deck page: session and weekly usage as rows of lit keys](docs/stream-deck.png)

The top row shows the usage and reset times straight from the sensors. The two
rows below are bars: each key is 20 %, lit keys are what you have left, and
they go dark from the right as you use the session or the week.

Each bar key is a Home Assistant **Threshold** helper on a usage sensor, with
only a lower limit set: 99.9, 79.9, 59.9, 39.9 and 19.9. A helper is on while
usage is at or below its limit, so a key goes dark as soon as usage reaches
100, 80, 60, 40 or 20 %. (The threshold helper counts the limit itself as
below, which is why the limits sit just under the round numbers.) Show each
helper as a key with a lit image for on and an unlit image for off.

## Please be gentle with the endpoint

The default is one request every 5 minutes. There's a floor of 60 seconds;
please don't go lower.

## Licence

MIT
