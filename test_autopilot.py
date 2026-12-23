import os, sys, tempfile, time, unittest
from pathlib import Path

os.environ.setdefault('CLIP_DATA', tempfile.mkdtemp(prefix='pc-autopilot-'))
ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]
import studio, autopilot
from fastapi.testclient import TestClient

ORIGIN = {'Origin': 'http://127.0.0.1:8766'}


class AutopilotTests(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(studio.DATA, (ROOT / 'data').resolve())
        with studio.db() as c:
            for t in ('sessions', 'batches', 'batch_chunks', 'autopilot_windows'):
                c.execute(f'DELETE FROM {t}')

    def add_session(self, sid, vod=0, status='recording'):
        with studio.db() as c:
            c.execute('INSERT INTO sessions(id,url,created,status,note,vod) VALUES(?,?,?,?,?,?)',
                      (sid, 'https://www.youtube.com/watch?v=x', time.time(), status, '', vod))

    def test_live_recording_gets_a_two_hour_window_and_vod_does_not(self):
        self.add_session('a' * 32); self.add_session('b' * 32, vod=1); self.add_session('c' * 32, status='stopped')
        autopilot.open_windows(autopilot.settings())
        with studio.db() as c:
            rows = [dict(r) for r in c.execute("SELECT session_id,target_seconds FROM batches WHERE status='collecting'")]
            wins = c.execute("SELECT count(*) FROM autopilot_windows WHERE status='collecting'").fetchone()[0]
        self.assertEqual(rows, [{'session_id': 'a' * 32, 'target_seconds': 7200.0}])
        self.assertEqual(wins, 1)
        autopilot.open_windows(autopilot.settings())       # no second window while one collects
        with studio.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM batches').fetchone()[0], 1)

    def test_finished_windows_lose_raw_footage_after_keep_hours(self):
        self.add_session('a' * 32)
        bid = studio.create_batch('a' * 32, 120)
        (studio.batch_dir(bid) / 'a000_000000.ts').write_bytes(b'x')
        with studio.db() as c:
            c.execute("INSERT INTO autopilot_windows(batch_id,session_id,created,status,updated) VALUES(?,?,?,'published',?)",
                      (bid, 'a' * 32, time.time(), time.time() - 25 * 3600))
        autopilot.expire(autopilot.settings())
        self.assertFalse(studio.batch_dir(bid).exists())
        with studio.db() as c:
            self.assertEqual(c.execute('SELECT raw_deleted FROM autopilot_windows WHERE batch_id=?', (bid,)).fetchone()[0], 1)
            self.assertIsNone(c.execute('SELECT 1 FROM batches WHERE id=?', (bid,)).fetchone())

    def test_api_toggles_and_routes(self):
        app = TestClient(studio.app, base_url=ORIGIN['Origin'])
        d = app.get('/api/autopilot').json()
        self.assertFalse(d['settings']['enabled'])   # off until the user enables it
        self.assertEqual({r['label'] for r in d['settings']['routes']['game']}, set())
        self.assertEqual({r['label'] for r in d['settings']['routes']['other']}, set())
        self.assertFalse(app.put('/api/autopilot', json={'enabled': False}, headers=ORIGIN).json()['settings']['enabled'])
        self.assertEqual(app.put('/api/autopilot', json={'window_minutes': 5}, headers=ORIGIN).status_code, 422)
        app.put('/api/autopilot', json={'enabled': True}, headers=ORIGIN)

    def test_window_without_a_batch_is_closed(self):
        with studio.db() as c:
            c.execute("INSERT INTO autopilot_windows(batch_id,session_id,created,status,updated) VALUES('gone','s',1,'collecting',1)")
        autopilot.close_orphans()
        with studio.db() as c: self.assertEqual(c.execute("SELECT status FROM autopilot_windows WHERE batch_id='gone'").fetchone()[0], 'empty')

    def test_sentence_span_choice(self):
        import autopilot_run as R
        words, t = [], 0.0
        for k in range(160):
            w = f'palabra{k}' + ('.' if k % 8 == 7 else '')
            words.append({'w': w, 's': t, 'e': t + 0.4}); t += 0.5
        a, b, quote, _ = R.choose(words, 40.0)
        self.assertTrue(R.LO - 0.5 <= b - a <= R.HI + 0.6)     # 30-45 s after x1.17
        self.assertTrue(quote.endswith('.'))
        self.assertLessEqual(a, 39.0)
        self.assertIsNone(R.choose(words[:5], 1.0))

    def test_kind_routing(self):
        import autopilot_run as R
        self.assertEqual(R.kind_of({'title': '🔴GTA 6 | DIA 6 MODO HISTORIA', 'channel': 'Gamer'}), 'game')
        self.assertEqual(R.kind_of({'title': 'Entrevista en vivo: debate de la semana', 'channel': 'Radio Show'}), 'other')


if __name__ == '__main__':
    unittest.main()
