import contextlib
import http.client
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import internet_healthcheck as m
import speed_test as s

ROOT = Path(__file__).resolve().parent.parent


class HttpTests(unittest.TestCase):
    max_connections = 32

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        for target, name, value in (
            (m, 'DB', Path(tmp.name) / 'health.sqlite3'),
            (s, 'DB', Path(tmp.name) / 'speedtests.sqlite3'),
            (m, 'MAX_CONNECTIONS', self.max_connections),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        m.initialize()
        self.server = m.Server(('127.0.0.1', 0), m.Handler)
        threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True
        ).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method='GET', headers=None, body=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        with contextlib.closing(conn):
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()


class HostTests(HttpTests):
    def test_foreign_host_is_refused_everywhere(self):
        for path in ('/', '/api/data', '/speed/api'):
            self.assertEqual(self.request(path, headers={'Host': 'evil.example'})[0], 403, path)
        with mock.patch.object(s, 'run_test') as run:
            status = self.request(
                '/speed/api/run',
                'POST',
                {
                    'Host': 'evil.example',
                    'Origin': 'http://evil.example',
                    'Content-Type': 'application/json',
                },
                '{}',
            )[0]
        self.assertEqual(status, 403)
        run.assert_not_called()

    def test_same_origin_speed_test_still_starts(self):
        started = threading.Event()
        host = f'127.0.0.1:{self.server.server_port}'
        with (
            mock.patch.object(s, 'run_test', started.set),
            mock.patch.dict(s.STATE, running=False, last_started_monotonic=-1e12),
        ):
            status = self.request(
                '/speed/api/run',
                'POST',
                {'Origin': 'http://' + host, 'Content-Type': 'application/json'},
                '{}',
            )[0]
            self.assertTrue(started.wait(5))
        self.assertEqual(status, 202)

    def test_host_rules(self):
        with (
            mock.patch.object(m, 'ALLOWED_HOSTS', {'monitor.lan'}),
            mock.patch.object(m.socket, 'gethostname', return_value='MyPi'),
        ):
            for host in (
                None,
                '192.0.2.5:8080',
                '[2001:db8::1]:8080',
                'localhost',
                'mypi:8080',
                'MYPI.local',
                'monitor.lan',
            ):
                self.assertTrue(m.host_allowed(host), host)
            for host in ('', 'evil.example', '192.0.2.5.evil.example', 'mypi.evil.example', '[bad'):
                self.assertFalse(m.host_allowed(host), host)


class ResponseTests(HttpTests):
    def test_page_cannot_be_framed(self):
        status, headers, body = self.request('/')
        self.assertEqual(status, 200)
        self.assertEqual(body.count(b'id="isp-speed"'), 1)
        self.assertEqual(headers['X-Frame-Options'], 'DENY')
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])

    def test_policy_allows_the_inline_scripts(self):
        # Browsers ignore 'unsafe-inline' if a hash or nonce is added, which blanks the page.
        policy = self.request('/')[1]['Content-Security-Policy']
        self.assertIn("script-src 'unsafe-inline';", policy)
        self.assertNotRegex(policy, 'sha256-|nonce-')

    def test_unknown_post_is_404(self):
        self.assertEqual(self.request('/api/data', 'POST')[0], 404)

    def test_bad_input_is_400(self):
        for path in (
            '/api/data?hours=x',
            '/api/data?hours=%E4%BD%A0',
            '/api/report?ts=',
            '/api/report?ts=' + '9' * 400,
        ):
            self.assertEqual(self.request(path)[0], 400, path)

    def test_database_error_is_500(self):
        with (
            mock.patch.object(m, 'connect', side_effect=sqlite3.OperationalError('locked')),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(self.request('/api/data')[0], 500)

    def test_live_speed_status_leaves_out_the_history(self):
        status, _, body = self.request('/speed/api/live')
        self.assertEqual((status, list(json.loads(body))), (200, ['status']))

    def test_live_endpoint_returns_the_latest_result_of_each_check(self):
        with m.connect() as db:
            for ts, value in ((1000, 5.0), (1005, 7.0)):
                db.execute(
                    "INSERT INTO probes VALUES(?,?,'ping',?,1,?,'ok')",
                    (ts, 'gateway', '192.0.2.1', value),
                )
        status, _, body = self.request('/api/live')
        latest = [row for row in json.loads(body)['latest'] if row['name'] == 'gateway']
        self.assertEqual((status, [row['ms'] for row in latest]), (200, [7.0]))

    def test_clock_is_sent_so_browsers_need_not_match_it(self):
        with mock.patch.object(m.time, 'time', return_value=1_700_000_000.5):
            self.assertEqual(json.loads(self.request('/api/data')[2])['now'], 1_700_000_000.5)
            status = json.loads(self.request('/speed/api')[2])['status']
        self.assertEqual(status['now'], 1_700_000_000.5)

    def test_graph_step_matches_range(self):
        for hours, step in ((1, 5), (24, 78)):
            self.assertEqual(json.loads(self.request(f'/api/data?hours={hours}')[2])['step'], step)

    def test_removed_and_private_paths_are_404(self):
        for path in (
            '/speed/widget',
            '/speed/../config.env',
            '/config.env',
            '/internet_healthcheck.py',
            '/web/main.js',
        ):
            self.assertEqual(self.request(path)[0], 404, path)


class ConnectionTests(HttpTests):
    max_connections = 2

    def stall(self):
        conn = socket.create_connection(('127.0.0.1', self.server.server_port), timeout=10)
        self.addCleanup(conn.close)
        conn.sendall(b'GET / HTTP/1.0\r\n')
        return conn

    def test_stalled_connection_is_closed(self):
        with mock.patch.object(m.Handler, 'timeout', 0.3):
            self.assertEqual(self.stall().recv(1), b'')

    def test_connection_limit_and_recovery(self):
        with mock.patch.object(m.Handler, 'timeout', 1):
            held = [self.stall(), self.stall()]
            with self.assertRaises((ConnectionError, http.client.HTTPException)):
                self.request('/api/health')
            for conn in held:
                self.assertEqual(conn.recv(1), b'')
        # Slots are released just after each connection closes.
        for _ in range(2):
            self.assertTrue(self.server.slots.acquire(timeout=5))
        for _ in range(2):
            self.server.slots.release()
        self.assertEqual(self.request('/api/health')[0], 200)


class SpeedDatabasePathTests(unittest.TestCase):
    def test_follows_monitor_db(self):
        env = dict(
            os.environ, MONITOR_DB=str(Path('data') / 'health.sqlite3'), PYTHONDONTWRITEBYTECODE='1'
        )
        out = subprocess.run(
            [sys.executable, '-c', 'import speed_test as s; print(s.DB)'],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        self.assertEqual(Path(out), Path('data') / 'speedtests.sqlite3')


if __name__ == '__main__':
    unittest.main()
