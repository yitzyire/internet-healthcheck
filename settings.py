"""Settings from config.env beside this file, or from environment variables."""

import os
from pathlib import Path


def load_config(path):
    """Read KEY=VALUE lines; real environment variables take priority."""
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
        key, sep, value = line.strip().partition('=')
        if sep and not key.startswith('#'):
            os.environ.setdefault(key.strip(), value.strip())


def address_list(name):
    return [a.strip() for a in os.environ.get(name, '').split(',') if a.strip()]


load_config(Path(__file__).with_name('config.env'))
DB = Path(os.environ.get('MONITOR_DB', '/var/lib/internet-healthcheck/health.sqlite3'))
INTERVAL = max(5, int(os.environ.get('MONITOR_INTERVAL', '5')))
PORT = int(os.environ.get('MONITOR_PORT', '8080'))
GATEWAY = os.environ.get('MONITOR_GATEWAY', '192.168.0.1')
ALLOWED_HOSTS = {h.lower() for h in address_list('MONITOR_ALLOWED_HOSTS')}
ISP_DNS = address_list('MONITOR_ISP_DNS')
ISP_DNS6 = address_list('MONITOR_ISP_DNS6')
