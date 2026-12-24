#!/usr/bin/env python3
"""Internet Healthcheck: connection checks, incident reports and the dashboard server.

Uses only the standard library, plus the ping, dig and curl commands.
"""

import collections
import concurrent.futures
import datetime as dt
import ipaddress
import json
import math
import re
import shutil
import socket
import sqlite3
import statistics
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, urlsplit

import speed_test
from settings import ALLOWED_HOSTS, DB, GATEWAY, INTERVAL, ISP_DNS, ISP_DNS6, PORT

VERSION = '0.4.0'


MAX_CONNECTIONS = 32
# Keep probe names stable: stored history and report links depend on them.
TARGETS = [
    ('gateway', 'ping', GATEWAY),
    ('cloudflare-ip', 'ping', '1.1.1.1'),
    ('google-ip', 'ping', '8.8.8.8'),
    *[(f'isp-dns-{i}', 'dns', a) for i, a in enumerate(ISP_DNS, 1)],
    ('cloudflare-dns', 'dns', '1.1.1.1'),
    ('google-dns', 'dns', '8.8.8.8'),
    *[(f'isp-dns6-{i}', 'dns6', a) for i, a in enumerate(ISP_DNS6, 1)],
    *[(f'isp-dns-tcp-{i}', 'dnstcp', a) for i, a in enumerate(ISP_DNS, 1)],
    ('https-cloudflare', 'https', 'www.cloudflare.com'),
    ('https-google', 'https', 'www.google.com'),
    ('tcp-cloudflare', 'tcp', '1.1.1.1:443'),
]
TARGET_NAMES = {n for n, _, _ in TARGETS}
PING_RE = re.compile(r'(\d+) packets? transmitted,\s*(\d+) (?:packets? )?received')
RTT_RE = re.compile(
    r'^(?:rtt|round-trip) min/avg/max/(?:mdev|stddev) = ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)', re.M
)
LOSS_RE = re.compile(r'(\d+(?:\.\d+)?)% packet loss')
RCODE_RE = re.compile(r'status:\s*([A-Z]+)')


def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.execute('PRAGMA busy_timeout=15000')
    db.execute('PRAGMA journal_mode=WAL')
    return db


def initialize():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        # Schema shared with v0.1/v0.2 databases; do not change it.
        db.execute(
            'CREATE TABLE IF NOT EXISTS probes (ts INTEGER NOT NULL, name TEXT NOT NULL, '
            'kind TEXT NOT NULL, target TEXT NOT NULL, ok INTEGER NOT NULL, ms REAL, '
            'detail TEXT NOT NULL, PRIMARY KEY (ts, name))'
        )
        db.execute('CREATE INDEX IF NOT EXISTS probes_name_ts ON probes(name, ts)')
        db.execute(
            'CREATE TABLE IF NOT EXISTS probe_metrics (ts INTEGER NOT NULL, name TEXT NOT NULL, '
            'packets_sent INTEGER, packets_received INTEGER, loss_pct REAL, jitter_ms REAL, '
            'min_ms REAL, max_ms REAL, dns_rcode TEXT, transport TEXT, PRIMARY KEY(ts,name))'
        )
        db.execute('CREATE INDEX IF NOT EXISTS metrics_name_ts ON probe_metrics(name,ts)')


def execute(cmd, timeout):
    """Run a probe command. OSError (e.g. tool not installed) is left to safe_check."""
    start = time.monotonic()
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, errors='replace', timeout=timeout, check=False
        )
        return (
            p.returncode,
            (p.stdout + '\n' + p.stderr).strip(),
            round((time.monotonic() - start) * 1000, 1),
        )
    except subprocess.TimeoutExpired as e:
        return 124, str(e), round((time.monotonic() - start) * 1000, 1)


