import json, os, subprocess, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('CLIP_DATA', tempfile.mkdtemp(prefix='pc-director-'))
import studio, director as D, atelier, topics
from fastapi.testclient import TestClient

web = TestClient(studio.app, base_url='http://127.0.0.1:8766', headers={'Origin': 'http://127.0.0.1:8766'})
bot = TestClient(studio.app, base_url='http://127.0.0.1:8766', headers={'User-Agent': 'claude-code/2'})
MODELS = [{'job_type': 'img', 'type': 'image', 'display_name': 'Img'}, {'job_type': 'vid', 'type': 'video', 'display_name': 'Vid'}]
PARAMS = [{'name': 'prompt', 'type': 'string'}, {'name': 'image_references', 'type': 'array'}]


def mcp(name, **a):
    r = bot.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': a}}).json()['result']
    return json.loads(r['content'][0]['text']), r['isError']


def sample(kind):
    f = Path(tempfile.mkdtemp()) / {'image': 'a.png', 'video': 'a.mp4', 'audio': 'a.wav'}[kind]
    src = {'image': ['-f', 'lavfi', '-i', 'testsrc2=s=640x360', '-frames:v', '1'], 'video': ['-f', 'lavfi', '-i', 'testsrc2=s=640x360:d=2', '-pix_fmt', 'yuv420p'], 'audio': ['-f', 'lavfi', '-i', 'sine=d=3']}[kind]
    subprocess.run([studio.FFMPEG, '-v', 'error', '-y', *src, str(f)], check=True); return str(f)


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(studio.DATA, (Path(__file__).parent / 'data').resolve())
        self.pid = web.post('/api/producciones', json={'title': 'Prueba', 'format': 'corto', 'brief': {'Premisa': 'Una luz'}}).json()['id']

    def approve(self, *stages):
        for x in stages: self.assertEqual(web.post(f'/api/producciones/{self.pid}/decidir', json={'stage': x, 'verdict': 'approved'}).status_code, 200)

    def shots(self, n=2):
        self.approve('guion', 'mundo')
        out, bad = mcp('write_items', project_id=self.pid, items=[{'kind': 'shot', 'title': f'P{i}', 'text': 'x', 'duration': 1, 'dialogue': 'Hola {a}'} for i in range(n)]); self.assertFalse(bad, out)
        return out['ids']

    def test_handshake_and_host_guard(self):
        r = bot.post('/mcp', json={'jsonrpc': '2.0', 'id': 0, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'clientInfo': {'name': 'x'}}})
        self.assertEqual(r.json()['result']['protocolVersion'], '2025-06-18'); self.assertTrue(r.headers['mcp-session-id'])
        self.assertEqual(bot.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}).status_code, 202)
        self.assertGreater(len(bot.post('/mcp', json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}).json()['result']['tools']), 10)
        self.assertEqual(bot.get('/mcp').status_code, 405)
        self.assertEqual(bot.post('/mcp', json={}, headers={'Host': 'evil.example:8765'}).status_code, 403)
        self.assertEqual(bot.post('/mcp', json={}, headers={'Origin': 'https://evil.example'}).status_code, 403)

    def test_stops_and_pause_hold_the_agent(self):
        out, bad = mcp('write_items', project_id=self.pid, items=[{'kind': 'character', 'title': 'Ana'}]); self.assertTrue(bad); self.assertIn('guion', out['error'])
        ids, bad = mcp('write_items', project_id=self.pid, items=[{'kind': 'scene', 'title': 'E1', 'text': 'a'}]); self.assertFalse(bad)
        mcp('request_review', project_id=self.pid, stage='guion'); self.assertEqual(D.project(self.pid)['stages']['guion'], 'review')
        self.approve('guion')
        self.assertTrue(mcp('write_items', project_id=self.pid, items=[{'id': ids['ids'][0], 'text': 'cambio'}])[1])
        self.assertFalse(mcp('write_items', project_id=self.pid, items=[{'kind': 'character', 'title': 'Ana'}])[1])
        web.patch(f'/api/producciones/{self.pid}', json={'paused': True})
        self.assertTrue(mcp('write_items', project_id=self.pid, items=[{'kind': 'character', 'title': 'Eva'}])[1])

    def test_opens_where_the_work_is(self):
        self.assertEqual(D.view(self.pid)['stage'], 'idea'); self.approve('guion', 'mundo'); self.assertEqual(D.view(self.pid)['stage'], 'storyboard')
        D.set_stage(self.pid, 'tomas', 'working'); self.assertEqual(D.view(self.pid)['stage'], 'tomas')
        D.set_stage(self.pid, 'guion', 'changes'); self.assertEqual(D.view(self.pid)['stage'], 'guion')

    def test_batch_is_all_or_nothing(self):
        before = len(D.view(self.pid)['items'])
        self.assertTrue(mcp('write_items', project_id=self.pid, items=[{'kind': 'scene', 'title': 'E1'}, {'kind': 'nope'}])[1])
        self.assertEqual(len(D.view(self.pid)['items']), before)

    def test_changes_reach_the_agent(self):
        iid = mcp('write_items', project_id=self.pid, items=[{'kind': 'scene', 'title': 'E1', 'text': 'a'}])[0]['ids'][0]
        cur = mcp('get_project', project_id=self.pid)[0]['cursor']
        web.post(f'/api/producciones/{self.pid}/decidir', json={'stage': 'guion', 'verdict': 'changes', 'note': 'Más corto', 'item': iid})
        news = mcp('wait_for_user', project_id=self.pid, cursor=cur, seconds=1)[0]
        self.assertIn('Más corto', news['news'][0]['text']); self.assertEqual(news['stages']['guion'], 'changes')
        t = time.time(); self.assertTrue(mcp('wait_for_user', project_id=self.pid, cursor=news['cursor'], seconds=1)[0]['timed_out']); self.assertLess(time.time() - t, 4)

    def test_credits_need_permission_or_budget_and_are_spent_once(self):
        iid = self.shots(1)[0]
        with patch.object(atelier, 'catalog_all', return_value=MODELS), patch.object(atelier, 'models', return_value=PARAMS), patch.object(atelier, 'hf', return_value={'credits': 5}) as hf, patch.object(D, 'run') as run:
            r = mcp('request_render', item_id=iid, model='img', prompt='luz')[0]
            self.assertEqual(r['state'], 'waiting'); run.assert_not_called(); self.assertEqual(hf.call_args.args[:2], ('generate', 'cost'))
            url = '/api/producciones/tomas/' + r['take_id']
            self.assertEqual(web.post(url, json={'action': 'start', 'credits': 1}).status_code, 422)
            self.assertEqual(web.post(url, json={'action': 'start', 'credits': 5}).status_code, 200)
            self.assertEqual(web.post(url, json={'action': 'start', 'credits': 5}).status_code, 409)
            self.assertEqual(D.project(self.pid)['spent'], 5)
            web.patch(f'/api/producciones/{self.pid}', json={'budget': 11})
            self.assertEqual(mcp('request_render', item_id=iid, model='img', prompt='luz')[0]['state'], 'sending')
            self.assertEqual(mcp('request_render', item_id=iid, model='img', prompt='luz')[0]['state'], 'waiting')
            self.assertEqual(D.project(self.pid)['spent'], 10)

    def test_render_result_becomes_a_take(self):
        iid = self.shots(1)[0]; src = sample('image')
        with patch.object(atelier, 'catalog_all', return_value=MODELS), patch.object(atelier, 'models', return_value=PARAMS), patch.object(atelier, 'fetch', side_effect=lambda u, d: d.write_bytes(Path(src).read_bytes())), \
             patch.object(atelier, 'hf', side_effect=lambda *a: {'credits': 1} if a[1] == 'cost' else [{'id': 'job-12345678'}] if a[1] == 'create' else {'status': 'completed', 'result_url': 'x'}):
            tid = D.quote(iid, 'img', 'luz')['take_id']; D.start(tid)
            for _ in range(80):
                if D.take(tid)['chosen']: break
                time.sleep(.1)
        self.assertEqual((D.take(tid)['state'], D.take(tid)['chosen']), ('ready', 1))

    def test_cut_mixes_video_still_slate_and_audio(self):
        ids = self.shots(3)
        out, bad = mcp('attach_media', item_id=ids[1], path=sample('image')); self.assertFalse(bad, out)
        self.assertTrue(mcp('attach_media', item_id=ids[0], path=sample('video'))[1])       # storyboard is a stop: no videos yet
        web.post(f'/api/producciones/items/{ids[0]}/subir', content=Path(sample('video')).read_bytes())
        music = web.post(f'/api/producciones/{self.pid}/items', json={'items': [{'kind': 'audio', 'title': 'Tema', 'role': 'music'}]}).json()['ids'][0]
        self.assertEqual(web.post(f'/api/producciones/items/{music}/subir', content=Path(sample('audio')).read_bytes()).status_code, 200)
        self.assertEqual(web.post(f'/api/producciones/items/{music}/subir', content=b'not media').status_code, 422)
        tid = web.post(f'/api/producciones/{self.pid}/montar', json={}).json()['take']
        for _ in range(160):
            t = D.take(tid)
            if t['state'] != 'cutting': break
            time.sleep(.25)
        self.assertEqual(t['state'], 'ready', t['note']); self.assertAlmostEqual(t['seconds'], 3, delta=.15); self.assertIn('1 con video, 1 con imagen fija, 1 con cartela', t['note'])
        f = D.folder(self.pid) / t['file']; self.assertEqual(studio.frame_size(f), (1920, 1080))
        self.assertEqual(web.get(f'/media/produccion/{self.pid}/{t["file"]}').status_code, 200)
        cid = web.post('/api/producciones/tomas/' + tid, json={'action': 'panel'}).json()['clip']
        with studio.db() as c: self.assertFalse(c.execute('SELECT kept FROM moments WHERE id=?', (cid,)).fetchone()['kept']); c.execute('DELETE FROM moments WHERE id=?', (cid,)); c.execute('DELETE FROM sessions WHERE id=?', (cid,))
        self.assertEqual(web.delete(f'/api/producciones/{self.pid}').status_code, 200)

    def test_ids_and_paths_are_checked(self):
        self.assertEqual(web.get('/api/producciones/../x').status_code, 404)
        self.assertEqual(web.get(f'/media/produccion/{self.pid}/..%5Cauto.sqlite3').status_code, 404)
        self.assertTrue(mcp('attach_media', item_id='x', path='C:/x.png')[1])


