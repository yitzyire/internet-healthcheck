import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import internet_healthcheck as m
import settings
import speed_test as s

ALL = {n for n, _, _ in m.TARGETS}
ISP_DNS = {n for n in ALL if n.startswith('isp-dns')}
ALL_DNS = {n for n, kind, _ in m.TARGETS if kind.startswith('dns')}


def cycle(ts, failed=()):
    return [
        dict(
            ts=ts,
            name=n,
            kind=k,
            target=a,
            ok=int(n not in failed),
            ms=None if n in failed else 10.0,
            detail='x',
        )
        for n, k, a in m.TARGETS
    ]


class TempDatabase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patcher = mock.patch.object(m, 'DB', self.tmp / 'health.sqlite3')
        patcher.start()
        self.addCleanup(patcher.stop)
        speed = mock.patch.object(s, 'DB', self.tmp / 'speedtests.sqlite3')
        speed.start()
        self.addCleanup(speed.stop)
        m.initialize()

    def store(self, rows):
        with contextlib.closing(m.connect()) as db, db:
            db.executemany(
                'INSERT INTO probes VALUES (:ts,:name,:kind,:target,:ok,:ms,:detail)', rows
            )

    def count(self):
        with contextlib.closing(m.connect()) as db:
            return db.execute('SELECT COUNT(*) FROM probes').fetchone()[0]


class IncidentLabelTests(unittest.TestCase):
    def label(self, *failed_sets):
        rows = [r for i, f in enumerate(failed_sets) for r in cycle(100 + i * 5, f)]
        incidents = m.correlated_incidents(rows)
        self.assertEqual(len(incidents), 1)
        return incidents[0]['classification']

    def test_isp_dns_failure_alone_is_not_an_outage(self):
        self.assertEqual(self.label(ISP_DNS, ISP_DNS), 'DEGRADED')

    def test_single_total_failure_is_a_possible_outage(self):
        self.assertEqual(self.label(ALL), 'POSSIBLE OUTAGE')

    def test_worst_cycle_sets_the_label(self):
        self.assertEqual(self.label({'google-ip'}, ALL, {'google-ip'}), 'POSSIBLE OUTAGE')

    def test_all_dns_failing_is_dns_disruption(self):
        self.assertEqual(self.label(ALL_DNS), 'DNS DISRUPTION')

    def test_single_probe_failures(self):
        self.assertEqual(self.label({'google-ip'}), 'ISOLATED')
        self.assertEqual(self.label({'google-ip'}, {'google-ip'}), 'DEGRADED')


class ReportHeadlineTests(TempDatabase):
    def headline(self, text):
        lines = text.splitlines()
        i = next(i for i, line in enumerate(lines) if line.startswith('AUTOMATED ASSESSMENT'))
        return lines[i + 1], lines[i + 2]

    def test_outage_near_requested_time_is_the_headline(self):
        base = int(time.time()) - 1000
        self.store([r for i in range(40) for r in cycle(base + i * 5, ALL if 10 <= i < 16 else ())])
        window, closest = self.headline(m.report(base + 100, 300, 300))
        self.assertTrue(window.startswith('POSSIBLE OUTAGE:'), window)
        self.assertTrue(closest.startswith('Closest cycle: HEALTHY'), closest)

    def test_clean_window_is_healthy(self):
        base = int(time.time()) - 1000
        self.store([r for i in range(5) for r in cycle(base + i * 5)])
        self.assertTrue(self.headline(m.report(base, 300, 300))[0].startswith('HEALTHY:'))


class SpeedTestInReportTests(TempDatabase):
    def setUp(self):
        super().setUp()
        self.base = int(time.time()) - 1000
        self.store([r for i in range(5) for r in cycle(self.base + i * 5)])

    def report(self):
        return m.report(self.base, 60, 60)

    def test_overlapping_run_is_noted(self):
        s.record_run(self.base - 80, self.base - 50)
        text = self.report()
        self.assertIn('NOTE: A speed test ran', text)
        self.assertIn(m.utc(self.base - 80), text)

    def test_distant_run_is_not_noted(self):
        s.record_run(self.base - 500, self.base - 470)
        self.assertNotIn('NOTE: A speed test ran', self.report())

    def test_result_from_before_runs_were_recorded_is_noted(self):
        stamp = m.dt.datetime.fromtimestamp(self.base, m.dt.timezone.utc).isoformat()
        with contextlib.closing(s.db_conn()) as db, db:
            db.execute(
                'INSERT INTO speed_tests (timestamp,download_mbps,upload_mbps) VALUES (?,1,1)',
                (stamp,),
            )
        self.assertIn('start time not recorded', self.report())
        s.record_run(self.base - 30, self.base + 1)
        self.assertNotIn('start time not recorded', self.report())


