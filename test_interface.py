import re, unittest
from pathlib import Path

ROOT = Path(__file__).parent


class InterfaceTest(unittest.TestCase):
    def test_every_element_the_app_script_uses_exists(self):
        html, js = ((ROOT / f).read_text(encoding='utf-8') for f in ('app.html', 'static/app.js'))
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)), 'duplicated id')
        used = set(re.findall(r"\$\('([\w-]+)'\)(?!\s*\+)", js))
        self.assertGreater(len(used), 100)
        self.assertEqual(used - set(ids), set())

    def test_every_icon_exists(self):
        html, js, director = ((ROOT / f).read_text(encoding='utf-8') for f in ('app.html', 'static/app.js', 'static/director.js'))
        used = set(re.findall(r'href="#i-([\w-]+)"', html + director)) | set(re.findall(r"icon\('([\w-]+)'\)", js))
        self.assertEqual(used - set(re.findall(r'<symbol id="i-([\w-]+)"', html)), set())


if __name__ == '__main__':
    unittest.main()
