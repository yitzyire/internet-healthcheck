"""On-demand Ookla speed test: runs it, stores the history and serves /speed/ routes."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlsplit

import settings

# Kept beside the monitoring database.
DB = settings.DB.with_name('speedtests.sqlite3')
LOCK = threading.Lock()
COOLDOWN = 300
TEST_TIMEOUT = 180
STATE = {
    'running': False,
    'started': None,
    'error': None,
    'last_started_monotonic': -1e12,
    'phase': 'idle',
    'live_mbps': None,
    'progress': None,
    'ping_live_ms': None,
}


def db_conn():
    c = sqlite3.connect(DB, timeout=8)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA busy_timeout=8000')
    c.execute("""CREATE TABLE IF NOT EXISTS speed_tests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        download_mbps REAL NOT NULL,
        upload_mbps REAL NOT NULL,
        ping_ms REAL,
        jitter_ms REAL,
        loss_pct REAL,
        server_name TEXT,
        server_location TEXT
    )""")
    # Every run, including failed ones, so reports can flag their effect on probes.
    c.execute(
        'CREATE TABLE IF NOT EXISTS speed_runs (started INTEGER PRIMARY KEY, finished INTEGER)'
    )
    return c


def record_run(started, finished=None):
    try:
        with db_conn() as c:
            c.execute('INSERT OR REPLACE INTO speed_runs VALUES (?,?)', (started, finished))
    except sqlite3.Error as exc:
        print('Speed-test run not recorded:', exc, flush=True)


def runs_between(start, end):
    """Runs overlapping a Unix time range. Older results only have an end time."""
    with db_conn() as c:
        runs = [
            dict(x)
            for x in c.execute(
                'SELECT started, finished FROM speed_runs '
                'WHERE started<=? AND COALESCE(finished, started+?)>=?',
                (end, TEST_TIMEOUT, start),
            )
        ]
        # A run may finish just after the window, hence the extra minute.
        old = [
            dict(x)
            for x in c.execute(
                """SELECT NULL AS started, ts AS finished FROM
                 (SELECT CAST(strftime('%s', timestamp) AS INTEGER) AS ts FROM speed_tests)
               WHERE ts BETWEEN ? AND ? AND NOT EXISTS
                 (SELECT 1 FROM speed_runs r WHERE ts
                    BETWEEN r.started-5 AND COALESCE(r.finished, r.started+?)+5)""",
                (start, end + 60, TEST_TIMEOUT),
            )
        ]
    return sorted(runs + old, key=lambda r: r['started'] or r['finished'])


def history():
    with db_conn() as c:
        return [dict(x) for x in c.execute('SELECT * FROM speed_tests ORDER BY id DESC LIMIT 2000')]


def run_test():
    # Ookla JSONL sends actual sampled throughput as the Pi transfers data.
    # The final record still feeds the existing SQLite history table.
    error = None
    proc = None
    watchdog = None
    timed_out = threading.Event()
    run_started = int(time.time())
    record_run(run_started)
    try:
        cmd = [
            '/usr/bin/speedtest',
            '--accept-license',
            '--accept-gdpr',
            '--format=jsonl',
            '--progress=yes',
            '--progress-update-interval=500',
        ]
        with LOCK:
            STATE.update(phase='connecting', live_mbps=None, progress=None, ping_live_ms=None)
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1
        )

        # readline() blocks while Ookla is silent, so the limit needs its own timer.
        def expire():
            timed_out.set()
            proc.kill()

        watchdog = threading.Timer(TEST_TIMEOUT, expire)
        watchdog.daemon = True
        watchdog.start()
        final = None
        for line in iter(proc.stdout.readline, ''):
            try:
                event = json.loads(line)
            except (ValueError, TypeError):
                continue
            kind = event.get('type')
            if kind == 'result':
                final = event
                continue
            if kind not in ('testStart', 'ping', 'download', 'upload'):
                continue
            values = event.get(kind) or {}
            if not isinstance(values, dict):
                values = {}
            update = {'phase': 'connecting' if kind == 'testStart' else kind}
            if kind in ('download', 'upload'):
                try:
                    update['live_mbps'] = round(float(values['bandwidth']) * 8 / 1_000_000, 2)
                except (ValueError, TypeError, KeyError):
                    pass
                try:
                    update['progress'] = max(0.0, min(1.0, float(values['progress'])))
                except (ValueError, TypeError, KeyError):
                    pass
            if kind == 'ping':
                try:
                    update['ping_live_ms'] = round(float(values['latency']), 3)
                except (ValueError, TypeError, KeyError):
                    pass
            with LOCK:
                STATE.update(update)
        try:
            _, stderr = proc.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, stderr = proc.communicate()
        if timed_out.is_set():
            raise TimeoutError(f'Ookla speed test exceeded {TEST_TIMEOUT} seconds')
        if proc.returncode:
            raise RuntimeError((stderr or 'Speedtest exited unsuccessfully').strip()[:400])
        if final is None:
            raise RuntimeError('Ookla did not return a final JSONL result')
        result = final
        download = round(float(result['download']['bandwidth']) * 8 / 1_000_000, 2)
        upload = round(float(result['upload']['bandwidth']) * 8 / 1_000_000, 2)
        ping = result.get('ping') or {}
        server = result.get('server') or {}
        stamp = (result.get('timestamp') or dt.datetime.now(dt.timezone.utc).isoformat()).replace(
            'Z', '+00:00'
        )
        with db_conn() as c:
            c.execute(
                """INSERT INTO speed_tests
                (timestamp,download_mbps,upload_mbps,ping_ms,jitter_ms,loss_pct,
                 server_name,server_location)
                VALUES (?,?,?,?,?,?,?,?)""",
                (
                    stamp,
                    download,
                    upload,
                    ping.get('latency'),
                    ping.get('jitter'),
                    result.get('packetLoss'),
                    server.get('name'),
                    server.get('location'),
                ),
            )
    except Exception as exc:
        error = str(exc)[:400]
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        record_run(run_started, int(time.time()))
        with LOCK:
            STATE.update(
                error=error,
                running=False,
                phase='error' if error else 'complete',
                live_mbps=None,
                progress=None,
            )


def respond(handler, status, body, mime='application/json; charset=utf-8'):
    if isinstance(body, (dict, list)):
        body = json.dumps(body, allow_nan=False).encode('utf-8')
    elif isinstance(body, str):
        body = body.encode('utf-8')
    handler.send_response(status)
    handler.send_header('Content-Type', mime)
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def handle(handler, method):
    """Answer a /speed/ request. Returns False for any other path."""
    path = urlsplit(handler.path).path
    if not path.startswith('/speed/'):
        return False
    if method == 'GET':
        if path in ('/speed/api', '/speed/api/live'):
            with LOCK:
                state = {
                    'running': STATE['running'],
                    'now': time.time(),
                    'started': STATE['started'],
                    'error': STATE['error'],
                    'cooldown_remaining': max(
                        0, round(COOLDOWN - (time.monotonic() - STATE['last_started_monotonic']))
                    ),
                    'phase': STATE['phase'],
                    'live_mbps': STATE['live_mbps'],
                    'progress': STATE['progress'],
                    'ping_live_ms': STATE['ping_live_ms'],
                }
            # Polled twice a second during a test, so it leaves out the history.
            if path == '/speed/api/live':
                return respond(handler, 200, {'status': state}) or True
            try:
                return respond(handler, 200, {'status': state, 'results': history()}) or True
            except Exception as exc:
                return respond(handler, 500, {'error': str(exc)[:160]}) or True
        return respond(handler, 404, {'error': 'Not found'}) or True
    if method == 'POST':
        if path != '/speed/api/run':
            return respond(handler, 404, {'error': 'Not found'}) or True
        # Restrict browser initiation to the same origin (no CORS).
        origin = handler.headers.get('Origin')
        host = handler.headers.get('Host', '')
        if not origin or origin not in ('http://' + host, 'https://' + host):
            return respond(handler, 403, {'error': 'Same-origin request required'}) or True
        if (
            handler.headers.get('Content-Type', '').split(';')[0].strip().lower()
            != 'application/json'
        ):
            return respond(handler, 415, {'error': 'Expected application/json'}) or True
        try:
            content_length = int(handler.headers.get('Content-Length', '0'))
        except ValueError:
            content_length = 1_000_000
        if content_length < 0 or content_length > 128:
            return respond(handler, 413, {'error': 'Request too large'}) or True
        if content_length:
            handler.rfile.read(content_length)
        with LOCK:
            if STATE['running']:
                return respond(handler, 409, {'error': 'A test is already running'}) or True
            rem = COOLDOWN - (time.monotonic() - STATE['last_started_monotonic'])
            if rem > 0:
                return respond(handler, 429, {'error': f'Wait {round(rem)} seconds'}) or True
            STATE['running'] = True
            STATE['phase'] = 'connecting'
            STATE['live_mbps'] = None
            STATE['progress'] = None
            STATE['ping_live_ms'] = None
            STATE['started'] = dt.datetime.now(dt.timezone.utc).isoformat()
            STATE['error'] = None
            STATE['last_started_monotonic'] = time.monotonic()
        threading.Thread(target=run_test, daemon=True).start()
        return respond(handler, 202, {'started': True}) or True
    return False
