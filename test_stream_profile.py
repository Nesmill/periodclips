import unittest
import numpy as np
from stream_profile import detect, reality_lead


def lines(*texts):
    return [dict(start=4*i,end=4*i+3,text=t) for i,t in enumerate(texts)]


class StreamProfileTests(unittest.TestCase):
    def test_profile_follows_source_not_language_or_last_session(self):
        self.assertEqual(detect('LA MANSIÓN VIP TEMPORADA 2 | DÍA 12', [])['kind'],'reality')
        self.assertEqual(detect('Grand Theft Auto VI | misión final', [])['kind'],'gaming')
        self.assertEqual(detect('Spanish cooking tutorial', lines('En mi casa hay tres ventanas.'))['kind'],'general')
        self.assertEqual(detect('', lines('La gala de nominación empieza.', 'Los nominados están en la sala.', 'Cada participante vota.'))['kind'],'reality')

    def test_quiet_result_with_visible_context_qualifies_for_review(self):
        hit=reality_lead(lines('La votación de esta noche cerró.', 'Ana y Luis son los dos nominados.', 'La eliminada es Ana.', 'No me lo esperaba.'),24)
        self.assertEqual(hit['label'],'Resultado o anuncio')
        self.assertEqual(hit['at'],8)
        self.assertIsNone(reality_lead(lines('La votación de esta noche cerró.', 'La eliminada es...'),24))

    def test_resolution_in_dialogue_finds_social_beat_without_camera_cut(self):
        hit=reality_lead(lines('No respetaste el acuerdo del equipo.', 'Sí me molestó que cambiaras el acuerdo.', 'Te pido disculpas por romper el acuerdo.', 'Acepto tus disculpas.'),24)
        self.assertEqual(hit['label'],'Disculpa o reconciliación')

    def test_overlapping_filler_or_promotions_do_not_win_on_volume(self):
        self.assertIsNone(reality_lead(lines('Yo te dije.', 'Yo te dije.', 'Sí, sí, sí.', '¡Regalo mil pesos!', '¡Escucha!'),24,curve=np.ones(240)))

    def test_old_payoff_is_not_repeated_on_next_chunk(self):
        self.assertIsNone(reality_lead(lines('La votación de esta noche cerró.', 'Ana y Luis son los dos nominados.', 'La eliminada es Ana.', 'No me lo esperaba.'),24,fresh_after=12))

    def test_question_and_topic_switch_do_not_become_elimination(self):
        self.assertIsNone(reality_lead(lines('¿La eliminada es Ana?', 'Nadie dijo quién va a salir.', 'Luego iremos a cenar.'),24))
        self.assertIsNone(reality_lead(lines('La votación empieza mañana.', 'La ganadora es quien cocine mejor.', 'Puede ser.'),24))

    def test_challenge_and_reveal_require_specific_result_and_reaction(self):
        hit=reality_lead(lines('El reto de cocina vale mil puntos.', 'El equipo azul terminó el reto.', 'El equipo azul ganó el reto.', '¡Lo logramos!'),24)
        self.assertEqual(hit['label'],'Desenlace de un reto')
        hit=reality_lead(lines('Todos pensaban que la carta era para Ana.', 'La carta seguía cerrada en la mesa.', 'La verdad es que la carta era para Luis.', 'No me lo esperaba.'),24)
        self.assertEqual(hit['label'],'Revelación y reacción')
