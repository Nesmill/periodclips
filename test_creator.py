import os,tempfile,unittest,sys
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('CLIP_DATA',tempfile.mkdtemp(prefix='pc-creators-'))
import studio,channels,atelier
from fastapi.testclient import TestClient
client=TestClient(studio.app,headers={'Origin':'http://127.0.0.1:8766'})
class CreatorTests(unittest.TestCase):
 def setUp(self):
    assert studio.DATA.resolve()!=(Path(__file__).parent/'data').resolve()
    with studio.db() as c:
        for t in ('pc_channels','pc_videos','pc_jobs'):c.execute('delete from '+t)
 def test_channels(self):
    with patch.object(channels,'listing',return_value=('UC'+'x'*22,'Test',[('a'*11,'Demo','video',60)])):
        k=client.post('/api/channels/open',json={'url':'@test'}).json()['id']
    def action(**kw):return client.post('/api/channels/'+k,json=kw)
    action(action='watch',enabled=True)
    channels.store(k,'Test',[('a'*11,'Demo','video',60),('b'*11,'New','live',0)],True)
    self.assertEqual(channels.pending(k),1)
    for i in range(2):action(action='queue',ids=['a'*11])
    self.assertEqual(channels.pending(k),2)
    action(action='clear');self.assertEqual(channels.pending(k),0)
    self.assertEqual(client.post('/api/channels/open',json={'url':'https://localhost/x'}).status_code,422)
 def test_full_and_pause(self):
    k='UC'+'k'*22
    channels.store(k,'QA',[('a'*11,'first','video',100),('b'*11,'second','video',120)],full=True)
    path='/api/channels/'+k
    self.assertEqual(client.post(path,json={'action':'all'}).status_code,409)
    client.post(path,json={'action':'paused','enabled':True})
    client.post(path,json={'action':'all','confirmed':True});self.assertEqual(channels.pending(k),2)
    with patch.object(studio,'launch') as launch,patch.object(studio,'check_capacity'),patch.object(studio,'remember_url') as remember:
        channels.tick();launch.assert_not_called()
        client.post(path,json={'action':'paused','enabled':False});channels.tick();channels.tick()
        launch.assert_called_once();remember.assert_not_called();self.assertEqual(channels.pending(k),1)
        with studio.db() as c:c.execute('DELETE FROM sessions WHERE id=?',(launch.call_args.args[0],))
 def test_quote_once(self):
    schema=[{'name':'prompt','type':'string'}]
    with patch.object(atelier,'models',return_value=schema),patch.object(atelier,'hf',return_value={'credits':12}),patch.object(atelier,'spawn') as send:
        body=client.post('/api/atelier/quote',json={'model':'test','params':{'prompt':'demo'}}).json()
        send.assert_not_called();body['confirmed']=True
        self.assertEqual(client.post('/api/atelier/create',json=body).status_code,200)
        self.assertEqual(client.post('/api/atelier/create',json=body).status_code,422)
        send.assert_called_once()
 def test_import_silent(self):
    import proc,time
    j=atelier.ident()
    def copy(url,path):
        proc.run([studio.FFMPEG,'-v','error','-f','lavfi','-i','color=blue:size=320x180:duration=1','-c:v','libx264',str(path)],check=True)
    with patch.object(atelier,'fetch',side_effect=copy):atelier.save_result(j,'fixture','Reel QA')
    with studio.db() as c:
        row=c.execute('SELECT path,kept FROM moments WHERE id=?',(j,)).fetchone()
        self.assertFalse(row['kept']);self.assertEqual(studio.frame_size(studio.DATA/row['path']),(1080,1920))
        c.execute('DELETE FROM sessions WHERE id=?',(j,));c.execute('DELETE FROM moments WHERE id=?',(j,))
 def test_guards(self):
    for url in ['http://localhost/','https://youtube.com.evil.org/watch?v=xxx','file:///etc','https://youtube.com@localhost/']:
        self.assertEqual(client.post('/api/atelier/link',json={'url':url}).status_code,422)
    self.assertNotEqual(client.post('/api/atelier/create',json={'quote':'wrong'}).status_code,200)
    self.assertEqual(client.post('/api/atelier/upload',content=b'not media').status_code,422)
