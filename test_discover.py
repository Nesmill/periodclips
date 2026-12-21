"""Discovery, the learning loop and the viral render (PeriodClips «Descubrir»)."""
import os, tempfile, unittest, time, json
from pathlib import Path
os.environ.setdefault('CLIP_DATA', tempfile.mkdtemp(prefix='clip-tests-', dir=tempfile.gettempdir()))
import discover, learn, reframe, editorial


class ParseTests(unittest.TestCase):
    def test_sources_are_recognised_and_lookalikes_refused(self):
        self.assertEqual(discover.parse_source('https://www.twitch.tv/illojuan')['kind'], 'twitch_channel')
        self.assertEqual(discover.parse_source('https://www.twitch.tv/illojuan/clips')['value'], 'illojuan')
        self.assertEqual(discover.parse_source('https://www.twitch.tv/directory/category/grand-theft-auto-vi/clips?range=24hr'),
                         {'kind': 'twitch_category', 'value': 'grand-theft-auto-vi', 'label': 'Twitch · grand theft auto vi'})
        self.assertEqual(discover.parse_source('https://www.youtube.com/@KaiCenat/videos')['value'], '@KaiCenat')
        self.assertEqual(discover.parse_source('https://www.youtube.com/results?search_query=gta+6+clips')['value'], 'gta 6 clips')
        self.assertEqual(discover.parse_source('gta 6')['kind'], 'youtube_search')
        for bad in ('https://www.youtube.com/watch?v=abc', 'https://evil.com/twitch.tv/x', 'https://user:pw@www.twitch.tv/x', ''):
            with self.assertRaises(ValueError): discover.parse_source(bad)

    def test_twitch_clips_parse_into_candidates(self):
        node = {'clips': {'edges': [{'node': {'slug': 'Abc-1', 'title': 'gta 6 borrado', 'viewCount': 74457, 'durationSeconds': 23,
                'createdAt': '2026-11-20T10:00:00Z', 'language': 'ES', 'thumbnailURL': 'https://x/t.jpg',
                'broadcaster': {'login': 'illojuan', 'displayName': 'IlloJuan'}, 'game': {'name': 'Grand Theft Auto VI'}}}, {'node': {}}]}}
        [c] = discover.parse_twitch_clips(node)
        self.assertEqual((c['key'], c['url'], c['creator'], c['language'], c['views'], c['duration'], c['signal']),
                         ('twitch:Abc-1', 'https://clips.twitch.tv/Abc-1', 'illojuan', 'es', 74457, 23.0, 'twitch_top'))
        from datetime import datetime, timezone
        self.assertEqual(c['created_at'], datetime(2026, 11, 20, 10, tzinfo=timezone.utc).timestamp())

    def test_replay_window_follows_the_heatmap_not_the_intro(self):
        heat = [{'start_time': i * 6.0, 'end_time': (i + 1) * 6.0, 'value': v} for i, v in
                enumerate([1.0, .2, .2, .3, .5, .9, 1.0, .8, .3, .2] + [.1] * 90)]
        w = discover.replay_window(heat, 600)
        self.assertEqual(w['peak'], 39.0)
        self.assertLessEqual(w['start'], 30.0); self.assertGreaterEqual(w['end'], 48.0)
        self.assertLessEqual(w['end'] - w['start'], 50)
        self.assertIsNone(discover.replay_window([], 600))

    def test_hook_is_a_real_peak_after_the_opening(self):
        hop = 0.1
        curve = [0.1] * 200; curve[150] = 0.9
        h = discover.pick_hook(curve, hop, 20.0)
        self.assertEqual(h['peak'], 15.0); self.assertLess(h['end'] - h['start'], 3.1)
        early = [0.1] * 200; early[20] = 0.9
        self.assertIsNone(discover.pick_hook(early, hop, 20.0))       # already the opening
        self.assertIsNone(discover.pick_hook([0.1] * 200, hop, 20.0))  # nothing stands out
        self.assertIsNone(discover.pick_hook(curve[:60], hop, 6.0))    # too short to reprise

    def test_hook_text_is_truthful(self):
        item = {'platform': 'twitch', 'title': 'gta 6 borrado', 'creator': 'illojuan'}
        self.assertEqual(discover.hook_text(item, []), 'gta 6 borrado')
        auto = {'platform': 'twitch', 'title': 'Grand Theft Auto VI clip at 6h21m17s', 'creator': 'x'}
        self.assertEqual(discover.hook_text(auto, [{'start': 1, 'end': 3, 'text': 'madre mía qué ha pasado'}], peak=2), 'madre mía qué ha pasado')
        speech = [{'start': 0, 'end': 2, 'text': 'hola'}, {'start': 9, 'end': 12, 'text': 'no me lo puedo creer lo ha borrado todo'}]
        self.assertEqual(discover.hook_text({'platform': 'twitch', 'title': 'lol', 'creator': 'x'}, speech, peak=10),
                         'no me lo puedo creer lo ha borrado todo')
        self.assertEqual(discover.hook_text({'platform': 'youtube', 'title': 'VIDEO LARGO'}, speech, peak=10),
                         'no me lo puedo creer lo ha borrado todo')
        self.assertIn('@illojuan', discover.credit({'platform': 'twitch', 'creator': 'illojuan', 'creator_name': 'illojuan'}))
        self.assertIn('Créditos: @illojuan en Twitch', discover.post_caption({'platform': 'twitch', 'creator': 'illojuan', 'category': 'GTA VI'}, 'x'))