class CollectorTests(TempDatabase):
    def run_two_cycles(self, **patches):
        """Run monitor() until its second sleep; any earlier exit is a failure."""

        class Stop(BaseException):
            pass

        clock = mock.Mock(wraps=time)
        clock.time.side_effect = [1000, 1005]
        clock.sleep.side_effect = [None, Stop]
        with (
            mock.patch.multiple(m, time=clock, **patches),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(Stop):
                m.monitor()

    def test_broken_probe_does_not_stop_others_or_count_as_failure(self):
        def check(target):
            if target[0] == 'gateway':
                raise UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'bad')
            blank = dict.fromkeys(
                ('sent', 'received', 'loss', 'jitter', 'min', 'max', 'rcode', 'transport')
            )
            return (*target, 1, 1.0, 'x', blank)

        self.run_two_cycles(check=check)
        self.assertEqual(self.count(), 2 * (len(m.TARGETS) - 1))

    def test_unexpected_cycle_error_does_not_stop_collector(self):
        self.run_two_cycles(check=lambda target: ('malformed',))

    def test_missing_tool_is_not_recorded_as_a_failure(self):
        out = io.StringIO()
        with (
            mock.patch.object(m.subprocess, 'run', side_effect=FileNotFoundError('dig')),
            contextlib.redirect_stdout(out),
        ):
            for _ in range(3):
                self.assertIsNone(m.safe_check(('google-dns', 'dns', '8.8.8.8')))
        self.assertEqual(out.getvalue().count('Probe error'), 1)

    def test_probe_timeout_is_still_a_failure(self):
        with mock.patch.object(
            m.subprocess, 'run', side_effect=subprocess.TimeoutExpired('dig', 3)
        ):
            self.assertEqual(m.safe_check(('google-dns', 'dns', '8.8.8.8'))[3], 0)

    def test_undecodable_command_output_is_tolerated(self):
        rc, out, _ = m.execute(
            [sys.executable, '-c', r"import sys; sys.stdout.buffer.write(b'ok \xff\x81')"], 20
        )
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith('ok'))


class ConfigTests(unittest.TestCase):
    def test_file_values_load_but_environment_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.env'
            path.write_text(
                '# note\nMONITOR_TEST_A=file\nMONITOR_TEST_B = a, b\n#MONITOR_TEST_C=x\n',
                encoding='utf-8',
            )
            with mock.patch.dict(os.environ, MONITOR_TEST_A='env'):
                settings.load_config(path)
                self.assertEqual(os.environ['MONITOR_TEST_A'], 'env')
                self.assertEqual(settings.address_list('MONITOR_TEST_B'), ['a', 'b'])
                self.assertNotIn('MONITOR_TEST_C', os.environ)
                self.assertEqual(settings.address_list('MONITOR_TEST_C'), [])

    def test_page_lists_configured_probes(self):
        self.assertNotRegex(m.PAGE, rb'__[A-Z_]+__')
        self.assertNotRegex(m.PAGE, rb'<script src|<link rel=.stylesheet')
        self.assertIn(b'v' + m.VERSION.encode(), m.PAGE)
        self.assertIn(json.dumps([n for n, _, _ in m.TARGETS]).encode(), m.PAGE)


class LatestChecksTests(TempDatabase):
    def test_latest_row_per_probe_without_full_scan(self):
        now = int(time.time())
        self.store(cycle(now - 10) + cycle(now - 5, {'gateway'}))
        statements = []
        real = m.connect

        def traced():
            db = real()
            db.set_trace_callback(statements.append)
            return db

        handler = m.Handler.__new__(m.Handler)
        handler.path, handler.wfile = '/api/data?hours=1', io.BytesIO()
        handler.request_version, handler.requestline = 'HTTP/1.0', ''
        with mock.patch.object(m, 'connect', traced):
            handler.do_GET()
        latest = json.loads(handler.wfile.getvalue().split(b'\r\n\r\n', 1)[1])['latest']
        self.assertEqual([r['name'] for r in latest], sorted(ALL))
        self.assertEqual({r['ts'] for r in latest}, {now - 5})
        self.assertEqual([r['name'] for r in latest if not r['ok']], ['gateway'])
        with contextlib.closing(real()) as db:
            for sql in statements:
                if sql.startswith('SELECT'):
                    plan = ' '.join(r[3] for r in db.execute('EXPLAIN QUERY PLAN ' + sql))
                    self.assertNotRegex(plan, r'SCAN (probes|p)\b', sql)


class SpeedTestTimeoutTests(unittest.TestCase):
    def run_with(self, code, timeout):
        real = subprocess.Popen
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        started = []

        def popen(cmd, **kwargs):
            started.append(real([sys.executable, '-c', code], **kwargs))
            return started[0]

        def cleanup():
            started[0].kill()
            started[0].wait()
            started[0].stdout.close()
            started[0].stderr.close()

        with (
            mock.patch.object(s, 'TEST_TIMEOUT', timeout, create=True),
            mock.patch.object(s, 'DB', Path(tmp.name) / 'speed.sqlite3'),
            mock.patch.dict(s.STATE, running=True),
            mock.patch.object(s.subprocess, 'Popen', popen),
        ):
            worker = threading.Thread(target=s.run_test, daemon=True)
            worker.start()
            worker.join(10)
            finished = not worker.is_alive()
            state = dict(s.STATE)
            cleanup()
            worker.join(10)
            return finished, state, s.history()

    def test_silent_speedtest_is_killed(self):
        finished, state, _ = self.run_with('import time; time.sleep(60)', 0.5)
        self.assertTrue(finished, 'run_test still blocked on a silent process')
        self.assertFalse(state['running'])
        self.assertIn('exceeded', state['error'])

    def test_successful_speedtest_is_saved(self):
        result = json.dumps(
            {
                'type': 'result',
                'download': {'bandwidth': 12500000},
                'upload': {'bandwidth': 1250000},
                'ping': {'latency': 9.5},
            }
        )
        finished, state, rows = self.run_with(f'print({result!r})', 60)
        self.assertTrue(finished)
        self.assertIsNone(state['error'])
        self.assertEqual([(r['download_mbps'], r['upload_mbps']) for r in rows], [(100.0, 10.0)])


if __name__ == '__main__':
    unittest.main()
