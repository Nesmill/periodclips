import unittest
import numpy as np
import review_lane as r

class ReviewLaneTests(unittest.TestCase):
    def test_playlist_uses_exact_fragment_and_in_segment_position(self):
        playlist='#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n'+''.join(f'#EXTINF:2.0,\npreview_002_{i:06d}.m4s\n' for i in range(20,32))
        init, items=r.parse_playlist(playlist,2)
        self.assertEqual(init,'init.mp4')
        chosen,offset=r.marker_window(items,25,1.25)
        self.assertEqual(chosen[0][0],21)
        self.assertAlmostEqual(offset,9.25)
        with self.assertRaises(ValueError):r.marker_window(items,25,2.9)
        with self.assertRaises(ValueError):r.marker_window(items,10,0)
        self.assertEqual(r.parse_playlist(playlist,3)[1],[])

    def test_scout_requires_both_sustained_visual_change_and_reaction(self):
        rng=np.random.default_rng(6)
        base=rng.integers(40,140,(54,96),dtype=np.uint8)
        frames=np.repeat(base[None],120,axis=0)
        for i in range(58,65):frames[i]=np.roll(base,9*(i-57),axis=1)
        audio=np.zeros(600); audio[285:315]=.9
        hit=r.scout(frames,audio)
        self.assertIsNotNone(hit)
        self.assertTrue(27<=hit['at']<=33)
        self.assertIsNone(r.scout(frames,np.zeros(600)))
        self.assertIsNone(r.scout(np.repeat(base[None],120,axis=0),audio))
        one_cut=np.concatenate((frames[:58],np.repeat(np.roll(base,9,axis=1)[None],62,axis=0)))
        self.assertIsNone(r.scout(one_cut,audio))
