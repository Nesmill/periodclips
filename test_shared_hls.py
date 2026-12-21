import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from autoclips import prepare_capture_input, capture_command

class SharedHLSTests(unittest.TestCase):
    def test_hls_uses_one_input_and_no_guessed_offset(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)
            source,master=prepare_capture_input(['https://example.test/v.m3u8','https://example.test/a.m3u8'],['m3u8_native']*2,path)
            self.assertEqual(source,[str(master)])
            self.assertIn('URI="https://example.test/a.m3u8"',master.read_text())
            cmd=capture_command(source,path,0,offset=0,shared_hls=True)
            self.assertEqual(cmd.count('-i'),1)
            self.assertEqual(cmd.count('0:a:0'),2)
            self.assertNotIn('-af',cmd)
            self.assertIn('-protocol_whitelist',cmd)

    def test_mixed_protocol_preserves_direct_inputs(self):
        urls=['https://example.test/v.m3u8','https://example.test/audio.m4a']
        self.assertEqual(prepare_capture_input(urls,['m3u8_native','https'],Path('.')),(urls,None))

    def test_refuses_manifest_injection(self):
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                prepare_capture_input(['https://example.test/v.m3u8','https://example.test/a.m3u8\n#EXTM3U'],['m3u8_native']*2,Path(folder))
