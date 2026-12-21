import unittest, importlib.util
from pathlib import Path

class AutoClips(unittest.TestCase):
    def load(self):
        self.assertIsNotNone(importlib.util.find_spec('autoclips'), 'Automatic pipeline is not implemented')
        import autoclips
        return autoclips
    def test_cross_boundary_candidate_preserves_context(self):
        a=self.load()
        speech=[{'start':52,'end':58,'text':'¿Por qué tú dijiste eso de mí? Yo no te dije nada.'}, {'start':60,'end':68,'text':'No es verdad, mira lo que pasó. ¡No puede ser! ¿Qué tú dices?'}, {'start':69,'end':76,'text':'Te voy a decir la verdad, eso no fue así.'}]
        c=a.choose_candidate(speech,120)
        self.assertIsNotNone(c)
        self.assertLess(c['start'],60)
        self.assertGreater(c['end'],60)
    def test_candidate_does_not_cut_long_speech_segment_to_meet_limit(self):
        a=self.load()
        long=[{'start':0,'end':80,'text':'¿Por qué no es verdad? Te voy a decir la verdad, no puede ser, eso no fue así. '*5}]
        self.assertIsNone(a.choose_candidate(long,90))
    def test_silence_is_not_a_clip(self):
        self.assertIsNone(self.load().choose_candidate([],120))
    def test_deletion_requires_success_and_neighbor_context(self):
        a=self.load()
        rows=[{'name':'a','status':'done'}, {'name':'b','status':'error'}, {'name':'c','status':'done'}, {'name':'d','status':'done'}]
        self.assertEqual(a.deletable_chunks(rows),[])
        rows[1]['status']='done'
        self.assertEqual(a.deletable_chunks(rows),['a','b'])
    def test_prune_never_deletes_a_playlist_segment(self):
        import tempfile, os
        from pathlib import Path
        mod=self.load()
        d=Path(tempfile.mkdtemp()); (d/'live.m3u8').write_text('#EXTM3U\n#EXTINF:2,\npreview_000_000001.ts\n')
        old=d/'preview_000_000000.ts'; old.write_bytes(b'x'); kept=d/'preview_000_000001.ts'; kept.write_bytes(b'x')
        os.utime(old,(0,0)); os.utime(kept,(0,0))
        removed=mod.prune_previews(d,min_age=60)
        self.assertEqual(removed,1); self.assertTrue(kept.exists()); self.assertFalse(old.exists())
    def test_capture_maps_audio_and_shared_preview(self):
        a=self.load(); cmd=a.capture_command(['https://v.test','https://a.test'],Path('output'),0)
        self.assertIn('1:a:0',cmd);self.assertIn('hls',cmd);self.assertIn('60',cmd)
        self.assertIn(str(Path('output')/'live.m3u8'),cmd)
        self.assertIn(str(Path('output')/'a000_%06d.ts'),cmd)
        self.assertIn('fmp4',cmd);self.assertIn('init.mp4',cmd);self.assertIn('aac',cmd);self.assertIn('copy',cmd)
    def test_prune_keeps_fmp4_init_and_listed_segments(self):
        import tempfile, os
        from pathlib import Path
        mod=self.load()
        d=Path(tempfile.mkdtemp())
        (d/'live.m3u8').write_text('#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:2,\npreview_000_000001.m4s\n')
        init=d/'init.mp4'; init.write_bytes(b'x')
        old=d/'preview_000_000000.m4s'; old.write_bytes(b'x')
        kept=d/'preview_000_000001.m4s'; kept.write_bytes(b'x')
        for f in (init,old,kept): os.utime(f,(0,0))
        removed=mod.prune_previews(d,min_age=60)
        self.assertEqual(removed,1); self.assertTrue(init.exists()); self.assertTrue(kept.exists()); self.assertFalse(old.exists())
    def test_plain_conversation_still_yields_a_candidate(self):
        a=self.load()
        speech=[{'start':i*2.0,'end':i*2.0+1.8,'text':'estabamos hablando de la casa y lo que paso ayer con la gente'} for i in range(20)]
        cand=a.choose_candidate(speech,60)
        self.assertIsNotNone(cand); self.assertGreaterEqual(cand['words'],25)
    def test_pdt_offset_uses_program_date_time(self):
        a = self.load()
        v = '#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-11-18T15:24:18.179+00:00\n'
        s = '#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-11-18T15:24:20.179+00:00\n'
        self.assertAlmostEqual(a._pdtime(s) - a._pdtime(v), 2.0, places=3)
        original = a._first_chunk
        a._first_chunk = lambda url, limit=8192: v if url == 'v' else s
        try:
            self.assertAlmostEqual(a.pdt_offset('v', 'a'), 2.0, places=3)
        finally:
            a._first_chunk = original
    def test_runtime_modules_never_spawn_visible_consoles(self):
        """Every child process must go through proc.run/popen (CREATE_NO_WINDOW).

        A single bare subprocess call flashes a console window from pythonw, and
        the ones that were left (ffprobe in probe/fps_of/media_duration and the
        calibration audio decode) is what popped up during analysis.
        """
        import re as _re
        runtime = ['studio.py', 'autoclips.py', 'reframe.py', 'beats.py', 'storyboard.py',
                   'editorial.py', 'lipsync.py', 'prefs.py', 'clip_quality.py', 'hype.py', 'review_lane.py']
        root = Path(__file__).resolve().parent
        offenders = []
        for name in runtime:
            path = root / name
            if not path.exists():
                continue
            lines = path.read_text(encoding='utf-8').splitlines()
            for i, line in enumerate(lines, 1):
                if _re.search(r'subprocess\.(run|Popen|call|check_output)\s*\(', line):
                    window = ' '.join(lines[i - 1:i + 3])
                    if 'creationflags' not in window:
                        offenders.append(f'{name}:{i}')
        self.assertEqual(offenders, [], f'llamadas sin CREATE_NO_WINDOW: {offenders}')

    def test_capture_shifts_audio_to_match_the_picture(self):
        a = self.load()
        ahead = a.capture_command(['v', 'a'], Path('out'), 0, offset=2.0)
        self.assertIn('-af', ahead)
        self.assertTrue(any(x.startswith('adelay=2000') for x in ahead))
        late = a.capture_command(['v', 'a'], Path('out'), 0, offset=-1.5)
        self.assertTrue(any('atrim=start=1.500' in x for x in late))
        none = a.capture_command(['v', 'a'], Path('out'), 0, offset=0.0)
        self.assertNotIn('-af', none)
    def test_english_conversation_yields_a_candidate(self):
        a=self.load()
        speech=[{'start':i*2.0,'end':i*2.0+1.8,'text':'bro you know what happened last night at the house with everybody there'} for i in range(18)]
        cand=a.choose_candidate(speech,60)
        self.assertIsNotNone(cand); self.assertGreaterEqual(cand['score'],4)
    def test_weak_candidate_is_labelled(self):
        a=self.load()
        speech=[{'start':i*3.0,'end':i*3.0+1.2,'text':'si'} for i in range(14)]
        cand=a.choose_candidate(speech,60)
        if cand: self.assertTrue(cand['reason'].startswith('candidato débil'))

if __name__=='__main__': unittest.main()
