# Internet Healthcheck

A small Raspberry Pi service that records the health of your internet connection and helps you investigate dropouts.

Every five seconds it runs ping, DNS, TCP and HTTPS checks, stores the results in SQLite, and serves a dashboard. Enter the time of a problem and it produces a plain-text report of what was and wasn't working.

It is most useful connected directly to the ISP router, outside any firewall or failover gateway that could hide a fault.

![Dashboard during a speed test, with data streaming out of a black hole, using sample data](docs/dashboard.jpg)

## Features

- Live status and response-time history for each check
- Full-screen scene driven by real data: every check fires a beam, and a speed test streams in as it is measured
- Consecutive failures grouped into incidents
- Copyable report for any time in the last 30 days
- Optional on-demand speed test with history

It uses only the Python standard library and plain JavaScript, with no build step. The scene is drawn by the device viewing the dashboard, not the Pi. **Pause motion** stops it, and it starts paused if that device is set to reduce motion.

## Security

**The dashboard has no login and uses plain HTTP. It listens on all network interfaces.** Do not expose it to the internet. Use a firewall to limit port 8080 to devices you trust, over both IPv4 and IPv6.

To stop other websites reaching the dashboard through your browser, it only answers to an IP address, `localhost`, or the Pi's own hostname. Add any other names to `MONITOR_ALLOWED_HOSTS`.

## Requirements

- Linux with systemd (developed on Debian 13, Raspberry Pi 5)
- Python 3.11 or newer
- `ping`, `dig` and `curl`
- Optional: the [Ookla Speedtest CLI](https://www.speedtest.net/apps/cli) at `/usr/bin/speedtest`

If `ping`, `dig` or `curl` is missing, its checks are not recorded, and a warning is logged at startup.

The speed test runs Ookla's CLI with `--accept-license --accept-gdpr`, so using it means accepting Ookla's terms. Read them first.

## Install

From a copy of this repository on the Pi:

```bash
sudo apt install python3 iputils-ping bind9-dnsutils curl
sudo useradd --system --no-create-home --shell /usr/sbin/nologin internet-healthcheck
sudo mkdir -p /opt/internet-healthcheck
sudo cp -r *.py web /opt/internet-healthcheck/
sudo cp config.example.env /opt/internet-healthcheck/config.env
sudo nano /opt/internet-healthcheck/config.env
sudo cp deploy/internet-healthcheck.service /etc/systemd/system/
```

Set up your firewall, then start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now internet-healthcheck
```

Open `http://<pi-address>:8080`.

### Update

Copy the new `*.py` files and `web` folder over the old ones, then run `sudo systemctl restart internet-healthcheck`. Your settings and history are kept. See the [changelog](CHANGELOG.md) for what changed.

If your install is still named `internet-monitor`, [migrate it](docs/migrate-from-internet-monitor.md) instead.

## Configuration

Settings come from `config.env` beside `settings.py`, or from environment variables, which take priority.

| Setting | Default | Purpose |
|---|---|---|
| `MONITOR_GATEWAY` | `192.168.0.1` | Router to ping |
| `MONITOR_ISP_DNS` | none | ISP DNS servers, comma separated |
| `MONITOR_ISP_DNS6` | none | ISP IPv6 DNS servers, comma separated |
| `MONITOR_ALLOWED_HOSTS` | none | Extra hostnames for the dashboard, comma separated |
| `MONITOR_PORT` | `8080` | Dashboard port |
| `MONITOR_INTERVAL` | `5` | Seconds between cycles, minimum 5 |
| `MONITOR_DB` | `/var/lib/internet-healthcheck/health.sqlite3` | Monitoring database |

Speed-test results are stored in `speedtests.sqlite3` in the same folder as the monitoring database.

## API

| Endpoint | Returns |
|---|---|
| `GET /api/health` | Whether recent samples exist |
| `GET /api/live` | Latest result of each check |
| `GET /api/data?hours=1` | Dashboard data, 1 to 24 hours |
| `GET /api/report?ts=<unix>&before=90&after=60` | Text report around a time |
| `GET /speed/api` | Speed-test status and history |
| `GET /speed/api/live` | Speed-test status only |

## Reading the results

Incident labels are heuristics, not a diagnosis. One failed check is rarely an outage, and the monitor cannot tell whether a fault is in your router, the line or the ISP's network. A speed test can itself slow or fail other checks while it runs, so reports list any that overlap.

Reports contain your router and DNS server addresses. Check them before posting publicly.

## Project layout

| Path | Purpose |
|---|---|
| `internet_healthcheck.py` | Checks, database, reports and web server |
| `speed_test.py` | Speed test and its history |
| `settings.py` | Reads the configuration |
| `web/` | Dashboard, joined into one page when the service starts |
| `deploy/` | systemd service |
| `tests/` | Automated tests |

## Tests

```bash
python3 -m unittest
```

No packages or network access are needed. Please run them before opening a pull request.

## License

[MIT](LICENSE). The Ookla Speedtest CLI is separate software with its own terms.