def check(target):
    name, kind, addr = target
    m = {
        'sent': None,
        'received': None,
        'loss': None,
        'jitter': None,
        'min': None,
        'max': None,
        'rcode': None,
        'transport': None,
    }
    if kind == 'ping':
        # Three packets spaced 200ms; -W 1 bounds each missing reply.
        rc, out, elapsed = execute(['ping', '-n', '-c', '3', '-i', '0.2', '-W', '1', addr], 4.5)
        match = PING_RE.search(out)
        rtt = RTT_RE.search(out)
        loss = LOSS_RE.search(out)
        sent = int(match.group(1)) if match else 3
        received = int(match.group(2)) if match else 0
        m.update(
            sent=sent,
            received=received,
            loss=float(loss.group(1))
            if loss
            else (100 * (sent - received) / sent if sent else None),
            transport='icmp',
        )
        if rtt:
            m.update(min=float(rtt.group(1)), max=float(rtt.group(3)), jitter=float(rtt.group(4)))
        ok = received > 0
        # Ping median/average RTT is more useful than process wall-clock time.
        ms = round(float(rtt.group(2)), 1) if rtt else None
        detail = f'ICMP {received}/{sent} replies, loss {m["loss"]:.1f}%' if match else out[-240:]
        if rtt:
            detail += (
                f', min/avg/max/mdev {rtt.group(1)}/{rtt.group(2)}/{rtt.group(3)}/{rtt.group(4)} ms'
            )
        return (name, kind, addr, int(ok), ms, detail, m)
    if kind in ('dns', 'dns6', 'dnstcp'):
        cmd = [
            'dig',
            '@' + addr,
            'example.com',
            'A',
            '+time=2',
            '+tries=1',
            '+noall',
            '+comments',
            '+stats',
        ]
        if kind == 'dnstcp':
            cmd.append('+tcp')
        rc, out, elapsed = execute(cmd, 3.7)
        status = RCODE_RE.search(out)
        rcode = status.group(1) if status else None
        m.update(rcode=rcode, transport='tcp53' if kind == 'dnstcp' else 'udp53')
        # A valid DNS response (e.g. SERVFAIL) is reachable but is NOT a successful resolution.
        ok = rc == 0 and rcode == 'NOERROR' and 'Query time:' in out
        metric = re.search(r'Query time:\s*(\d+)\s*msec', out)
        ms = float(metric.group(1)) if metric and ok else None
        detail = f'DNS {rcode} via {m["transport"]}' if rcode else (out[-240:] or f'dig exit {rc}')
        return (name, kind, addr, int(ok), ms, detail, m)
    if kind == 'tcp':
        host, port = addr.rsplit(':', 1)
        began = time.monotonic()
        try:
            with socket.create_connection((host, int(port)), timeout=2):
                ms = round((time.monotonic() - began) * 1000, 1)
            m['transport'] = 'tcp443'
            return (name, kind, addr, 1, ms, 'TCP handshake successful', m)
        except OSError as exc:
            m['transport'] = 'tcp443'
            return (name, kind, addr, 0, None, f'TCP connect: {exc}', m)
    if kind == 'https':
        rc, out, elapsed = execute(
            [
                'curl',
                '-sS',
                '-o',
                '/dev/null',
                '--connect-timeout',
                '2',
                '--max-time',
                '4',
                '--write-out',
                '%{http_code} %{time_connect} %{time_appconnect} %{time_total}',
                f'https://{addr}/',
            ],
            5,
        )
        match = re.search(r'(\d{3})\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)', out)
        code = int(match.group(1)) if match else 0
        ok = rc == 0 and 200 <= code < 500
        m['transport'] = 'https443'
        detail = (
            f'HTTPS {code}; tcp={float(match.group(2)) * 1000:.1f}ms '
            f'tls={float(match.group(3)) * 1000:.1f}ms total={float(match.group(4)) * 1000:.1f}ms'
            if match
            else out[-240:]
        )
        return (
            name,
            kind,
            addr,
            int(ok),
            round(float(match.group(4)) * 1000, 1) if ok else None,
            detail,
            m,
        )
    return (name, kind, addr, 0, None, 'unknown probe type', m)


