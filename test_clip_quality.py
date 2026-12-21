import unittest
import numpy as np
import hype
from editorial import caption_ass_timed


def fixture(opening='Watch me jump this bridge!', closing='I fell off the bridge and died!', gap=0):
    return [dict(start=0,end=3,text=opening),
            dict(start=3+gap,end=10+gap,text='My bike has just enough speed to clear the bridge.'),
            dict(start=10+gap,end=13+gap,text=closing)]


class ClipQualityTests(unittest.TestCase):
    def select(self, speech, **kwargs):
        from clip_quality import select
        return select(speech, 40, **kwargs)['clips']

    def test_loud_unresolved_question_is_not_a_clip(self):
        speech=fixture('Where is the locker?', 'Maybe try looking in the other room?')
        self.assertEqual(self.select(speech, curve=np.ones(400)), [])

    def test_complete_reversal_has_a_source_grounded_title_and_no_trailing_talk(self):
        speech=fixture() + [dict(start=13.5,end=17,text='Anyway, let us queue up again.')]
        clip,=self.select(speech)
        self.assertGreaterEqual(clip['viral_score'], 8)
        self.assertEqual(clip['segments'][-1]['end'], '00:00:13.000')
        self.assertEqual(clip['closing_line'], speech[2]['text'])
        self.assertIn(clip['on_screen_title_hook'], speech[0]['text'])
        self.assertEqual(len(clip['on_screen_title_hook'].split()), 5)
        self.assertTrue(clip['hook_extraction_teaser']['use_teaser'])

    def test_greeting_and_unrelated_context_do_not_qualify(self):
        for opening in ('Yo chat! Watch me jump this bridge!', 'Like I said earlier, watch me jump this bridge!', 'Watch me do it again!'):
            with self.subTest(opening=opening):
                self.assertEqual(self.select(fixture(opening)), [])

    def test_more_editorial_formats_in_english_and_spanish(self):
        cases = [
            ('Why does bread go stale?', 'Bread loses its soft texture as starch changes.', 'Bread goes stale because the starch recrystallizes.', 'Question / Answer'),
            ('The time I missed my flight!', 'I ran for the flight without checking the gate.', 'It turned out the flight had left yesterday.', 'Story / Twist'),
            ('Everyone thinks this microphone is expensive.', 'The microphone looks like the one in that studio.', 'The truth is the microphone cost ten dollars.', 'Reveal / Surprise'),
            ('No estoy de acuerdo con prohibir los teléfonos.', 'Los teléfonos pueden distraer en el salón.', 'Mi punto es que los teléfonos también sirven para aprender.', 'Debate / Counterpoint'),
            ('Tres pasos para preparar café.', 'Primero, pesa el café. Segundo, calienta el agua.', 'Por último, vierte el agua sobre el café.', 'Practical Steps'),
            ('I tried to make pancakes without a pan.', 'The pancakes stuck to the only plate I had.', 'The punchline is that the pancakes had a better plate than I did.', 'Joke / Punchline'),
            ('This race comes down to the final lap.', 'I saved my boost for the race.', 'I won the race by half a second!', 'Clutch / Payoff'),
        ]
        for opening, middle, closing, trigger in cases:
            with self.subTest(trigger=trigger):
                speech=fixture(opening,closing)
                speech[1]['text']=middle
                clip,=self.select(speech)
                self.assertEqual(clip['trigger_type'], trigger)
                self.assertEqual(clip['closing_line'], closing)

    def test_same_topic_question_is_not_enough_without_an_answer(self):
        speech=fixture('Why does bread go stale?', 'Bread is just really interesting.')
        speech[1]['text']='I bought bread earlier today.'
        self.assertEqual(self.select(speech, curve=np.ones(400)), [])

    def test_context_window_needs_a_new_payoff(self):
        self.assertEqual(self.select(fixture(), fresh_after=13), [])
        self.assertEqual(len(self.select(fixture(), fresh_after=11)), 1)

    def test_gap_removed_and_final_length_checked(self):
        clip,=self.select(fixture(gap=6))
        self.assertEqual(len(clip['segments']), 2)
        self.assertTrue(12 <= clip['estimated_duration_seconds'] <= 58)
        speech=fixture(); speech[-1]['end']=11
        self.assertEqual(self.select(speech), [])

    def test_hype_uses_own_chunk_time_origin(self):
        curve=np.zeros(100); curve[20]=0.9
        self.assertEqual(hype.score_window(curve, 55, 59, origin=60)['peak'], 0)
        self.assertEqual(hype.score_window(curve, 60, 65, origin=60)['hook'], 0.9)

    def test_banner_is_visible_during_opening_with_source_and_captions(self):
        ass=caption_ass_timed(fixture(), 13, 'source', title='Watch me jump this bridge!')
        self.assertIn('0:00:00.00,0:00:02.50,Hook',ass)
        self.assertIn('Style: Hook,',ass)
        self.assertIn('Fuente: source',ass)
        self.assertIn('I fell off the bridge and died!',ass)
