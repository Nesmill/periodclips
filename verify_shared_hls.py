"""Read-only verification on a live source; media is written only to scratch."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

import numpy as np
import proc
from autoclips import capture_command, prepare_capture_input


def probe(path, args):
    return json.loads(proc.run(['ffprobe','-v','error',*args,'-of','json',str(path)],capture_output=True,check=True,timeout=20).stdout)


def decode(path, args, dtype):
    return np.frombuffer(proc.run(['ffmpeg','-v','error','-i',str(path),*args,'-'],capture_output=True,check=True,timeout=30).stdout,dtype=dtype)


def audio(path):
    return decode(path,['-map','0:a:0','-ac','1','-ar','2000','-f','s16le'],'<i2').astype(float)


def video(path):
    return decode(path,['-map','0:v:0','-vf','scale=32:18,format=gray','-fps_mode','passthrough','-c:v','rawvideo','-threads:v','1','-f','rawvideo'],'uint8').reshape(-1,576).astype(float)


def match_audio(ref, test, second):
    origin=round(second*2000)
    q=test[origin:origin+2000]
    if len(q)<2000:raise ValueError('not enough audio')
    q=q-q.mean(); n=len(ref)+len(q)-1
    cross=np.fft.irfft(np.fft.rfft(ref,n)*np.fft.rfft(q[::-1],n),n)[len(q)-1:len(ref)]
    points=np.argsort(cross)[-12:]; best=(0,0)
    for i in points:
        r=ref[i:i+len(q)]
        if len(r)!=len(q):continue
        r=r-r.mean(); score=float(r@q/(np.linalg.norm(r)*np.linalg.norm(q)+1e-9))
        best=max(best,(score,(int(i)-origin)/2000))
    return best


def main(url):
    info=json.loads(proc.run(['yt-dlp','--no-playlist','-f','bestvideo[vcodec^=avc1][protocol^=m3u8]+bestaudio[protocol^=m3u8]','--dump-single-json',url],capture_output=True,check=True,timeout=60).stdout)
    formats=info['requested_formats']; print('Selected:',[(f['format_id'],f['protocol']) for f in formats],flush=True)
    with TemporaryDirectory(prefix='shared-hls-',dir=os.environ['TMPDIR']) as td:
        root=Path(td)
        inputs,master=prepare_capture_input([f['url'] for f in formats],[f['protocol'] for f in formats],root)
        cmd=capture_command(inputs,root,0,offset=0,shared_hls=True)
        archive=root/'a000_000000.ts'; reference=root/'reference.mp4'; preview=root/'preview.mp4'
        # Bound both real outputs and add an unfiltered source reference to the same invocation.
        for label in ['segment','hls']:
            pos=cmd.index(label)-1;cmd[pos:pos]=['-t','24']
        cmd+=['-t','24','-map','0:v:0','-map','0:a:0','-c','copy',str(reference)]
        r=proc.run(cmd,cwd=root,capture_output=True,timeout=90)
        if r.returncode:raise RuntimeError('Shared HLS capture failed (raw URLs omitted).')
        playlist=root/'live.m3u8'
        snapshot=root/'snapshot.m3u8'
        snapshot.write_text(playlist.read_text(encoding='utf-8').rstrip()+'\n#EXT-X-ENDLIST\n',encoding='utf-8')
        r=proc.run(['ffmpeg','-v','error','-y','-i',str(snapshot),'-c','copy',str(preview)],capture_output=True,timeout=35)
        if r.returncode:raise RuntimeError('Preview did not decode.')
        vr,ar=video(reference),audio(reference)
        streaminfo=['-show_entries','stream=codec_type,start_time,avg_frame_rate']
        rs={s['codec_type']:s for s in probe(reference,streaminfo)['streams']}
        def start(s,k):return float(s[k]['start_time'])
        fps_num,fps_den=map(int,rs['video']['avg_frame_rate'].split('/'));fps=fps_num/fps_den
        for out in [archive,preview]:
            vv,aa=video(out),audio(out)
            ss={s['codec_type']:s for s in probe(out,streaminfo)['streams']}
            v0=next(i for i in range(min(len(vv)-6,len(vr)-6)) if np.array_equal(vr[i:i+6],vv[:6]))
            for second in (1,8,16):
                confidence,a0=match_audio(ar,aa,second)
                assert confidence>.80,confidence
                residual=(start(ss,'audio')-start(ss,'video'))-(start(rs,'audio')-start(rs,'video'))+v0/fps-a0
                print(out.name,second,'s: match',round(confidence,3),'extra audio delay (ms)',round(residual*1000),flush=True)
                assert abs(residual)<.12,residual

if __name__=='__main__':main(sys.argv[1])