PROBE_ERRORS = {}


def safe_check(target):
    """Run one probe; a local error yields no row rather than a false ISP failure."""
    name = target[0]
    try:
        result = check(target)
        PROBE_ERRORS.pop(name, None)
        return result
    except Exception as exc:
        # Log a persistent error once, not every cycle.
        if PROBE_ERRORS.get(name) != repr(exc):
            PROBE_ERRORS[name] = repr(exc)
            print(f'Probe error ({name}), not recorded: {exc!r}', flush=True)
        return None


def monitor():
    count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(TARGETS)) as pool:
        while True:
            start = time.monotonic()
            ts = int(time.time())
            try:
                results = [r for r in pool.map(safe_check, TARGETS) if r is not None]
                with connect() as db:
                    db.executemany(
                        'INSERT OR REPLACE INTO probes VALUES (?,?,?,?,?,?,?)',
                        [(ts, *r[:6]) for r in results],
                    )
                    db.executemany(
                        'INSERT OR REPLACE INTO probe_metrics VALUES (?,?,?,?,?,?,?,?,?,?)',
                        [
                            (
                                ts,
                                r[0],
                                r[6]['sent'],
                                r[6]['received'],
                                r[6]['loss'],
                                r[6]['jitter'],
                                r[6]['min'],
                                r[6]['max'],
                                r[6]['rcode'],
                                r[6]['transport'],
                            )
                            for r in results
                        ],
                    )
                    count += 1
                    if count % 720 == 0:
                        cutoff = ts - 30 * 86400
                        db.execute('DELETE FROM probes WHERE ts < ?', (cutoff,))
                        db.execute('DELETE FROM probe_metrics WHERE ts < ?', (cutoff,))
            except sqlite3.Error as exc:
                print('DB error:', exc, flush=True)
            # The web server would outlive a dead collector, so systemd would never restart it.
            except Exception as exc:
                print('Collector error:', repr(exc), flush=True)
            time.sleep(max(0, INTERVAL - (time.monotonic() - start)))


def utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def fetch_window(ts, before, after):
    with connect() as db:
        db.row_factory = sqlite3.Row
        return [
            dict(x)
            for x in db.execute(
                'SELECT p.*,m.packets_sent,m.packets_received,m.loss_pct,m.jitter_ms,'
                'm.min_ms,m.max_ms,m.dns_rcode,m.transport FROM probes p '
                'LEFT JOIN probe_metrics m ON p.ts=m.ts AND p.name=m.name '
                'WHERE p.ts BETWEEN ? AND ? ORDER BY p.ts,p.name',
                (ts - before, ts + after),
            )
        ]


def classify(cycle, previous=None, next_cycle=None):
    if not cycle:
        return 'NO DATA', 'No measurements were recorded at this timestamp.'
    failures = [x for x in cycle if not x['ok']]
    if not failures:
        return 'HEALTHY', 'All recorded probes succeeded in this cycle.'
    dns = [x for x in cycle if x['kind'].startswith('dns')]
    external = [
        x
        for x in cycle
        if x['name']
        in ('cloudflare-ip', 'google-ip', 'https-cloudflare', 'https-google', 'tcp-cloudflare')
    ]
    external_ok = sum(x['ok'] for x in external)
    dns_ok = sum(x['ok'] for x in dns)
    if len(failures) == 1 and len(cycle) > 2:
        return (
            'ISOLATED',
            'One failed probe while other measurements succeeded; not a confirmed line outage.',
        )
    if external and external_ok == 0 and dns and dns_ok == 0:
        return (
            'POSSIBLE OUTAGE',
            'External IP, HTTPS and DNS probes all failed; '
            'confirm consecutive cycles before diagnosing line loss.',
        )
    if dns and dns_ok == 0 and external_ok > 0:
        return (
            'DNS DISRUPTION',
            'All recorded DNS probes failed while some non-DNS internet checks succeeded.',
        )
    if len(failures) >= 2:
        return (
            'DEGRADED',
            'Multiple probes failed, but the available evidence '
            'does not establish a complete outage.',
        )
    return 'MIXED', 'Some checks failed; inspect adjacent cycles and protocols.'


