import unittest
class SilenceTests(unittest.TestCase):
    def s(self):
        import storyboard; return storyboard
    def test_silences_become_removed_gaps(self):
        s=self.s()
        cuts=s.cuts_around_silences(20.0,[(5.0,8.0)])
        self.assertEqual(cuts,[(0.0,5.2),(7.8,20.0)])
    def test_tiny_gap_is_kept_to_avoid_choppiness(self):
        s=self.s()
        self.assertEqual(s.cuts_around_silences(10.0,[(4.0,4.3)]),[(0.0,10.0)])
    def test_leading_silence_and_pad_clamped(self):
        s=self.s()
        cuts=s.cuts_around_silences(10.0,[(0.0,3.0)])
        self.assertEqual(cuts,[(2.8,10.0)])
    def test_silence_parser_reads_ffmpeg_report(self):
        s=self.s()
        log='[silencedetect @ 0x1] silence_start: 12.5\n[silencedetect @ 0x1] silence_end: 15.25 | silence_duration: 2.75\n'
        self.assertEqual(s.parse_silences(log),[(12.5,15.25)])
if __name__=='__main__': unittest.main()