class TopicTests(unittest.TestCase):
    @staticmethod
    def talk(*lines):
        out, t = [], 0.0
        for line in lines:
            for w in line.split(): out.append({'w': w, 's': t, 'e': t + .3}); t += .35
            t += .35
        return out

    def test_stays_inside_one_topic(self):
        food = ['¿Por qué cocinar arroz con pollo lleva tanto tiempo?', 'El arroz con pollo necesita caldo de pollo fuerte.', 'Mi abuela cocinaba arroz y caldo cada domingo.', 'Ese arroz con caldo de pollo era el mejor.']
        ball = ['El béisbol cambió con los lanzadores nuevos.', 'Un lanzador de béisbol tira la pelota rápido.', 'Los bateadores de béisbol odian esa pelota.', 'Y el lanzador gana con la pelota rápida.']
        words = self.talk(*food, *ball); a, b, quote, _ = topics.choose(words, 9.0, 8, 13.5)
        self.assertTrue(quote.startswith('¿Por qué')); self.assertNotIn('béisbol', quote); self.assertTrue(quote.endswith('mejor.'))

    def test_does_not_open_on_a_connector(self):
        words = self.talk('Fuimos a la playa grande.', 'Pero la playa estaba llena de gente.', 'Nunca vi una playa con tanta gente junta.', 'La gente cantaba en la playa.', 'Fue la mejor playa de mi vida.')
        self.assertFalse(topics.DANGLING.search(topics.choose(words, 6.0, 5, 11)[2]))
        self.assertIsNone(topics.choose(words[:4], 1, 5, 9))


if __name__ == '__main__': unittest.main()
