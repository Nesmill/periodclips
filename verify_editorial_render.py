"""Exercise automatic export with a controlled transcript and clocked source frames."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

import cv2
import numpy as np

from test_clip_quality import fixture


def main():
    scratch=Path(tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix='editorial-render-', dir=scratch) as work:
        root=Path(work)
        os.environ['CLIP_DATA']=str(root)
        import studio
        sid='a'*32
        src=root/'live'/sid/'a000_000000.ts'
        src.parent.mkdir(parents=True)
        studio.command([studio.FFMPEG,'-loglevel','error','-f','lavfi','-i','testsrc2=size=640x360:rate=30',
                        '-f','lavfi','-i','sine=frequency=480','-t','25','-c:v','libx264','-preset','ultrafast',
                        '-c:a','aac',str(src)])
        with studio.db() as c:
            c.execute('INSERT INTO sessions(id,url,created,status,note) VALUES(?,?,?,?,?)',
                      (sid,'https://youtube.com/watch?v=abcdefghijk',time.time(),'stopped','test'))
            c.execute('INSERT INTO chunks(session_id,name,attempt,seq,status) VALUES(?,?,?,?,?)',(sid,src.name,0,0,'pending'))
        speech=[dict(s,start=s['start']+2,end=s['end']+2) for s in fixture(gap=6)]
        studio.transcribe=lambda *args:speech
        studio.analyze_chunk(sid,dict(name=src.name,attempt=0,seq=0))
        with studio.db() as c:
            row=c.execute('SELECT id,reason FROM moments WHERE session_id=?',(sid,)).fetchone()
        assert row is not None
        out=root/'auto_clips'/(row['id']+'.mp4')
        doc=json.loads(out.with_suffix('.json').read_text(encoding='utf-8'))
        assert not doc['auto_publish'] and doc['edit']['cuts']==2
        duration=studio.probe(out)
        assert abs(duration-13.3)<0.1, duration
        a=cv2.VideoCapture(str(src)); b=cv2.VideoCapture(str(out))
        try:
            frames=[]
            while True:
                ok,f=a.read()
                if not ok: break
                frames.append(cv2.resize(f,(160,90)).astype(np.float32))
            expected={30:3.0,120:11.7,360:19.7}
            for i in range(max(expected)+1):
                ok,f=b.read()
                assert ok, i
                if i in expected:
                    assert f.shape[:2]==(1280,720)
                    z=cv2.resize(f[438:842],(160,90)).astype(np.float32)
                    nearest=min(range(len(frames)),key=lambda k:np.mean(abs(z-frames[k])))/30
                    assert abs(nearest-expected[i])<0.16,(i,nearest,expected[i])
                    print('output frame',i,'matches source second',round(nearest,3))
                if i==30:
                    opening=f.copy()
        finally:
            a.release(); b.release()
        dest=Path(__file__).resolve().parent/'demo'
        dest.mkdir(exist_ok=True)
        cv2.imwrite(str(dest/'prueba-gancho-editorial.png'),opening)
        shutil.copyfile(out,dest/'prueba-gancho-editorial.mp4')
        print('verified',duration,'seconds:',row['reason'])


if __name__=='__main__':
    main()