# Least to most severe; used to label incidents and pick a report's headline.
SEVERITY = ['ISOLATED', 'DEGRADED', 'DNS DISRUPTION', 'POSSIBLE OUTAGE']


def correlated_incidents(rows, max_gap=12):
    """Consecutive failing cycles, separated by at most 12s, form an incident.
    Historical timestamps are supported; a cycle is a set of rows with same ts.
    """
    cycles = collections.defaultdict(list)
    for r in rows:
        cycles[r['ts']].append(r)
    incidents = []
    current = None
    for ts, cycle in sorted(cycles.items()):
        fails = [r for r in cycle if not r['ok']]
        if not fails:
            if current:
                incidents.append(current)
                current = None
            continue
        label, _ = classify(cycle)
        if label not in SEVERITY:
            label = 'ISOLATED'
        if current and ts - current['last_ts'] <= max_gap:
            current['last_ts'] = ts
            current['cycles'] += 1
            current['failures'] += len(fails)
            current['names'].update(x['name'] for x in fails)
            current['worst_failed'] = max(current['worst_failed'], len(fails))
            current['classification'] = max(current['classification'], label, key=SEVERITY.index)
        else:
            if current:
                incidents.append(current)
            current = {
                'start_ts': ts,
                'last_ts': ts,
                'cycles': 1,
                'failures': len(fails),
                'names': set(x['name'] for x in fails),
                'worst_failed': len(fails),
                'classification': label,
            }
    if current:
        incidents.append(current)
    for inc in incidents:
        # Observed duration is between first and last failing cycles, not assumed downtime.
        inc['observed_span_seconds'] = inc['last_ts'] - inc['start_ts']
        if inc['classification'] == 'ISOLATED' and inc['cycles'] >= 2:
            inc['classification'] = 'DEGRADED'
        inc['names'] = sorted(inc['names'])
    return incidents


def assess_window(incidents, ts):
    """Headline for the whole window: the nearest cycle alone can miss an outage."""
    if not incidents:
        return 'HEALTHY: No failed probes among the recorded cycles in this window.'
    # Most severe first; ties go to the incident closest to the requested time.
    worst = max(
        incidents,
        key=lambda i: (
            SEVERITY.index(i['classification']),
            -max(i['start_ts'] - ts, ts - i['last_ts'], 0),
        ),
    )
    return (
        f'{worst["classification"]}: {utc(worst["start_ts"])} to {utc(worst["last_ts"])}, '
        f'{worst["cycles"]} failing cycle(s), up to {worst["worst_failed"]} probes failed at once. '
        f'Most severe of {len(incidents)} failure group(s) in this window.'
    )


def speed_test_lines(start, end):
    try:
        runs = speed_test.runs_between(start, end)
    except (sqlite3.Error, OSError) as exc:
        return [], [f'Speed-test history unavailable: {exc}']
    lines = []
    for run in runs:
        if run['started'] is None:
            lines.append(f'Result recorded {utc(run["finished"])} (start time not recorded)')
        else:
            lines.append(
                f'{utc(run["started"])} to '
                + (utc(run['finished']) if run['finished'] else 'unknown (running or interrupted)')
            )
    return runs, lines