class LearnTests(unittest.TestCase):
    def c(self, **kw):
        base = {'platform': 'twitch', 'creator': 'illojuan', 'category': 'GTA VI', 'language': 'es', 'duration': 23,
                'signal': 'twitch_top', 'views': 10000, 'created_at': 1_000_000 - 10 * 3600}
        base.update(kw); return base

    def test_fresh_state_ranks_by_popularity_only(self):
        s = learn.blank(); now = 1_000_000
        hot = learn.score(s, self.c(views=50000), now); cold = learn.score(s, self.c(views=500), now)
        self.assertGreater(hot['score'], cold['score']); self.assertEqual(hot['reasons'], [])

    def test_reviews_move_a_creator_but_one_click_does_not(self):
        s = learn.blank(); now = 1_000_000
        learn.review(s, self.c(), 'delete')
        self.assertEqual(learn.score(s, self.c(), now)['reasons'], [])     # thin evidence: neutral
        for _ in range(4): learn.review(s, self.c(), 'delete')
        for _ in range(5): learn.review(s, self.c(creator='rubius'), 'keep')
        a, b = learn.score(s, self.c(), now), learn.score(s, self.c(creator='rubius'), now)
        self.assertGreater(b['score'], a['score'])
        self.assertTrue(any('Creador rubius' == r['feature'] and r['x'] > 1 for r in b['reasons']))

    def test_audience_results_compare_to_your_own_median_and_can_be_corrected(self):
        s = learn.blank()
        for i, v in enumerate([1000, 1200, 800]):
            learn.result(s, self.c(creator=f'c{i}'), v, f'clip{i}')
        s, w = learn.result(s, self.c(creator='hit'), 8000, 'hit1')
        self.assertGreater(w, 1.9)
        pos = s['features']['creator:hit']['pos']
        s, w2 = learn.result(s, self.c(creator='hit'), 1000, 'hit1')         # corrected number replaces the old one
        self.assertLess(abs(w2), 0.5)
        self.assertLess(s['features']['creator:hit']['pos'], pos)
        self.assertEqual(len([r for r in s['results'] if r['clip'] == 'hit1']), 1)


class RenderPieces(unittest.TestCase):
    def test_audience_peak_wins_over_audio_peak(self):
        import viral
        curve = [0.1] * 200
        curve[150] = 0.9
        item = {'window': {'start': 100, 'peak': 107, 'strength': 0.7}}
        self.assertEqual(viral.choose_hook(item, curve, 20)['peak'], 7)
        self.assertEqual(viral.choose_hook({}, curve, 20)['peak'], 15)

    def test_vertical_source_is_not_recropped(self):
        import viral
        from unittest.mock import patch
        from types import SimpleNamespace
        with patch.object(viral, '_run', return_value=SimpleNamespace(stdout='{"streams":[{"width":1080,"height":1920}]}')):
            [seg] = viral.choose_framing('vertical.mp4', 10)
        self.assertEqual(seg['mode'], 'native')
        graph, _ = reframe.ffmpeg_graph([seg], 'x.ass')
        self.assertIn('scale=720:1280:force_original_aspect_ratio=decrease', graph)
        self.assertNotIn('crop=', graph)

    def test_stack_layout_puts_the_facecam_on_top_and_the_game_below(self):
        seg = {'start': 0, 'end': 5, 'mode': 'overlay', 'rect': (0, 0, 1920, 1080), 'cam': (1500, 700, 400, 360),
               'game': (0, 0, 1480, 832), 'layout': 'stack'}
        graph, _ = reframe.ffmpeg_graph([seg], 'x.ass')
        self.assertIn(f'y={reframe.STACK_CAM_Y}', graph); self.assertIn(f'overlay=0:{reframe.STACK_GAME_Y}', graph)
        self.assertLess(reframe.STACK_CAM_Y + reframe.CAM_H, reframe.STACK_GAME_Y)

    def test_teaser_snaps_outward_to_complete_words(self):
        import viral
        speech=[{'words':[{'start':3.8,'end':4.3,'text':'hola'},{'start':5.6,'end':6.3,'text':'mundo'}]}]
        hook=viral.snap_hook({'start':4,'end':6,'peak':5},speech,10)
        self.assertEqual((hook['start'],hook['end']),(3.8,6.3))

    def test_word_highlight_follows_the_reordered_timeline(self):
        import storyboard
        speech=[{'start':4,'end':6,'text':'hola mundo','words':[{'start':4.2,'end':4.5,'text':'hola'}, {'start':4.7,'end':5.3,'text':'mundo'}, {'start':5.4,'end':5.4,'text':'x'}]}]
        mapped=storyboard.remap(speech,[(4,6),(0,6)])
        self.assertAlmostEqual(mapped[0]['words'][0]['start'],.2)
        self.assertAlmostEqual(mapped[1]['words'][0]['start'],6.2)
        self.assertEqual(len(mapped[0]['words']),2)
        ass=editorial.caption_ass_viral(mapped,8,'@creator','hook')
        self.assertIn(r'{\1c&H95E241&}hola{\1c&HFFFFFF&} mundo',ass)
        self.assertIn('0:00:00.20,0:00:00.50',ass)

    def test_viral_captions_carry_hook_and_credit(self):
        ass = editorial.caption_ass_viral([{'start': 0, 'end': 2, 'text': 'hola'}], 10, '@IlloJuan · twitch.tv/illojuan', 'GTA 6 BORRADO')
        self.assertIn('Style: Top,', ass); self.assertIn(',Top,,0,0,0,,GTA 6 BORRADO', ass)
        self.assertIn('@IlloJuan · twitch.tv/illojuan', ass); self.assertNotIn('CLIP / STUDIO', ass)
        self.assertIn('0:00:10.00,Top', ass)                                # hook stays on the whole clip


if __name__ == '__main__':
    unittest.main()
