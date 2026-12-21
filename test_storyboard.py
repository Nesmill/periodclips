"""Edit decisions from the transcript: sentence-boundary snapping, dead-air
removal and a cut list. Everything stays inside one source window — it never
reorders distant scenes, so the result still means what was said in order.
"""
import unittest

class StoryboardTests(unittest.TestCase):
    def s(self):
        import storyboard; return storyboard
    def test_start_snaps_back_to_sentence_beginning(self):
        s=self.s(); speech=[{'start':10.0,'end':13.0,'text':'Uno'},{'start':13.2,'end':18.0,'text':'Dos'}]
        a,b=s.snap_bounds(speech,13.9,17.0)
        self.assertEqual(a,13.2)   # not mid-sentence
        self.assertEqual(b,18.0)
    def test_long_pause_becomes_a_jump_cut(self):
        s=self.s(); speech=[{'start':0,'end':3,'text':'A'},{'start':9,'end':12,'text':'B'}]
        cuts=s.build_cuts(speech,0,12,max_pause=1.2,keep_pause=0.3)
        self.assertEqual(len(cuts),2)
        self.assertAlmostEqual(cuts[0][1]-cuts[0][0],3.15,places=2)
        self.assertAlmostEqual(cuts[1][0],8.85,places=2)
    def test_no_pause_keeps_single_cut(self):
        s=self.s(); speech=[{'start':0,'end':3,'text':'A'},{'start':3.4,'end':6,'text':'B'}]
        self.assertEqual(s.build_cuts(speech,0,6),[(0.0,6.0)])
    def test_caption_remap_follows_cuts(self):
        e=self.s(); speech=[{'start':0,'end':3,'text':'A'},{'start':9,'end':12,'text':'B'}]
        items=e.remap(speech,[(0,3.15),(8.85,12)])
        # Caption starts when the phrase does (0.15 s into the second cut), not at the cut head.
        self.assertAlmostEqual(items[1]['start'],3.30,places=2)
        self.assertAlmostEqual(items[1]['end'],6.30,places=2)
    def test_output_duration_is_sum_of_cuts(self):
        e=self.s(); self.assertAlmostEqual(e.total([(0,3.15),(8.85,12)]),6.3,places=2)

if __name__=='__main__': unittest.main()