def report(ts, before=90, after=60, selected=None):
    rows = fetch_window(ts, before, after)
    if not rows:
        return None
    cycles = collections.defaultdict(list)
    for r in rows:
        cycles[r['ts']].append(r)
    closest = min(cycles, key=lambda x: abs(x - ts))
    event = cycles[closest]
    label, observation = classify(event)
    failures = [r for r in event if not r['ok']]
    success = [r for r in event if r['ok']]
    incidents = correlated_incidents(rows)
    speed_runs, speed_lines = speed_test_lines(ts - before, ts + after)
    now = utc(int(time.time()))
    lines = [
        'INTERNET-HEALTHCHECK DIAGNOSTIC REPORT',
        f'Version: {VERSION} | Source: Raspberry Pi on ISP-router LAN',
        'Report time: ' + now,
        'Requested timestamp: ' + utc(ts),
        f'Closest recorded cycle: {utc(closest)} (offset {closest - ts:+d}s)',
        f'Window: {before}s before, {after}s after (UTC)',
        'Selection: ' + (selected or 'Manual timestamp investigation'),
        '',
        'AUTOMATED ASSESSMENT (heuristic, not a root-cause diagnosis)',
        assess_window(incidents, ts),
        f'Closest cycle: {label}: {observation}',
        *(
            ['NOTE: A speed test ran in or near this window. It can cause slow or failed probes.']
            if speed_runs
            else []
        ),
        f'Cycle: {len(success)} passed, {len(failures)} failed, {len(event)} recorded',
        'Failed probes: ' + (', '.join(x['name'] for x in failures) or 'none'),
        '',
        'SELECTED CYCLE DETAILS',
    ]
    for r in event:
        status = (
            f'OK {r["ms"]:.1f} ms'
            if r['ok'] and r['ms'] is not None
            else ('OK' if r['ok'] else 'FAILED')
        )
        extras = []
        if r['loss_pct'] is not None:
            extras.append(f'loss={r["loss_pct"]:.1f}%')
        if r['jitter_ms'] is not None:
            extras.append(f'mdev={r["jitter_ms"]:.1f}ms')
        if r['dns_rcode']:
            extras.append('rcode=' + r['dns_rcode'])
        lines.append(
            f'{r["name"]:20s} {r["target"]:26s} {status:16s} {" ".join(extras)} {r["detail"][:240]}'
        )
    lines.extend(['', 'CORRELATED FAILURE GROUPS (within requested window)'])
    if not incidents:
        lines.append('No failed probes in the selected window.')
    for inc in incidents:
        lines.append(
            f'{utc(inc["start_ts"])} to {utc(inc["last_ts"])} | {inc["classification"]} | '
            f'failing cycles {inc["cycles"]} | observed span {inc["observed_span_seconds"]}s | '
            f'failures {inc["failures"]} | probes: {", ".join(inc["names"])}'
        )
    lines.extend(
        ['', 'SPEED TESTS (overlapping requested window)', *(speed_lines or ['None recorded.'])]
    )
    lines.extend(
        [
            '',
            'FIVE-SECOND CYCLE SUMMARY',
            'Timestamp UTC | ' + ' | '.join(n for n, _, _ in TARGETS),
            'Legend: OK:ms, FAIL, — not recorded',
        ]
    )
    for t, cycle in sorted(cycles.items()):
        by = {r['name']: r for r in cycle}
        values = []
        for name, _, _ in TARGETS:
            r = by.get(name)
            values.append(
                '—'
                if r is None
                else (
                    'FAIL'
                    if not r['ok']
                    else ('OK:%.1f' % r['ms'] if r['ms'] is not None else 'OK')
                )
            )
        lines.append(utc(t)[:-4] + ' | ' + ' | '.join(values))
    all_failures = [r for r in rows if not r['ok']]
    lines.extend(['', f'RAW FAILURE DETAILS ({len(all_failures)})'])
    for r in all_failures:
        lines.append(f'[{utc(r["ts"])}] {r["name"]} ({r["target"]}): {r["detail"]}')
    if not all_failures:
        lines.append('None in window')
    lines.extend(
        [
            '',
            'LIMITATIONS',
            'Each ICMP check sends three pings (one in data recorded before v0.3).',
            'Ping loss and jitter are from small three-packet samples; '
            'they are not exact ISP loss rates.',
            'Collector probes run concurrently but not at exactly the same instant.',
            'TCP connect and HTTPS checks prove different layers; '
            'success does not guarantee every website works.',
            'Incident groups describe observed failures, '
            'not verified outage duration or root cause.',
            'DNS responses may be cached; a timeout does not identify where a packet was lost.',
            'Router and firewall events are not included. Compare UTC timestamps with their logs.',
            'No credentials, private keys or router configuration included.',
        ]
    )
    return '\n'.join(lines) + '\n'


