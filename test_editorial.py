import unittest, importlib.util
class EditorialTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('editorial'),'Editorial tools are not implemented')
        import editorial; return editorial
    def test_captions_use_only_selected_audio_window(self):
        e=self.module(); speech=[{'start':0,'end':5,'text':'Outside before'},{'start':6,'end':10,'text':'Estas son las palabras reales.'},{'start':25,'end':28,'text':'Outside after'}]
        ass=e.caption_ass(speech,6,12,'YouTube · sourceid')
        self.assertIn('Estas son las palabras reales.',ass)
        self.assertNotIn('Outside',ass)
        self.assertIn('0:00:00.00',ass)
    def test_ass_injection_cannot_change_caption_style(self):
        e=self.module();ass=e.caption_ass([{'start':0,'end':3,'text':r'{\an8}Hola <script>'}],0,3,'Source')
        self.assertNotIn(r'{\an8}',ass)
    def test_cosmetic_edits_do_not_pass_originality_review(self):
        r=self.module().review_record('https://youtube.com/watch?v=abcdefghijk',True)
        self.assertFalse(r['originality_verified']);self.assertFalse(r['auto_publish']);self.assertEqual(r['status'],'needs_editorial_review')
    def test_duplicate_text_normalizes_unicode_punctuation_and_spacing(self):
        e=self.module();self.assertTrue(e.duplicate_text('¿Qué pasó? La verdad: eso no fue así.','QUE PASO la verdad eso no fue asi'))
        self.assertFalse(e.duplicate_text('Este es un tema distinto sobre una canción','Hoy aprendimos a cocinar un plato nuevo'))
if __name__=='__main__': unittest.main()
