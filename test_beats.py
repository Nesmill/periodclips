import unittest, importlib.util

class BeatTests(unittest.TestCase):
    def b(self):
        self.assertIsNotNone(importlib.util.find_spec('beats'), 'Beat detection is not implemented')
        import beats; return beats
    def test_laughter_in_transcript_is_detected(self):
        b=self.b(); f={'rms_db':-18,'peak_db':-2,'zcr':0.12,'flux':0.4,'flat':[1.0,1.4,1.9,1.2]}
        beat=b.classify([{'start':0,'end':3,'text':'jajajaja no puede ser'}],f)
        self.assertEqual(beat['dominant'],'risa')
    def test_argument_cues_and_energy(self):
        b=self.b(); f={'rms_db':-11,'peak_db':-0.4,'zcr':0.18,'flux':0.9,'flat':[2.0,2.6,1.1,3.0]}
        beat=b.classify([{'start':0,'end':3,'text':'¡No es verdad! ¿Por qué tú dijiste eso de mí?'}],f)
        self.assertEqual(beat['dominant'],'pelea')
        self.assertGreater(beat['scores']['pelea'],beat['scores']['calma'])
    def test_reveal_phrases(self):
        b=self.b(); f={'rms_db':-20,'peak_db':-4,'zcr':0.08,'flux':0.3,'flat':[1.0]*4}
        beat=b.classify([{'start':0,'end':4,'text':'Te voy a decir una cosa que nadie sabe.'}],f)
        self.assertEqual(beat['dominant'],'revelacion')
    def test_scores_serialise_with_numpy_inputs(self):
        b=self.b(); import numpy as np, json
        f={'rms_db':np.float64(-20.5),'peak_db':np.float64(-4),'zcr':np.float64(.1),'flux':np.float64(.4),'flat':[1.0]}
        beat=b.classify([{'start':0,'end':2,'text':'jajaja'}],f)
        json.dumps(beat)          # must not raise: the sidecar write depends on it
        self.assertIsInstance(beat['scores']['risa'],float)
    def test_calm_anchor_is_not_a_beat(self):
        b=self.b(); f={'rms_db':-34,'peak_db':-20,'zcr':0.04,'flux':0.1,'flat':[1.0]*4}
        beat=b.classify([{'start':0,'end':4,'text':'Bueno, aquí estamos esperando.'}],f)
        self.assertEqual(beat['dominant'],'calma')
        self.assertFalse(beat['worth_clipping'])

class PrefTests(unittest.TestCase):
    def p(self):
        import prefs; return prefs
    def test_rejections_lower_that_beat_bias(self):
        p=self.p(); st=p.blank()
        for _ in range(6): st=p.record(st,'pelea','solo',20,False)
        for _ in range(4): st=p.record(st,'risa','solo',20,True)
        self.assertLess(p.bias_for(st,'pelea','solo',20), p.bias_for(st,'risa','solo',20))
    def test_no_data_means_neutral_bias(self):
        p=self.p(); self.assertAlmostEqual(p.bias_for(p.blank(),'risa','wide',30),1.0)
    def test_length_target_follows_kept_clips(self):
        p=self.p(); st=p.blank()
        for d in (22,24,26): st=p.record(st,'risa','solo',d,True)
        self.assertGreater(p.target_length(st),20)
        self.assertLess(p.target_length(st),30)
    def test_summary_reports_strongest_signal(self):
        p=self.p(); st=p.blank()
        for _ in range(5): st=p.record(st,'risa','solo',20,True)
        for _ in range(3): st=p.record(st,'pelea','wide',50,False)
        s=p.summary(st)
        self.assertEqual(s['best_beat'],'risa')
        self.assertIn('Prefiere',s['line'])

if __name__=='__main__': unittest.main()