def build_page():
    """Put the files in web/ into one page, listing only the probes configured here."""
    web = Path(__file__).with_name('web')

    def read(match):
        return (web / match[1]).read_text(encoding='utf-8')

    page = (web / 'page.html').read_text(encoding='utf-8')
    page = re.sub(
        r'<link rel="stylesheet" href="([\w.]+)">', lambda m: f'<style>\n{read(m)}</style>', page
    )
    page = re.sub(
        r'<script src="([\w.]+)"></script>', lambda m: f'<script>\n{read(m)}</script>', page
    )
    page = page.replace('__PROBE_NAMES__', json.dumps([n for n, _, _ in TARGETS]))
    return page.replace('__VERSION__', VERSION).encode()


PAGE = build_page()


def pct(values, percentile):
    if not values:
        return None
    ordered = sorted(values)
    i = (len(ordered) - 1) * percentile
    a = math.floor(i)
    b = math.ceil(i)
    return round(ordered[a] + (ordered[b] - ordered[a]) * (i - a), 1)


def analytics(rows):
    by = collections.defaultdict(list)
    for r in rows:
        by[r['name']].append(r)
    output = []
    for name, _, _ in TARGETS:
        rr = by.get(name, [])
        measurements = [x['ms'] for x in rr if x['ok'] and x['ms'] is not None]
        losses = [x['loss_pct'] for x in rr if x.get('loss_pct') is not None]
        rcodes = collections.Counter(x['dns_rcode'] for x in rr if x.get('dns_rcode'))
        output.append(
            dict(
                name=name,
                total=len(rr),
                success=sum(x['ok'] for x in rr),
                failures=sum(not x['ok'] for x in rr),
                p50=pct(measurements, 0.5),
                p95=pct(measurements, 0.95),
                mean_loss=round(statistics.mean(losses), 2) if losses else None,
                rcodes=', '.join(f'{k}:{v}' for k, v in sorted(rcodes.items())),
            )
        )
    return output


def latest_checks(db):
    # One index seek per probe; GROUP BY name would scan all 30 days.
    query = 'SELECT * FROM probes WHERE name=? ORDER BY ts DESC LIMIT 1'
    return [dict(row) for name in sorted(TARGET_NAMES) for row in db.execute(query, (name,))]


def host_allowed(header):
    """Block DNS rebinding: a hostile page can only reach us under its own domain name.

    IP addresses and this machine's names are safe; others need MONITOR_ALLOWED_HOSTS.
    """
    if header is None:
        return True  # Browsers always send Host.
    try:
        host = (urlsplit('//' + header.strip()).hostname or '').rstrip('.')
    except ValueError:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    own = socket.gethostname().lower()
    return host in {'localhost', own, own + '.local'} | ALLOWED_HOSTS


