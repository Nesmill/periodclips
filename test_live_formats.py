import os, time, unittest
from pathlib import Path
from unittest.mock import patch
os.environ['CLIP_DATA'] = str(Path(os.environ['TMPDIR']) / 'clip-studio-formats-test')
import app

class LiveFormats(unittest.TestCase):
    def test_separate_video_and_audio_are_both_passed_to_ffmpeg(self):
        rid='formats_test'
        with app.db() as c:
            c.execute('INSERT OR REPLACE INTO recordings VALUES(?,?,?,?,?)',(rid,'https://youtube.com/watch?v=test',time.time(),'conectando',None))
        class Result:
            returncode=0
            stdout='https://example.test/video.m3u8\nhttps://example.test/audio.m3u8\n'
            stderr=''
        class Process:
            def wait(self): return 0
        with patch.object(app.subprocess,'run',return_value=Result()), patch.object(app.subprocess,'Popen',return_value=Process()) as popen:
            app.work(rid,'https://youtube.com/watch?v=test')
        cmd=popen.call_args.args[0]
        self.assertIn('https://example.test/video.m3u8',cmd)
        self.assertIn('https://example.test/audio.m3u8',cmd)
        self.assertIn('1:a:0',cmd)

if __name__=='__main__': unittest.main()
