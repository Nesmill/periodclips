import json, os, sqlite3, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('CLIP_DATA', tempfile.mkdtemp(prefix='clip-tests-', dir=tempfile.gettempdir()))
import studio, relocate
from fastapi.testclient import TestClient

H = {'Origin': 'http://127.0.0.1:8766'}
SCRATCH = Path(tempfile.gettempdir())


def fake_install():
    """A DATA folder in the default layout: database + every kind of video data."""
    data = Path(tempfile.mkdtemp(prefix='pc data ', dir=SCRATCH))
    db = sqlite3.connect(data/'auto.sqlite3')
    db.execute('CREATE TABLE moments(id TEXT PRIMARY KEY, path TEXT)')
    for cid in ('a'*32, 'b'*32):
        for suffix, body in (('.mp4', b'video-'+cid.encode()), ('.jpg', b'j'), ('.json', b'{}')):
            p = data/'auto_clips'/(cid+suffix); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(body)
        db.execute('INSERT INTO moments VALUES(?,?)', (cid, f'auto_clips/{cid}.mp4'))
    db.commit(); db.close()
    for rel in ('batches/'+'c'*32+'/a000_000001.ts', 'batches/'+'c'*32+'/TRANSCRIPT.md', 'review/'+'d'*32+'.mp4',
                'live/'+'e'*32+'/a001_000003.ts', 'draft_sources/'+'a'*32+'.mp4'):
        p = data/rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b'x'*100)
    (data/'settings.json').write_text(json.dumps({'last_url': 'https://www.twitch.tv/x'}), encoding='utf-8')
    return data


def paths(data):
    db = sqlite3.connect(data/'auto.sqlite3'); rows = dict(db.execute('SELECT id,path FROM moments')); db.close(); return rows


class RelocateTests(unittest.TestCase):
    def test_move_everything_and_back(self):
        data = fake_install(); target = Path(tempfile.mkdtemp(prefix='Videos PeriodClips ', dir=SCRATCH))/'sub'
        r = relocate.run({'data': str(data), 'from': str(data), 'to': str(target), 'move': True, 'previous': []}, log=lambda m: None)
        self.assertTrue(r['ok'], r['failed'])
        for sub in relocate.SUBDIRS: self.assertFalse((data/sub).exists(), sub)
        self.assertTrue((target/'batches'/('c'*32)/'TRANSCRIPT.md').is_file())
        self.assertTrue((target/'live'/('e'*32)/'a001_000003.ts').is_file())
        for cid, p in paths(data).items():
            self.assertEqual(Path(p), (target/'auto_clips'/f'{cid}.mp4').resolve())
            self.assertEqual((data/p).read_bytes(), b'video-'+cid.encode())
        s = json.loads((data/'settings.json').read_text(encoding='utf-8'))
        self.assertEqual(Path(s['media_dir']), target.resolve()); self.assertNotIn('media_previous', s)
        self.assertEqual(s['last_url'], 'https://www.twitch.tv/x')   # other settings kept
        self.assertTrue((data/'auto.sqlite3').is_file())                 # database stays
        # And back to the default folder: relative paths again, setting removed.
        relocate.run({'data': str(data), 'from': str(target), 'to': str(data), 'move': True, 'previous': []}, log=lambda m: None)
        self.assertEqual(sorted(paths(data).values()), [f'auto_clips/{"a"*32}.mp4', f'auto_clips/{"b"*32}.mp4'])
        self.assertNotIn('media_dir', json.loads((data/'settings.json').read_text(encoding='utf-8')))

    def test_leave_behind_moves_only_live_buffers(self):
        data = fake_install(); target = Path(tempfile.mkdtemp(prefix='nuevo ', dir=SCRATCH))
        relocate.run({'data': str(data), 'from': str(data), 'to': str(target), 'move': False, 'previous': []}, log=lambda m: None)
        self.assertTrue((target/'live'/('e'*32)/'a001_000003.ts').is_file())
        self.assertTrue((data/'batches'/('c'*32)/'TRANSCRIPT.md').is_file())
        self.assertTrue((data/'review'/('d'*32+'.mp4')).is_file())
        self.assertEqual(sorted(paths(data).values())[0], f'auto_clips/{"a"*32}.mp4')
        s = json.loads((data/'settings.json').read_text(encoding='utf-8'))
        self.assertEqual([Path(p) for p in s['media_previous']], [data])
        # Moving again later consolidates the left-behind folder too.
        final = Path(tempfile.mkdtemp(prefix='final ', dir=SCRATCH))
        r = relocate.run({'data': str(data), 'from': str(target), 'to': str(final), 'move': True, 'previous': s['media_previous']}, log=lambda m: None)
        self.assertTrue(r['ok'], r['failed'])
        self.assertTrue((final/'batches'/('c'*32)/'TRANSCRIPT.md').is_file() and (final/'live'/('e'*32)/'a001_000003.ts').is_file())
        self.assertNotIn('media_previous', json.loads((data/'settings.json').read_text(encoding='utf-8')))

    def test_conflicting_file_is_kept_and_old_root_stays_readable(self):
        data = fake_install(); target = Path(tempfile.mkdtemp(prefix='clash ', dir=SCRATCH))
        (target/'review').mkdir(); (target/'review'/('d'*32+'.mp4')).write_bytes(b'different size file')
        r = relocate.run({'data': str(data), 'from': str(data), 'to': str(target), 'move': True, 'previous': []}, log=lambda m: None)
        self.assertEqual(len(r['failed']), 1)
        self.assertTrue((data/'review'/('d'*32+'.mp4')).is_file())
        self.assertEqual((target/'review'/('d'*32+'.mp4')).read_bytes(), b'different size file')
        self.assertEqual([Path(p) for p in json.loads((data/'settings.json').read_text(encoding='utf-8'))['media_previous']], [data])


class StorageApiTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(studio.app)
        self.assertNotEqual(studio.DATA.resolve(), (studio.ROOT/'data').resolve())

    def test_status_lists_every_kind_of_video_data(self):
        d = self.c.get('/api/storage?fresh=1').json()
        self.assertEqual(Path(d['folder']), studio.MEDIA)
        self.assertEqual({p['key'] for p in d['parts']}, {'batches', 'review', 'auto_clips', 'live', 'draft_sources'})
        self.assertIn('active', d)

    def test_change_writes_plan_stops_captures_and_rejects_bad_folders(self):
        for bad in ('clips', str(studio.MEDIA), str(studio.LIVE/'x'), str(studio.BATCH_ROOT), str(studio.ROOT/'static')):
            self.assertEqual(self.c.put('/api/storage', json={'folder': bad}, headers=H).status_code, 422, bad)
        self.assertEqual(self.c.put('/api/storage', json={'folder': 'D:/x'}, headers={'Origin': 'https://evil.example'}).status_code, 403)
        target = Path(tempfile.mkdtemp(prefix='plan ', dir=SCRATCH))
        with patch.dict(os.environ, {'PERIODCLIPS_NO_EXIT': '1'}):
            r = self.c.put('/api/storage', json={'folder': str(target), 'move': False}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        plan = json.loads((studio.DATA/'relocate.json').read_text(encoding='utf-8'))
        (studio.DATA/'relocate.json').unlink()
        self.assertEqual((Path(plan['from']), Path(plan['to']), plan['move']), (studio.MEDIA, target.resolve(), False))
        self.assertTrue(plan['relaunch'][-1].endswith('PeriodClips motor.vbs'))

    def test_left_behind_items_still_resolve(self):
        old = Path(tempfile.mkdtemp(prefix='old ', dir=SCRATCH))
        (old/'review').mkdir(); (old/'review'/('9'*32+'.mp4')).write_bytes(b'lead')
        (old/'batches'/('8'*32)).mkdir(parents=True)
        with patch.object(studio, 'MEDIA_PREVIOUS', [old]):
            self.assertEqual(studio.review_file('9'*32), old/'review'/('9'*32+'.mp4'))
            self.assertEqual(studio.review_file('9'*32, '.jpg'), old/'review'/('9'*32+'.jpg'))
            self.assertEqual(studio.batch_dir('8'*32), old/'batches'/('8'*32))
            self.assertEqual(studio.batch_dir('7'*32), studio.MEDIA/'batches'/('7'*32))   # new items: current folder


if __name__ == '__main__':
    unittest.main()