class Server(ThreadingHTTPServer):
    """Threaded server with a cap on simultaneous connections."""

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 30  # Drop idle or stalled connections.

    def parse_request(self):
        # Runs before every method, including the speed-test routes.
        if not super().parse_request():
            return False
        if not host_allowed(self.headers.get('Host')):
            self.send_error(403, 'Host not allowed; see MONITOR_ALLOWED_HOSTS')
            return False
        return True

    def do_POST(self):
        if not speed_test.handle(self, 'POST'):
            self.send_error(404)

    def do_GET(self):
        if speed_test.handle(self, 'GET'):
            return
        path = urlparse(self.path)
        params = parse_qs(path.query)
        try:
            if path.path == '/':
                payload = PAGE
                content = 'text/html; charset=utf-8'
            elif path.path == '/api/report':
                ts = int(params.get('ts', [''])[0])
                before = int(params.get('before', ['90'])[0])
                after = int(params.get('after', ['60'])[0])
                name = params.get('name', [''])[0]
                if (
                    abs(time.time() - ts) > 31 * 86400
                    or not (0 <= before <= 900 and 0 <= after <= 900)
                    or (name and name not in TARGET_NAMES)
                ):
                    self.send_error(400, 'Invalid report range')
                    return
                if name:
                    with connect() as db:
                        exists = db.execute(
                            'SELECT 1 FROM probes WHERE ts=? AND name=? AND ok=0', (ts, name)
                        ).fetchone()
                    if not exists:
                        self.send_error(404, 'Failure not found')
                        return
                result = report(ts, before, after, name)
                if result is None:
                    self.send_error(404, 'No monitoring data at selected time')
                    return
                payload = result.encode()
                content = 'text/plain; charset=utf-8'
            elif path.path == '/api/data':
                hours = max(1, min(24, int(params.get('hours', ['1'])[0])))
                since = int(time.time() - hours * 3600)
                with connect() as db:
                    db.row_factory = sqlite3.Row
                    latest = latest_checks(db)
                    step = max(5, hours * 3600 // 1100)
                    history = [
                        dict(x)
                        for x in db.execute(
                            'SELECT (ts / ?) * ? AS ts,name,MIN(ok) AS ok,AVG(ms) AS ms '
                            'FROM probes WHERE ts>=? GROUP BY (ts / ?),name ORDER BY ts',
                            (step, step, since, step),
                        )
                    ]
                    failures = [
                        dict(x)
                        for x in db.execute(
                            'SELECT ts,name,target FROM probes '
                            'WHERE ts>=? AND ok=0 ORDER BY ts DESC LIMIT 100',
                            (since,),
                        )
                    ]
                    recent = [
                        dict(x)
                        for x in db.execute(
                            'SELECT p.ts,p.name,p.kind,p.ok,p.ms,m.loss_pct,m.dns_rcode '
                            'FROM probes p LEFT JOIN probe_metrics m '
                            'ON p.ts=m.ts AND p.name=m.name WHERE p.ts>=? ORDER BY p.ts,p.name',
                            (since,),
                        )
                    ]
                incidents = correlated_incidents(recent)[-80:][::-1]
                payload = json.dumps(
                    dict(
                        version=VERSION,
                        now=time.time(),
                        step=step,
                        latest=latest,
                        history=history,
                        failures=failures,
                        incidents=incidents,
                        analytics=analytics(recent),
                    )
                ).encode()
                content = 'application/json'
            elif path.path == '/api/live':
                with connect() as db:
                    db.row_factory = sqlite3.Row
                    latest = latest_checks(db)
                payload = json.dumps({'now': time.time(), 'latest': latest}).encode()
                content = 'application/json'
            elif path.path == '/api/health':
                with connect() as db:
                    last = db.execute('SELECT MAX(ts) FROM probes').fetchone()[0]
                payload = json.dumps(
                    {
                        'version': VERSION,
                        'last_sample': last,
                        'current': bool(last and time.time() - last < 25),
                    }
                ).encode()
                content = 'application/json'
            else:
                self.send_error(404)
                return
        except (ValueError, OverflowError):
            self.send_error(400, 'Invalid request')
            return
        except sqlite3.Error as exc:
            print('DB error:', exc, flush=True)
            self.send_error(500, 'Database error')
            return
        self.send_response(200)
        self.send_header('Content-Type', content)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; frame-ancestors 'none'",
        )
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    initialize()
    for tool in ('ping', 'dig', 'curl'):
        if not shutil.which(tool):
            print(f'WARNING: {tool} is not installed; its probes will not be recorded', flush=True)
    threading.Thread(target=monitor, daemon=True, name='collector').start()
    server = Server(('0.0.0.0', PORT), Handler)
    print(f'internet-healthcheck v{VERSION} listening on :{PORT}; DB={DB}', flush=True)
    server.serve_forever()
