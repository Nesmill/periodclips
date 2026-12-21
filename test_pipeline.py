import os, tempfile, unittest, time, shutil, json, subprocess
from pathlib import Path
os.environ['CLIP_DATA']=tempfile.mkdtemp(prefix='clip-tests-',dir=tempfile.gettempdir())
import studio
from fastapi.testclient import TestClient
class StudioTests(unittest.TestCase):
    def setUp(self):
        self.c=TestClient(studio.app)
        # Hard guard: these tests delete rows and must never touch the live library.
        self.assertNotEqual(studio.DATA.resolve(), (studio.ROOT/'data').resolve(),
                            'tests must run with CLIP_DATA pointing at a temp dir')
        self.sid='a'*32
        with studio.db() as c:
            c.execute('DELETE FROM chunks'); c.execute('DELETE FROM sessions'); c.execute('DELETE FROM moments')
            c.execute('DELETE FROM lead_feedback'); c.execute('DELETE FROM review_leads')
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='batches'").fetchone():
                c.execute('DELETE FROM batch_chunks'); c.execute('DELETE FROM batches')
            c.execute('INSERT INTO sessions(id,url,created,status,note) VALUES(?,?,?,?,?)',(self.sid,'https://youtube.com/watch?v=abcdefghijk',time.time(),'stopped','test'))
        self.folder=studio.DATA/'live'/self.sid;self.folder.mkdir(parents=True,exist_ok=True)
    def test_only_current_session_no_history_or_manual_controls(self):
        d=self.c.get('/api/status').json();self.assertEqual(d['session']['id'],self.sid);self.assertNotIn('recordings',d)
        html=self.c.get('/').text;self.assertNotIn('id="duration"',html);self.assertNotIn('id="segment"',html);self.assertNotIn('youtube.com/embed',html)
    def test_start_saves_language_for_the_session(self):
        original = studio.launch
        studio.launch = lambda sid, attempt=0: None
        try:
            r = self.c.post('/api/start', json={'url': 'https://www.youtube.com/watch?v=xxxxxxxxxxx', 'language': 'en'})
            self.assertEqual(r.status_code, 200)
            sid = r.json()['id']
            with studio.db() as c:
                row = dict(c.execute('SELECT language FROM sessions WHERE id=?', (sid,)).fetchone())
            self.assertEqual(row['language'], 'en')
            self.assertEqual(self.c.get('/api/status').json()['language'], 'en')
        finally:
            studio.launch = original

    def test_transcribe_language_is_configurable(self):
        calls = {}

        class FakeModel:
            def transcribe(self, path, **kw):
                calls.update(kw)
                return [], None

        original_model, original_command = studio.get_model, studio.command
        studio.get_model = lambda: FakeModel()
        studio.command = lambda *a, **k: None
        try:
            studio.transcribe('nonexistent.ts', 'en')
            self.assertEqual(calls.get('language'), 'en')
            calls.clear()
            studio.transcribe('nonexistent.ts', 'auto')
            self.assertIsNone(calls.get('language'))
        finally:
            studio.get_model, studio.command = original_model, original_command

    def test_switch_starts_new_source_and_remembers_link(self):
        original = studio.launch
        studio.launch = lambda sid, attempt=0: None
        try:
            new = 'https://www.youtube.com/watch?v=zzzzzzzzzzz'
            r = self.c.post('/api/switch', json={'url': new})
            self.assertEqual(r.status_code, 200)
            nid = r.json()['id']
            with studio.db() as c:
                row = dict(c.execute('SELECT url FROM sessions WHERE id=?', (nid,)).fetchone())
            self.assertEqual(row['url'], new)
            self.assertEqual(self.c.get('/api/status').json()['last_url'], new)
            self.assertEqual(studio.load_settings()['last_url'], new)
        finally:
            studio.launch = original

    def test_trim_is_applied_to_the_capture(self):
        original = studio.load_settings
        studio.load_settings = lambda: {'audio_trim_ms': -250}
        try:
            self.assertEqual(studio.audio_trim(), -0.25)
        finally:
            studio.load_settings = original

    def test_trim_endpoint_persists_value(self):
        r = self.c.post('/api/trim', json={'ms': 300})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(studio.load_settings()['audio_trim_ms'], 300)
        r = self.c.post('/api/trim', json={'ms': 99999})
        self.assertEqual(studio.load_settings()['audio_trim_ms'], 1500)

    def test_four_parallel_sources_record_but_duplicates_and_a_fifth_are_refused(self):
        from unittest.mock import patch
        with studio.db() as c:
            c.execute("UPDATE sessions SET status='recording' WHERE id=?", (self.sid,))
        with patch.object(studio,'launch'):
            same=self.c.post('/api/start', json={'url': 'https://youtube.com/watch?v=abcdefghijk'})
            self.assertEqual(same.status_code, 409)
            self.assertIn('ya se está grabando', same.json()['detail'])
            second=self.c.post('/api/start', json={'url': 'https://www.youtube.com/watch?v=yyyyyyyyyyy','language':'en'})
            self.assertEqual(second.status_code, 200, second.text)
            third=self.c.post('/api/start', json={'url': 'https://www.twitch.tv/illojuan','language':'es'})
            self.assertEqual(third.status_code, 200, third.text)
            fourth=self.c.post('/api/start', json={'url': 'https://www.twitch.tv/rubius'})
            self.assertEqual(fourth.status_code, 200, fourth.text)
            fifth=self.c.post('/api/start', json={'url': 'https://www.youtube.com/watch?v=xxxxxxxxxxx'})
            self.assertEqual(fifth.status_code, 409)
            self.assertIn('4 directos', fifth.json()['detail'])
        d=self.c.get('/api/status').json()
        self.assertEqual(d['max_active'],4)
        self.assertEqual({s['id'] for s in d['sessions']},{self.sid,second.json()['id'],third.json()['id'],fourth.json()['id']})
        focused=self.c.get('/api/status',params={'sid':second.json()['id']}).json()['session']
        self.assertEqual((focused['id'],focused['language']),(second.json()['id'],'en'))

    def test_switch_with_session_replaces_only_that_capture(self):
        from unittest.mock import patch
        other='b'*32
        with studio.db() as c:
            c.execute("UPDATE sessions SET status='recording' WHERE id=?", (self.sid,))
            c.execute('INSERT INTO sessions(id,url,created,status,note) VALUES(?,?,?,?,?)',(other,'https://www.twitch.tv/illojuan',time.time()+1,'recording','test'))
        def halt(sid):
            with studio.db() as c:c.execute("UPDATE sessions SET status='stopped' WHERE id=?",(sid,))
        with patch.object(studio,'launch'), patch.object(studio,'halt_session',side_effect=halt) as stopped:
            r=self.c.post('/api/switch',json={'url':'https://www.youtube.com/watch?v=zzzzzzzzzzz','sid':self.sid})
        self.assertEqual(r.status_code,200,r.text)
        stopped.assert_called_once_with(self.sid)
        self.assertEqual(studio.session(other)['status'],'recording')

    def _batch_chunk(self,bid,name,seq,speech,mtime,make=None):
        path=self.folder/name
        if make:make(path)
        else:path.write_bytes(b'ts')
        os.utime(path,(mtime,mtime))
        with studio.db() as c:
            c.execute("INSERT INTO chunks(session_id,name,attempt,seq,status,duration,speech) VALUES(?,?,?,?,'done',?,?)",(self.sid,name,0,seq,60 if not make else studio.probe(path),json.dumps(speech)))
        studio.preserve_for_batch(self.sid,name)
        return path

    def test_review_batch_keeps_analyzed_footage_and_documents_the_hour(self):
        with studio.db() as c:c.execute("UPDATE sessions SET status='recording' WHERE id=?",(self.sid,))
        created=self.c.post(f'/api/batch/{self.sid}',json={'minutes':2})
        self.assertEqual(created.status_code,201,created.text)
        bid=created.json()['id']
        self.assertEqual(self.c.post(f'/api/batch/{self.sid}',json={'minutes':2}).status_code,409)
        base=time.time()-500
        first=self._batch_chunk(bid,'a000_000000.ts',0,[dict(start=5,end=8,text='Mira esto.')],base+60)
        lead=studio.add_review(self.sid,'manual','test mark',8,wall_at=base+5)
        with studio.db() as c:c.execute("UPDATE review_leads SET status='ready',duration=18 WHERE id=?",(lead,))
        self.c.put(f'/api/review/{lead}/feedback',json=dict(verdict='good',coverage='missed'))
        self.assertEqual(self.c.get(f'/api/batch/{bid}').json()['status'],'collecting')
        self._batch_chunk(bid,'a000_000001.ts',1,[dict(start=4,end=7,text='¡Lo logró!')],base+120)
        first.unlink()   # the rolling live cleanup must not remove the preserved copy
        manifest=self.c.get(f'/api/batch/{bid}').json()
        self.assertEqual((manifest['status'],manifest['duration_seconds']),('ready',120))
        self.assertEqual([x['batch_start'] for x in manifest['chunks']],[0,60])
        self.assertTrue(all((studio.BATCH_ROOT/bid/x['file']).is_file() for x in manifest['chunks']))
        self.assertEqual([(x['start'],x['text']) for x in manifest['transcript']],[(5,'Mira esto.'),(64,'¡Lo logró!')])
        moment=next(x for x in manifest['moments'] if x['id']==lead)
        self.assertEqual((moment['batch_time'],moment['verdict'],moment['coverage']),(5,'good','missed'))
        doc=(studio.BATCH_ROOT/bid/'TRANSCRIPT.md').read_text(encoding='utf-8')
        self.assertIn('[01:04] ¡Lo logró!',doc)
        self.assertIn('/draft',(studio.BATCH_ROOT/bid/'AI-REVIEW.md').read_text(encoding='utf-8'))
        self.assertEqual(self.c.get('/api/status').json()['batches'][0]['id'],bid)
        self.assertEqual(self.c.delete(f'/api/batch/{bid}').status_code,200)
        self.assertFalse((studio.BATCH_ROOT/bid).exists())

    def test_batch_draft_renders_across_a_chunk_boundary(self):
        from unittest.mock import patch
        with studio.db() as c:c.execute("UPDATE sessions SET status='recording' WHERE id=?",(self.sid,))
        bid=self.c.post(f'/api/batch/{self.sid}',json={'minutes':60}).json()['id']
        def clip(seed):
            return lambda path:studio.command([studio.FFMPEG,'-v','error','-y','-f','lavfi','-i',f'testsrc2=s=320x180:r=15','-f','lavfi','-i',f'sine=frequency={seed}','-t','4','-c:v','libx264','-c:a','aac','-f','mpegts',str(path)])
        now=time.time()
        self._batch_chunk(bid,'a000_000000.ts',0,[],now-8,clip(440))
        self._batch_chunk(bid,'a000_000001.ts',1,[],now-4,clip(660))
        self.assertEqual(self.c.post(f'/api/batch/{bid}/draft',json=dict(start=6,end=9)).status_code,422)
        with patch.object(studio,'transcribe',return_value=[dict(start=0,end=1,text='Cruce.')]):
            r=self.c.post(f'/api/batch/{bid}/draft',json=dict(start=2.5,end=6,title='Cruce de minutos'))
        self.assertEqual(r.status_code,201,r.text)
        clip_row=next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==r.json()['id'])
        self.assertEqual(clip_row['editorial']['batch_draft'],dict(batch_id=bid,start=2.5,end=6))
        self.assertAlmostEqual(studio.probe(studio.DATA/clip_row['path']),3.5,delta=.25)
        bad=[[1,2.5],[2,4]]
        self.assertEqual(self.c.post(f'/api/batch/{bid}/draft',json=dict(start=1,end=4,cuts=bad)).status_code,422)
        with patch.object(studio,'transcribe',return_value=[]):
            r=self.c.post(f'/api/batch/{bid}/draft',json=dict(start=0.5,end=7.5,cuts=[[0.5,2],[5.5,7.5]]))
        self.assertEqual(r.status_code,201,r.text)
        row=next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==r.json()['id'])
        self.assertEqual(row['editorial']['batch_draft']['cuts'],[[0.5,2],[5.5,7.5]])
        self.assertAlmostEqual(studio.probe(studio.DATA/row['path']),3.5,delta=.25)
        captions=[dict(start=0.2,end=1.4,text='Corrected line.')]
        with patch.object(studio,'transcribe',side_effect=AssertionError('editor captions must skip ASR')):
            r=self.c.post(f'/api/batch/{bid}/draft',json=dict(start=0.5,end=7.5,cuts=[[0.5,2],[5.5,7.5]],framing=[0.5,'wide'],captions=captions))
        self.assertEqual(r.status_code,201,r.text)
        row=next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==r.json()['id'])
        self.assertEqual((row['editorial']['captions_source'],row['text']),('editor','Corrected line.'))
        self.assertEqual(row['editorial']['batch_draft']['framing'],[0.5,'wide'])
        self.assertIn('Corrected line.',(studio.DATA/row['path']).with_suffix('.ass').read_text(encoding='utf-8'))
        self.assertAlmostEqual(studio.probe(studio.DATA/row['path']),3.5,delta=.25)
        self.assertEqual(self.c.post(f'/api/batch/{bid}/draft',json=dict(start=0.5,end=7.5,cuts=[[0.5,2],[5.5,7.5]],framing=[0.5])).status_code,422)
        self.assertEqual(self.c.post(f'/api/batch/{bid}/draft',json=dict(start=0.5,end=7.5,cuts=[[0.5,2],[5.5,7.5]],captions=[dict(start=3,end=9,text='x')])).status_code,422)

    def test_live_route_does_not_expose_raw_archives(self):
        self.assertEqual(self.c.get(f'/live/{self.sid}/a000_000000.ts').status_code,404)
        self.assertEqual(self.c.get('/media/auto.sqlite3').status_code,404)
    def test_live_route_serves_fmp4_init_and_segments(self):
        (self.folder/'init.mp4').write_bytes(b'init')
        (self.folder/'preview_000_000001.m4s').write_bytes(b'seg')
        r1=self.c.get(f'/live/{self.sid}/init.mp4'); r2=self.c.get(f'/live/{self.sid}/preview_000_000001.m4s')
        self.assertEqual(r1.status_code,200); self.assertEqual(r2.status_code,200)
        self.assertEqual(r1.headers['content-type'],'video/mp4')
    def test_failed_analysis_preserves_all_sources(self):
        for i,s in enumerate(['done','error','done','done']):
            name=f'a000_{i:06d}.ts';(self.folder/name).write_bytes(b'test')
            with studio.db() as c:c.execute('INSERT INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',(self.sid,name,0,i,s))
        studio.cleanup(self.sid);self.assertEqual(len(list(self.folder.glob('a*.ts'))),4)
    def test_successful_cleanup_keeps_two_neighbors(self):
        for i in range(4):
            name=f'a000_{i:06d}.ts';(self.folder/name).write_bytes(b'test')
            with studio.db() as c:c.execute('INSERT INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',(self.sid,name,0,i,'done'))
        studio.cleanup(self.sid);self.assertEqual(sorted(f.name for f in self.folder.glob('a*.ts')),['a000_000002.ts','a000_000003.ts'])
    def test_active_segment_not_registered_until_final(self):
        for i in range(2):(self.folder/f'a000_{i:06d}.ts').write_bytes(b'test')
        studio.register(self.sid,0)
        with studio.db() as c:n=c.execute('SELECT count(*) FROM chunks').fetchone()[0]
        self.assertEqual(n,1)
        studio.register(self.sid,0,True)
        with studio.db() as c:n=c.execute('SELECT count(*) FROM chunks').fetchone()[0]
        self.assertEqual(n,2)
    def test_clip_can_be_removed_with_its_sidecars(self):
        cid='f'*32; media=studio.DATA/'auto_clips'/'ff.mp4'; media.parent.mkdir(parents=True,exist_ok=True)
        media.write_bytes(b'video')
        for suffix in ('.ass','.json'): media.with_suffix(suffix).write_bytes(b'x')
        with studio.db() as c:c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(cid,self.sid,time.time(),'auto_clips/ff.mp4','a.ts',0,10,1,'t','r','wide'))
        self.assertEqual(self.c.delete('/api/clip/'+cid).status_code,200)
        self.assertFalse(media.exists()); self.assertFalse(media.with_suffix('.ass').exists()); self.assertFalse(media.with_suffix('.json').exists())
        self.assertEqual(self.c.delete('/api/clip/'+cid).status_code,404)
    def test_keeping_a_clip_teaches_preferences_and_delete_then_ignores_it(self):
        cid='c'*32; media=studio.DATA/'auto_clips'/f'{cid}.mp4'; media.parent.mkdir(parents=True,exist_ok=True); media.write_bytes(b'v')
        with studio.db() as c:c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing,beat) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(cid,self.sid,time.time(),f'auto_clips/{cid}.mp4','a.ts',0,20,9,'t','r','solo','risa'))
        before=studio.prefs.load(studio.PREFS_PATH)
        r=self.c.post('/api/clip/'+cid+'/keep',json={})
        self.assertEqual(r.status_code,200)
        state=studio.prefs.load(studio.PREFS_PATH)
        self.assertEqual(state['beats']['risa']['kept'],before.get('beats',{}).get('risa',{}).get('kept',0)+1)
        with studio.db() as c:kept=c.execute('SELECT kept FROM moments WHERE id=?',(cid,)).fetchone()[0]
        self.assertEqual(kept,1)
        self.assertTrue(media.exists())
        self.assertEqual(self.c.delete('/api/clip/'+cid).status_code,200)
        after=studio.prefs.load(studio.PREFS_PATH)
        self.assertEqual(after['beats']['risa'].get('del',0),state['beats']['risa'].get('del',0))  # kept clip is not a rejection
    def test_dashboard_delete_uses_http_delete(self):
        html=self.c.get('/').text
        self.assertIn('/static/app.js',html)
        js=self.c.get('/static/app.js').text
        self.assertRegex(js,r"request\('/api/clip/'\s*\+\s*encodeURIComponent\(id\),\s*'DELETE'\)")

    def test_app_shell_is_installable_from_chrome(self):
        html=self.c.get('/').text
        self.assertIn('rel="manifest" href="/manifest.webmanifest"',html)
        m=self.c.get('/manifest.webmanifest')
        self.assertEqual(m.status_code,200); self.assertIn('manifest+json',m.headers['content-type'])
        manifest=m.json()
        self.assertEqual((manifest['display'],manifest['start_url'],manifest['scope']),('standalone','/','/'))
        self.assertEqual((manifest['name'],manifest['short_name']),('PeriodClips','PeriodClips'))
        self.assertIn('<title>PeriodClips',html); self.assertNotIn('ClipStudio',html)
        self.assertNotIn('ClipStudio',self.c.get('/static/app.js').text)
        for font in ('manrope-latin.woff2','jetbrains-mono-latin.woff2'):
            r=self.c.get('/static/fonts/'+font); self.assertEqual(r.status_code,200); self.assertEqual(r.content[:4],b'wOF2')
        self.assertEqual(self.c.get('/static/brand/periodclips-mark.svg').status_code,200)
        sizes={i['sizes'] for i in manifest['icons'] if i['type']=='image/png'}
        self.assertTrue({'192x192','512x512'}<=sizes)
        for icon in manifest['icons']:
            r=self.c.get(icon['src']); self.assertEqual((r.status_code,r.headers['content-type']),(200,'image/png'))
        sw=self.c.get('/sw.js')
        self.assertEqual(sw.status_code,200); self.assertIn('javascript',sw.headers['content-type'])
        self.assertIn("addEventListener('fetch'",sw.text)
        self.assertEqual(sw.headers.get('cache-control'),'no-cache')

    def _clip(self,cid,**extra):
        media=studio.DATA/'auto_clips'/f'{cid}.mp4'; media.parent.mkdir(parents=True,exist_ok=True)
        studio.command([studio.FFMPEG,'-v','error','-y','-f','lavfi','-i','testsrc2=s=180x320:r=15','-f','lavfi','-i','sine=frequency=440','-t','3','-c:v','libx264','-c:a','aac',str(media)])
        media.with_suffix('.json').write_text(json.dumps(dict(edit=dict(duration=3),**extra)),encoding='utf-8')
        with studio.db() as c:c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing,beat) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(cid,self.sid,time.time(),f'auto_clips/{cid}.mp4','a.ts',0,3,1,'hola','r','wide','risa'))
        return media

    def test_watchlist_is_separate_from_approval(self):
        cid='d'*32; self._clip(cid)
        self.assertEqual(self.c.post(f'/api/clip/{cid}/watchlist',json={'on':True}).status_code,200)
        clip=next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==cid)
        self.assertEqual((clip['watchlist'],clip['kept']),(1,None))
        self.c.post(f'/api/clip/{cid}/watchlist',json={'on':False})
        self.assertEqual(next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==cid)['watchlist'],0)
        self.assertEqual(self.c.post('/api/clip/'+'e'*32+'/watchlist',json={'on':True}).status_code,404)

    def test_clip_poster_is_cached_and_removed_with_the_clip(self):
        cid='9'*32; media=self._clip(cid)
        r=self.c.get(f'/api/clip/{cid}/poster.jpg')
        self.assertEqual((r.status_code,r.headers['content-type']),(200,'image/jpeg'))
        self.assertTrue(r.content.startswith(b'\xff\xd8'))
        self.assertTrue(media.with_suffix('.jpg').is_file())
        self.c.delete('/api/clip/'+cid)
        self.assertFalse(media.with_suffix('.jpg').exists())
        self.assertEqual(self.c.get('/api/clip/'+'0'*32+'/poster.jpg').status_code,404)

    def test_status_describes_each_clip_source_and_each_running_stream(self):
        cid='8'*32; self._clip(cid)
        with studio.db() as c:
            c.execute("UPDATE sessions SET status='recording',language='es' WHERE id=?",(self.sid,))
            c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)',(self.sid,'Gran final','Canal Uno',None,time.time()))
            c.execute("INSERT INTO chunks(session_id,name,attempt,seq,status,duration) VALUES(?,?,?,?,'done',60)",(self.sid,'a000_000000.ts',0,0))
        studio.event(self.sid,'capture','Grabando')
        d=self.c.get('/api/status').json()
        clip=next(x for x in d['clips'] if x['id']==cid)
        self.assertEqual((clip['source_title'],clip['source_channel'],clip['source_url'],clip['language']),('Gran final','Canal Uno','https://youtube.com/watch?v=abcdefghijk','es'))
        live=d['sessions'][0]
        self.assertEqual((live['analyzed'],live['events'][0]['message']),(1,'Grabando'))
        self.assertIn('coverage',live['eval'])

    def test_lead_poster_from_the_review_fragment(self):
        ident=studio.add_review(self.sid,'visual','lead',2)
        studio.command([studio.FFMPEG,'-v','error','-y','-f','lavfi','-i','testsrc2=s=320x180:r=15','-f','lavfi','-i','sine','-t','4','-c:v','libx264','-c:a','aac',str(studio.REVIEW_ROOT/f'{ident}.mp4')])
        with studio.db() as c:c.execute("UPDATE review_leads SET status='ready',duration=4 WHERE id=?",(ident,))
        r=self.c.get(f'/api/review/{ident}/poster.jpg')
        self.assertEqual((r.status_code,r.headers['content-type']),(200,'image/jpeg'))
        self.c.delete(f'/api/review/{ident}')
        self.assertFalse((studio.REVIEW_ROOT/f'{ident}.jpg').exists())

    def test_engine_autostart_toggles_a_startup_shortcut(self):
        folder=Path(tempfile.mkdtemp(dir=os.environ['CLIP_DATA']))
        original=studio.STARTUP_DIR; studio.STARTUP_DIR=folder
        try:
            self.assertEqual(self.c.get('/api/autostart').json(),{'on':False})
            old=folder/'ClipStudio motor.lnk'; old.write_bytes(b'old')   # shortcut from before the rename
            self.assertEqual(self.c.get('/api/autostart').json(),{'on':True})
            self.assertEqual(self.c.post('/api/autostart',json={'on':True}).json(),{'on':True})
            link=folder/'PeriodClips motor.lnk'; self.assertTrue(link.is_file()); self.assertFalse(old.exists())
            self.assertEqual(self.c.get('/api/autostart').json(),{'on':True})
            self.assertEqual(self.c.post('/api/autostart',json={'on':False}).json(),{'on':False})
            self.assertFalse(link.exists())
        finally:studio.STARTUP_DIR=original
    def test_mark_renders_buffered_context_and_stays_out_of_clips(self):
        playlist=self.folder/'live.m3u8'
        studio.command([studio.FFMPEG,'-loglevel','error','-f','lavfi','-i','testsrc2=s=160x90:r=10',
                        '-f','lavfi','-i','sine=frequency=440','-t','24','-c:v','libx264','-g','20','-sc_threshold','0',
                        '-c:a','aac','-hls_time','2','-hls_list_size','0','-hls_segment_type','fmp4',
                        '-hls_segment_filename',str(self.folder/'preview_000_%06d.m4s'),str(playlist)],cwd=self.folder)
        with studio.db() as c:c.execute("UPDATE sessions SET status='recording' WHERE id=?",(self.sid,))
        point=dict(attempt=0,fragment='preview_000_000005.m4s',within=1.0)
        self.assertEqual(self.c.post('/api/mark/'+self.sid,json=dict(point,attempt=1)).status_code,409)
        r=self.c.post('/api/mark/'+self.sid,json=point); self.assertEqual(r.status_code,202,r.text)
        ident=r.json()['id']
        until=time.monotonic()+15
        while time.monotonic()<until:
            status=self.c.get('/api/status').json()
            lead=next(x for x in status['review_leads'] if x['id']==ident)
            if lead['status']!='preparing':break
            time.sleep(.1)
        self.assertEqual(lead['status'],'ready',lead)
        self.assertAlmostEqual(lead['anchor'],8)
        self.assertAlmostEqual(lead['duration'],18,delta=.4)
        self.assertEqual(status['clips'],[])
        self.assertEqual(self.c.get(f'/api/review/{ident}/video').status_code,200)
        self.assertEqual(self.c.delete(f'/api/review/{ident}').status_code,200)
        self.assertEqual(self.c.get(f'/api/review/{ident}/video').status_code,404)

    def test_reality_profile_prepares_a_review_fragment_without_exporting_a_clip(self):
        from unittest.mock import patch
        from test_stream_profile import lines
        src=self.folder/'a000_000900.ts'
        self.addCleanup(src.unlink,missing_ok=True)
        studio.command([studio.FFMPEG,'-loglevel','error','-f','lavfi','-i','testsrc2=s=160x90:r=10',
                        '-f','lavfi','-i','sine=frequency=440','-t','24','-c:v','libx264','-g','20','-c:a','aac',str(src)])
        with studio.db() as c:
            c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)',(self.sid,'LA MANSIÓN VIP TEMPORADA 2 | DÍA 12','HotSpanish Vlogs','abcdefghijk',time.time()))
            c.execute('INSERT INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',(self.sid,src.name,0,0,'pending'))
        with patch.object(studio,'transcribe',return_value=lines('La votación de esta noche cerró.', 'Ana y Luis son los dos nominados.', 'La eliminada es Ana.', 'No me lo esperaba.')):
            studio.analyze_chunk(self.sid,dict(name=src.name,attempt=0,seq=0))
        data=self.c.get('/api/status').json()
        self.assertEqual(data['session']['profile']['kind'],'reality')
        lead,=[x for x in data['review_leads'] if x['session_id']==self.sid and x['kind']=='story']
        self.assertEqual(lead['status'],'ready')
        self.assertTrue(lead['reason'].startswith('Resultado o anuncio'))
        self.assertEqual(self.c.get(f"/api/review/{lead['id']}/video").status_code,200)
        self.assertEqual(data['clips'],[])

    def test_review_cut_from_ts_has_picture_from_the_first_frame(self):
        # 6 s GOPs and a non-zero start, like a capture chunk: an input seek on TS lands past
        # the keyframe and the picture used to begin seconds after the voice (frozen frame).
        src=self.folder/'a000_000000.ts'
        studio.winproc.run([studio.FFMPEG,'-v','error','-y','-f','lavfi','-i','testsrc2=size=640x360:rate=30','-f','lavfi','-i','sine=frequency=440',
                            '-t','60','-c:v','libx264','-preset','ultrafast','-g','180','-keyint_min','180','-sc_threshold','0','-bf','2',
                            '-c:a','aac','-output_ts_offset','1.4','-f','mpegts',str(src)],check=True,capture_output=True)
        ident=studio.add_review(self.sid,'visual','prueba',8)
        studio.render_review(ident,src,22.0,18.0)
        out=studio.REVIEW_ROOT/f'{ident}.mp4'
        info=json.loads(studio.winproc.run([studio.PROBE,'-v','error','-show_entries','stream=codec_type,start_time','-of','json',str(out)],capture_output=True,text=True,check=True).stdout)
        starts={s['codec_type']:float(s['start_time']) for s in info['streams']}
        self.assertLess(abs(starts['video']-starts['audio']),0.1,starts)
        self.assertEqual(studio.accurate_seek(22.0),['-ss','10.000','-i'])
        self.assertEqual(studio.accurate_seek(3.0),['-ss','0.000','-i'])
        self.assertEqual(studio.after_seek(22.0),['-ss','12.000'])
        self.assertEqual(studio.after_seek(3.0),['-ss','3.000'])

    def test_discover_sources_scan_rank_build_and_learn(self):
        import discover_api, discover, viral, learn
        from unittest.mock import patch
        with studio.db() as c:
            c.execute('DELETE FROM watch_sources'); c.execute('DELETE FROM discoveries'); c.execute('DELETE FROM clip_results')
        discover_api.learning_path().unlink(missing_ok=True)
        r=self.c.post('/api/discover/sources',json={'text':'https://www.twitch.tv/illojuan','language':'es'})
        self.assertEqual(r.status_code,201); self.assertEqual(r.json()['kind'],'twitch_channel')
        self.assertEqual(self.c.post('/api/discover/sources',json={'text':'https://www.twitch.tv/illojuan/clips'}).status_code,409)
        self.assertEqual(self.c.post('/api/discover/sources',json={'text':'https://www.youtube.com/watch?v=x'}).status_code,422)
        now=time.time()
        clips=[{'key':f'twitch:c{i}','platform':'twitch','url':f'https://clips.twitch.tv/c{i}','title':f'clip {i}','creator':'illojuan',
                'creator_name':'IlloJuan','category':'GTA VI','language':lang,'views':v,'duration':20,'created_at':now-3600,'signal':'twitch_top'}
               for i,(v,lang) in enumerate([(500,'es'),(90000,'es'),(5000,'en')])]
        with patch.object(discover,'twitch_clips',return_value=clips):
            self.assertTrue(discover_api.run_scan())
        items=self.c.get('/api/discover').json()['items']
        self.assertEqual([i['key'] for i in items],['twitch:c1','twitch:c0'])       # ranked; English filtered by the source
        def fake_build(item,work,dest,*,transcribe,language):
            studio.command([studio.FFMPEG,'-v','error','-y','-f','lavfi','-i','testsrc2=s=180x320:r=15','-f','lavfi','-i','sine','-t','3','-c:v','libx264','-c:a','aac',str(dest)])
            return {'hook':None,'hook_text':'clip 1','cuts':[(0,3)],'duration':3.0,'speech':[{'start':0,'end':2,'text':'hola'}],'transcript':'hola',
                    'layout':'stack','credit':'@IlloJuan · twitch.tv/illojuan','post_caption':'clip 1','source_seconds':3}
        with patch.object(viral,'build',side_effect=fake_build):
            self.assertEqual(self.c.post('/api/discover/item/build',json={'key':'twitch:c1'}).status_code,202)
            self.assertEqual(self.c.post('/api/discover/item/build',json={'key':'twitch:c1'}).status_code,409)
            with studio.db() as c:row=dict(c.execute("SELECT * FROM discoveries WHERE key='twitch:c1'").fetchone())
            cid=discover_api.build_one(row)
        clip=[m for m in self.c.get('/api/status').json()['clips'] if m['id']==cid][0]
        self.assertEqual(clip['editorial']['viral']['item']['creator'],'illojuan')
        self.assertEqual(clip['source_channel'],'IlloJuan'); self.assertIsNone(clip['kept'])
        self.assertNotEqual(self.c.get('/api/status').json()['session']['status'],'imported')
        self.c.post(f'/api/clip/{cid}/keep')
        self.c.post(f'/api/clip/{cid}/watchlist',json={'on':True})
        state=learn.load(discover_api.learning_path())
        self.assertEqual(state['features']['creator:illojuan'],{'pos':1.5,'neg':0.0})
        r=self.c.put(f'/api/clip/{cid}/results',json={'platform':'tiktok','views':12000})
        self.assertEqual(r.status_code,200); self.assertTrue(r.json()['learned'])
        self.assertEqual(self.c.get(f'/api/clip/{cid}/results').json()['views'],12000)
        self.assertEqual(self.c.post('/api/discover/item/dismiss',json={'key':'twitch:c0'}).status_code,200)
        self.assertNotIn('twitch:c0',[i['key'] for i in self.c.get('/api/discover').json()['items']])
        s=self.c.put('/api/discover/settings',json={'auto':True,'every_hours':2,'per_run':3,'period':'24h'}).json()
        self.assertTrue(s['auto'])
        self.assertEqual(self.c.put('/api/discover/settings',json={'auto':True,'every_hours':0,'per_run':3,'period':'24h'}).status_code,422)

    def test_discovered_draft_revision_renders_locally_and_keeps_original(self):
        cid='e'*32
        original=self._clip(cid,viral={'item':{'platform':'twitch','creator':'example','title':'Original'},'hook_text':'Original','credit':'@example'})
        source=studio.DATA/'draft_sources'/f'{cid}.mp4'; source.parent.mkdir(exist_ok=True)
        shutil.copy2(original,source)
        plan={'duration':3,'speech':[{'text':'hola','start':0.2,'end':1.4,'words':[{'text':'hola','start':0.2,'end':0.7}]}], 'hook':{'start':1.5,'end':2.5},'start':0,'end':3,'framing':[{'start':0,'end':3,'rect':[0,0,180,320],'mode':'native'}]}
        source.with_suffix('.json').write_text(json.dumps(plan),encoding='utf-8')
        route=f'/api/clip/{cid}/draft'
        self.assertEqual(self.c.get(route).json()['duration'],3)
        body={'start':0,'end':2.5,'teaser':False,'title':'Corregido','captions':['hola mundo'],'clean_audio':True,'framing_mode':'wide'}
        response=self.c.post(route,json=body)
        self.assertEqual(response.status_code,201,response.text)
        new=response.json()['id']; self.assertNotEqual(new,cid)
        self.assertEqual(self.c.get(route).json()['speech'][0]['text'],'hola')
        self.assertEqual(self.c.get(f'/api/clip/{new}/draft').json()['speech'][0]['text'],'hola mundo')
        clip=next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==new)
        self.assertIsNone(clip['kept']); self.assertFalse(clip['editorial']['auto_publish'])
        self.assertTrue(clip['editorial']['viral']['clean_audio'])
        self.assertEqual(self.c.get(f'/api/clip/{new}/draft').json()['framing_mode'],'wide')
        self.assertEqual(clip['framing'],'wide')
        subs=self.c.get(f'/api/clip/{new}/subtitles.srt')
        self.assertEqual(subs.status_code,200)
        self.assertIn('attachment',subs.headers['content-disposition'])
        self.assertIn('00:00:00,200 --> 00:00:01,400\nhola mundo',subs.text)
        self.assertAlmostEqual(studio.probe(studio.DATA/clip['path']),2.5,delta=.15)
        self.assertTrue(original.exists())
        self.assertEqual(self.c.post(route,json={**body,'end':4}).status_code,422)
        self.assertEqual(self.c.delete(f'/api/clip/{new}').status_code,200)
        self.assertFalse((source.parent/f'{new}.mp4').exists())
        self.assertTrue(source.exists())

    def test_social_connection_and_verified_draft(self):
        import httpx
        from unittest.mock import patch
        origin={'Origin':'http://127.0.0.1:8766'}
        app=TestClient(studio.app,base_url=origin['Origin'])
        key='fake-key-for-isolated-social-test'
        seen=[]
        def provider(req):
            seen.append((req.method,req.url.host,req.url.path))
            if req.url.host.endswith('cloudflarestorage.com'):
                self.assertNotIn('Authorization',req.headers)
                self.assertGreater(len(req.read()),100)
                return httpx.Response(200)
            self.assertEqual(req.headers['Authorization'],'Bearer '+key)
            if req.url.path.endswith('/accounts'):
                return httpx.Response(200,json={'accounts':[{'_id':'acc1','platform':'instagram','username':'example','isActive':True}]})
            if req.url.path.endswith('/presign'):
                return httpx.Response(200,json={'uploadUrl':'https://bucket.r2.cloudflarestorage.com/clip?signature=fake','publicUrl':'https://media.zernio.com/temp/clip.mp4'})
            if req.method=='POST':
                body=json.loads(req.content)
                self.assertTrue(body['isDraft']);self.assertFalse(body['publishNow']);self.assertIn('Idempotency-Key',req.headers)
                return httpx.Response(201,json={'post':{'_id':'z1'}})
            self.assertEqual(req.url.path,'/api/v1/posts/z1')
            return httpx.Response(200,json={'post':{'_id':'z1','status':'draft'}})
        cid='f'*32; self._clip(cid)
        body={'provider':'zernio','account_id':'acc1','caption':'Un clip autorizado','mode':'draft','confirmed':True}
        import social_publish
        try:
            invalid=app.put('/api/social/zernio',json={'key':{'bad':key}},headers=origin)
            self.assertEqual(invalid.status_code,422)
            self.assertNotIn(key,invalid.text)
            with patch.object(social_publish,'client',side_effect=lambda: httpx.Client(transport=httpx.MockTransport(provider))):
                self.assertEqual(app.put('/api/social/zernio',json={'key':key}).status_code,403)
                r=app.put('/api/social/zernio',json={'key':key},headers=origin)
                self.assertEqual(r.status_code,200,r.text); self.assertNotIn(key,r.text)
                self.assertNotIn(key,app.get('/api/social').text)
                with studio.db() as c:self.assertNotIn(key.encode(),c.execute("SELECT secret FROM social_connections WHERE provider='zernio'").fetchone()[0])
                self.assertEqual(app.post(f'/api/clip/{cid}/social',json=body,headers=origin).status_code,409)
                app.post(f'/api/clip/{cid}/keep')
                r=app.post(f'/api/clip/{cid}/social',json=body,headers=origin)
                self.assertEqual(r.status_code,201,r.text);self.assertTrue(r.json()['verified']);self.assertEqual(r.json()['status'],'draft')
                self.assertEqual(app.get(f'/api/clip/{cid}/social').json()[0]['remote_id'],'z1')
                self.assertEqual(app.post(f'/api/clip/{cid}/social',json=body,headers=origin).status_code,409)
                self.assertEqual(sum(path.endswith('/posts') for _,_,path in seen),1)
                self.assertEqual(app.delete('/api/social/zernio',headers=origin).status_code,200)
                self.assertFalse(app.get('/api/social').json()['zernio']['connected'])
        finally:
            with studio.db() as c:
                c.execute('DELETE FROM social_connections');c.execute('DELETE FROM social_posts')

    def test_tiktok_publish_now_requires_choices_and_sends_settings(self):
        import httpx, social_publish
        from unittest.mock import patch
        origin={'Origin':'http://127.0.0.1:8766'}
        app=TestClient(studio.app,base_url=origin['Origin'])
        key='fake-key-for-isolated-tiktok-test'; posts=[]
        def provider(req):
            if req.url.host.endswith('cloudflarestorage.com'):return httpx.Response(200)
            if req.url.path.endswith('/accounts'):
                return httpx.Response(200,json={'accounts':[{'_id':'tk1','platform':'tiktok','username':'verlo','isActive':True}]})
            if req.url.path.endswith('/tiktok/creator-info'):
                self.assertEqual(req.url.params['mediaType'],'video')
                return httpx.Response(200,json={'creator':{'nickname':'verlo','canPostMore':True},
                    'privacyLevels':[{'value':'PUBLIC_TO_EVERYONE','label':'Public'},{'value':'SELF_ONLY','label':'Self'}],
                    'postingLimits':{'interactionSettings':{'allow_comment':{'enabled':True},'allow_duet':{'enabled':True},'allow_stitch':{'enabled':False}}}})
            if req.url.path.endswith('/presign'):
                return httpx.Response(200,json={'uploadUrl':'https://b.r2.cloudflarestorage.com/c?sig=x','publicUrl':'https://media.zernio.com/temp/c.mp4'})
            if req.method=='POST':
                posts.append(json.loads(req.content));return httpx.Response(201,json={'post':{'_id':'t1'}})
            return httpx.Response(200,json={'post':{'_id':'t1','status':'publishing'}})
        cid='e'*32; self._clip(cid)
        base={'provider':'zernio','account_id':'tk1','caption':'Clip','mode':'now','confirmed':True}
        try:
            with patch.object(social_publish,'client',side_effect=lambda: httpx.Client(transport=httpx.MockTransport(provider))):
                self.assertEqual(app.put('/api/social/zernio',json={'key':key},headers=origin).status_code,200)
                info=app.get('/api/social/zernio/tiktok/tk1').json()
                self.assertEqual([x['value'] for x in info['privacy']],['PUBLIC_TO_EVERYONE','SELF_ONLY'])
                self.assertFalse(info['interactions']['allow_stitch'])
                app.post(f'/api/clip/{cid}/keep')
                self.assertEqual(app.post(f'/api/clip/{cid}/social',json=base,headers=origin).status_code,422)
                choice={'privacy_level':'PUBLIC_TO_EVERYONE','allow_comment':True,'allow_duet':False,'allow_stitch':False}
                self.assertEqual(app.post(f'/api/clip/{cid}/social',json={**base,'tiktok':choice},headers=origin).status_code,422)
                self.assertEqual(posts,[])
                r=app.post(f'/api/clip/{cid}/social',json={**base,'tiktok':{**choice,'consent':True}},headers=origin)
                self.assertEqual(r.status_code,201,r.text)
                sent=posts[0]
                self.assertTrue(sent['publishNow']);self.assertFalse(sent['isDraft'])
                self.assertEqual(sent['tiktokSettings'],{'privacy_level':'PUBLIC_TO_EVERYONE','allow_comment':True,'allow_duet':False,
                    'allow_stitch':False,'content_preview_confirmed':True,'express_consent_given':True})
        finally:
            with studio.db() as c:
                c.execute('DELETE FROM social_connections');c.execute('DELETE FROM social_posts')

    def test_cover_image_is_uploaded_and_attached_per_platform(self):
        import httpx, social_publish
        from unittest.mock import patch
        origin={'Origin':'http://127.0.0.1:8766'}
        app=TestClient(studio.app,base_url=origin['Origin'])
        posts=[]; presigned=[]
        def provider(req):
            if req.url.host.endswith('cloudflarestorage.com'):return httpx.Response(200)
            if req.url.path.endswith('/accounts'):
                return httpx.Response(200,json={'accounts':[{'_id':'ig1','platform':'instagram','username':'v','isActive':True},
                                                            {'_id':'tk1','platform':'tiktok','username':'v','isActive':True}]})
            if req.url.path.endswith('/presign'):
                kind=json.loads(req.content)['contentType']; presigned.append(kind)
                ext='jpg' if kind=='image/jpeg' else 'mp4'
                return httpx.Response(200,json={'uploadUrl':f'https://b.r2.cloudflarestorage.com/x.{ext}?s=1','publicUrl':f'https://media.zernio.com/temp/x.{ext}'})
            if req.method=='POST':
                posts.append(json.loads(req.content));return httpx.Response(201,json={'post':{'_id':f'p{len(posts)}'}})
            return httpx.Response(200,json={'post':{'_id':'p1','status':'publishing'}})
        cid='c'*32; self._clip(cid)
        clip=studio.clips_dir()/f'{cid}.mp4'
        clip.with_name(f'{cid}.cover.jpg').write_bytes(b'\xff\xd8cover\xff\xd9')
        try:
            with patch.object(social_publish,'client',side_effect=lambda: httpx.Client(transport=httpx.MockTransport(provider))):
                self.assertEqual(app.put('/api/social/zernio',json={'key':'fake-cover-key'},headers=origin).status_code,200)
                app.post(f'/api/clip/{cid}/keep')
                self.assertEqual(app.get(f'/api/clip/{cid}/poster.jpg').content,b'\xff\xd8cover\xff\xd9')
                r=app.post(f'/api/clip/{cid}/social',json={'provider':'zernio','account_id':'ig1','caption':'C','mode':'now','confirmed':True},headers=origin)
                self.assertEqual(r.status_code,201,r.text)
                tk={'privacy_level':'PUBLIC_TO_EVERYONE','allow_comment':True,'allow_duet':False,'allow_stitch':False,'consent':True}
                r=app.post(f'/api/clip/{cid}/social',json={'provider':'zernio','account_id':'tk1','caption':'C','mode':'now','confirmed':True,'tiktok':tk},headers=origin)
                self.assertEqual(r.status_code,201,r.text)
            self.assertEqual(posts[0]['platforms'][0]['platformSpecificData'],{'instagramThumbnail':'https://media.zernio.com/temp/x.jpg'})
            self.assertEqual(posts[1]['tiktokSettings']['video_cover_image_url'],'https://media.zernio.com/temp/x.jpg')
            self.assertEqual(presigned.count('image/jpeg'),2)
        finally:
            with studio.db() as c:
                c.execute('DELETE FROM social_connections');c.execute('DELETE FROM social_posts')

    def test_social_summary_lists_sends_and_rechecks_publishing(self):
        import httpx, social_publish
        from unittest.mock import patch
        origin={'Origin':'http://127.0.0.1:8766'}
        app=TestClient(studio.app,base_url=origin['Origin'])
        reads=[]
        def provider(req):
            reads.append(req.url.path)
            return httpx.Response(200,json={'post':{'_id':'r1','status':'published','platforms':[{'platformPostUrl':'https://www.instagram.com/reel/x/'}]}})
        try:
            with studio.db() as c:
                c.execute('INSERT INTO social_connections VALUES (?,?)',('zernio',social_publish.dpapi(b'fake-summary-key',True)))
                c.execute("""INSERT INTO social_posts(id,clip_id,provider,account_id,account_name,platform,mode,created_at,remote_id,status,verified)
                             VALUES ('p1',?,'zernio','a1','verlo','instagram','now',?,'r1','publishing',1)""",('a'*32,time.time()))
                c.execute("""INSERT INTO social_posts(id,clip_id,provider,account_id,account_name,platform,mode,created_at,remote_id,status,verified)
                             VALUES ('p2',?,'zernio','a2','verlo','tiktok','draft',?,'r2','draft',1)""",('a'*32,time.time()))
            with patch.object(social_publish,'client',side_effect=lambda: httpx.Client(transport=httpx.MockTransport(provider))):
                first=app.get('/api/social/summary').json()
                self.assertEqual({r['platform']:r['status'] for r in first['a'*32]},{'instagram':'publishing','tiktok':'draft'})
                for _ in range(50):
                    with studio.db() as c: st=c.execute("SELECT status,public_url FROM social_posts WHERE id='p1'").fetchone()
                    if st['status']=='published':break
                    time.sleep(.05)
                self.assertEqual(st['status'],'published'); self.assertEqual(st['public_url'],'https://www.instagram.com/reel/x/')
                time.sleep(.1)
                self.assertEqual(sorted(reads),['/api/v1/posts/r1','/api/v1/posts/r2'])   # drafts are polled for a hand-finished link
                app.get('/api/social/summary'); time.sleep(.1)
                self.assertEqual(len(reads),2)                         # not polled again within the window
        finally:
            with studio.db() as c:
                c.execute('DELETE FROM social_connections');c.execute('DELETE FROM social_posts')

    def test_buffer_social_requires_public_media_and_dedupes_uncertain_send(self):
        import httpx, social_publish
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch
        origin={'Origin':'http://127.0.0.1:8766'}
        app=TestClient(studio.app,base_url=origin['Origin'])
        cid='f'*32;self._clip(cid);app.post(f'/api/clip/{cid}/keep')
        attempts=[]
        unknown=False
        def buffer(req):
            self.assertEqual(str(req.url),'https://api.buffer.com')
            d=json.loads(req.content);query=d['query'];variables=d['variables']
            if 'organizations' in query:
                result={'account':{'organizations':[{'id':'org','name':'Studio'}]}}
            elif 'channels' in query:
                result={'channels':[{'id':'chan','service':'instagram','name':'test','isLocked':False,'isDisconnected':False}]}
            elif 'mutation' in query:
                attempts.append(variables['input']);self.assertEqual(variables['input']['mode'],'customScheduled')
                self.assertFalse(variables['input']['saveToDraft']);self.assertEqual(variables['input']['metadata']['instagram']['type'],'reel')
                self.assertEqual(variables['input']['assets'],[{'video':{'url':'https://cdn.example.com/clip.mp4'}}]);self.assertIn('dueAt',variables['input'])
                if unknown:raise httpx.ReadTimeout('pretend network loss',request=req)
                result={'createPost':{'post':{'id':'post1'}}}
            else:
                self.assertEqual(variables['input'],{'id':'post1'})
                result={'post':{'id':'post1','status':'scheduled'}}
            return httpx.Response(200,json={'data':result})
        try:
            with patch.object(social_publish,'client',side_effect=lambda: httpx.Client(transport=httpx.MockTransport(buffer))):
                self.assertEqual(app.put('/api/social/buffer',json={'key':'fake-buffer-test-key'},headers=origin).status_code,200)
                body={'provider':'buffer','account_id':'chan','caption':'Clip','mode':'schedule','confirmed':True}
                route=f'/api/clip/{cid}/social'
                for media in ('','https://localhost/clip.mp4','https://127.0.0.1/clip.mp4','https://192.168.1.2/clip.mp4'):
                    self.assertEqual(app.post(route,json={**body,'media_url':media},headers=origin).status_code,422)
                body['media_url']='https://cdn.example.com/clip.mp4'
                body['scheduled_for']=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
                self.assertEqual(app.post(route,json=body,headers=origin).status_code,422)
                self.assertEqual(attempts,[])
                body['scheduled_for']=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
                r=app.post(route,json=body,headers=origin)
                self.assertEqual(r.status_code,201,r.text);self.assertTrue(r.json()['verified'])
                other='c'*32;self._clip(other);app.post(f'/api/clip/{other}/keep');unknown=True
                route=f'/api/clip/{other}/social'
                self.assertEqual(app.post(route,json=body,headers=origin).status_code,502)
                self.assertEqual(app.get(route).json()[0]['status'],'unknown')
                self.assertEqual(app.post(route,json=body,headers=origin).status_code,409)
                self.assertEqual(len(attempts),2)
        finally:
            with studio.db() as c:
                c.execute('DELETE FROM social_connections');c.execute('DELETE FROM social_posts')

    def test_deleting_a_discovered_clip_teaches_the_ranking(self):
        import discover_api, learn
        from unittest.mock import patch
        discover_api.learning_path().unlink(missing_ok=True)
        cid='d'*32; media=self._clip(cid,viral={'item':{'platform':'twitch','creator':'meh','duration':9,'signal':'twitch_top'}})
        self.c.delete(f'/api/clip/{cid}')
        state=learn.load(discover_api.learning_path())
        self.assertEqual(state['features']['creator:meh']['neg'],1.0)
        self.assertFalse(media.exists())

    def test_live_preview_keeps_a_rewind_window(self):
        import autoclips
        cmd=autoclips.capture_command(['https://example.com/a.m3u8'],self.folder,0,shared_hls=True)
        size=int(cmd[cmd.index('-hls_list_size')+1])
        self.assertEqual(size*2,autoclips.PREVIEW_REWIND_SECONDS)
        self.assertGreaterEqual(autoclips.PREVIEW_REWIND_SECONDS,15*60)

    def test_uploaded_video_is_recognised_and_paced_by_the_analysis_backlog(self):
        self.assertTrue(studio.is_uploaded({'live_status':'not_live'}))
        self.assertTrue(studio.is_uploaded({'live_status':'was_live'}))
        self.assertFalse(studio.is_uploaded({'live_status':'is_live','is_live':True}))
        self.assertFalse(studio.is_uploaded({'is_live':True}))
        # download runs ahead of Whisper; pause it before the disk fills, resume once caught up
        self.assertEqual(studio.backlog_action(pending=studio.VOD_AHEAD,paused=False),'pause')
        self.assertIsNone(studio.backlog_action(pending=studio.VOD_AHEAD-1,paused=False))
        self.assertIsNone(studio.backlog_action(pending=studio.VOD_RESUME+1,paused=True))
        self.assertEqual(studio.backlog_action(pending=studio.VOD_RESUME,paused=True),'resume')

    def test_finished_upload_is_analyzed_to_the_end_then_marked_complete(self):
        with studio.db() as c:
            c.execute("UPDATE sessions SET status='analyzing',vod=1 WHERE id=?",(self.sid,))
        studio.analyzer(self.sid)   # nothing pending: must close instead of waiting forever
        self.assertEqual(studio.session(self.sid)['status'],'ended')
        d=self.c.get('/api/status').json()
        self.assertTrue(any('analizado completo' in e['message'] for e in d['session']['events']))

    def test_analyzing_upload_stays_visible_and_restart_does_not_download_it_twice(self):
        launched=[];original=studio.launch_analysis
        studio.launch_analysis=lambda sid:launched.append(sid)
        try:
            with studio.db() as c:
                c.execute("UPDATE sessions SET status='recording',vod=1 WHERE id=?",(self.sid,))
            studio.resume_after_restart()
        finally:studio.launch_analysis=original
        self.assertEqual(launched,[self.sid])
        self.assertEqual(studio.session(self.sid)['status'],'analyzing')
        d=self.c.get('/api/status').json()
        live=[s for s in d['sessions'] if s['id']==self.sid]
        self.assertEqual(len(live),1);self.assertEqual(live[0]['vod'],1)
        self.assertTrue(any('descarga' in e['message'] for e in live[0]['events']))
        self.assertEqual(self.c.post(f'/api/stop/{self.sid}').status_code,200)
        self.assertEqual(studio.session(self.sid)['status'],'stopped')

    def test_twitch_live_channel_is_accepted_and_remembered(self):
        from unittest.mock import patch
        url='https://www.twitch.tv/illojuan'
        with patch.object(studio,'launch'):
            response=self.c.post('/api/start',json={'url':url,'language':'es'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.c.get('/api/status').json()['last_url'],url)

    def test_twitch_non_channel_and_lookalike_are_rejected(self):
        for url in ('https://www.twitch.tv/illojuan/videos','https://www.twitch.tv/videos/1234','https://www.twitch.tv/','https://twitch.tv.example.com/illojuan','https://name@www.twitch.tv/illojuan'):
            self.assertEqual(self.c.post('/api/start',json={'url':url}).status_code,400,url)

    def test_review_lead_can_be_trimmed_into_a_vertical_clip(self):
        from unittest.mock import patch
        ident=studio.add_review(self.sid,'manual','test mark',5)
        source=studio.REVIEW_ROOT/f'{ident}.mp4'
        self.addCleanup(source.unlink,missing_ok=True)
        studio.command([studio.FFMPEG,'-v','error','-f','lavfi','-i','testsrc2=s=320x180:r=15','-f','lavfi','-i','sine=frequency=440','-t','10','-c:v','libx264','-c:a','aac',str(source)])
        with studio.db() as c:c.execute("UPDATE review_leads SET status='ready',duration=10 WHERE id=?",(ident,))
        endpoint=f'/api/review/{ident}/clip'
        self.assertEqual(self.c.post(endpoint,json={'start':8,'end':12,'title':'Test'}).status_code,422)
        with patch.object(studio,'transcribe',return_value=[dict(start=0,end=2,text='Test phrase.')]):
            r=self.c.post(endpoint,json={'start':2,'end':8,'title':'The payoff'})
        self.assertEqual(r.status_code,201,r.text)
        clip=next(x for x in self.c.get('/api/status').json()['clips'] if x['id']==r.json()['id'])
        self.assertEqual(clip['editorial']['manual_edit']['title'],'The payoff')
        self.assertEqual(clip['editorial']['manual_edit']['review_id'],ident)
        self.assertFalse(clip['editorial']['auto_publish'])
        self.assertAlmostEqual(studio.probe(studio.DATA/clip['path']),6,delta=.25)
        detail=studio.winproc.run([studio.PROBE,'-v','error','-show_entries','stream=codec_type,width,height','-of','json',str(studio.DATA/clip['path'])],capture_output=True,check=True).stdout
        self.assertIn(dict(codec_type='video',width=720,height=1280),json.loads(detail)['streams'])
        self.assertEqual(self.c.get(f'/api/review/{ident}/video').status_code,200)

    def test_review_trim_keeps_the_relative_track_timestamps(self):
        from unittest.mock import patch
        ident=studio.add_review(self.sid,'manual','sync mark',1)
        source=studio.REVIEW_ROOT/f'{ident}.mp4'
        self.addCleanup(source.unlink,missing_ok=True)
        studio.command([studio.FFMPEG,'-v','error','-itsoffset','0.4','-f','lavfi','-i','testsrc2=s=320x180:r=25','-f','lavfi','-i','sine=frequency=440','-t','4','-c:v','libx264','-c:a','aac',str(source)])
        with studio.db() as c:c.execute("UPDATE review_leads SET status='ready',duration=4 WHERE id=?",(ident,))
        with patch.object(studio,'transcribe',return_value=[]):
            r=self.c.post(f'/api/review/{ident}/clip',json={'start':0.2,'end':3.2})
        self.assertEqual(r.status_code,201,r.text)
        export=studio.clips_dir()/(r.json()['id']+'.mp4')
        p=studio.winproc.run([studio.PROBE,'-v','error','-show_entries','stream=codec_type,start_time','-of','json',str(export)],capture_output=True,check=True)
        starts={s['codec_type']:float(s['start_time']) for s in json.loads(p.stdout)['streams']}
        self.assertAlmostEqual(starts['video']-starts['audio'],0.2,delta=.045)

    def test_editorial_feedback_is_separate_from_export_and_survives_discard(self):
        manual=studio.add_review(self.sid,'manual','test mark',5)
        visual=studio.add_review(self.sid,'visual','test lead',6)
        with studio.db() as c:
            c.execute("UPDATE review_leads SET status='ready',duration=18 WHERE id IN (?,?)",(manual,visual))
        for ident, verdict in ((manual,'good'), (visual,'reject'), (visual,'context')):
            r=self.c.put(f'/api/review/{ident}/feedback',json={'verdict':verdict})
            self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.c.put(f'/api/review/{visual}/feedback',json={'verdict':'viral'}).status_code,422)
        d=self.c.get('/api/status').json()
        self.assertEqual(next(x for x in d['review_leads'] if x['id']==visual)['verdict'],'context')
        self.assertFalse(d['clips'])
        self.assertEqual(self.c.delete(f'/api/review/{visual}').status_code,200)
        report=self.c.get('/api/status').json()['editorial_eval']
        self.assertEqual(report['suggested'],dict(good=0,context=1,reject=0))
        self.assertEqual(report['marked'],dict(good=1,context=0,reject=0))

    def test_manual_good_moments_track_confirmed_matches_not_assumed_misses(self):
        manual=studio.add_review(self.sid,'manual','test mark',5)
        visual=studio.add_review(self.sid,'visual','test lead',6)
        with studio.db() as c:
            c.execute("UPDATE review_leads SET status='ready',duration=18 WHERE id IN (?,?)",(manual,visual))
        def rate(ident, **values):return self.c.put(f'/api/review/{ident}/feedback',json=values)
        self.assertEqual(rate(manual,verdict='good').status_code,200)
        self.assertEqual(self.c.get('/api/status').json()['editorial_eval']['coverage'],dict(found=0,missed=0,unchecked=1))
        self.assertEqual(rate(visual,verdict='good',coverage='found').status_code,422)
        self.assertEqual(rate(manual,verdict='good',coverage='missed').status_code,200)
        self.assertEqual(self.c.get('/api/status').json()['editorial_eval']['coverage'],dict(found=0,missed=1,unchecked=0))
        self.assertEqual(rate(manual,verdict='good',coverage='found').status_code,200)
        self.assertEqual(self.c.get('/api/status').json()['editorial_eval']['coverage'],dict(found=1,missed=0,unchecked=0))

    def test_cross_origin_start_rejected(self):
        self.assertEqual(self.c.post('/api/start',json={'url':'https://youtube.com/watch?v=abcdefghijk'},headers={'Origin':'https://other.test'}).status_code,403)
if __name__=='__main__': unittest.main()
