import re
import unittest
from html.parser import HTMLParser

from test_web import LANGUAGES, SCHEMA, call, fake_render

from infinito_builder import site
from infinito_builder.web import make_app

NAV = [{"name": "Builder", "url": "https://builder.example.org/"}, {"name": "A <b> & c", "url": "https://a.example.org/?a=1&b=2"}]
COSMOS = {"module": "/_infinito/cdn/roles/sky/latest/js/cosmos.js", "cookie_domain": "example.org", "hotkey": 'a"b'}
STYLED = re.compile("color|background|font|radius|margin|padding|gap|border|shadow|fill|stroke")
DECLARATION = re.compile(r"([a-z-]+)\s*:\s*([^;{}]+)[;}]")


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.found, self.sheets, self.names = [], [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.names.append(tag)
        self.found.append((tag, dict(attrs), tuple(self.names)))
        if tag in ("meta", "link", "input"):
            self.names.pop()

    def handle_endtag(self, tag):
        while self.names and self.names.pop() != tag:
            pass

    def handle_data(self, data):
        if self.names and self.names[-1] == "style":
            self.sheets.append(data)

    def all(self, tag):
        return [attrs for name, attrs, _ in self.found if name == tag]


class SiteTest(unittest.TestCase):
    def page(self, path="/", **settings):
        app = make_app("/nonexistent", SCHEMA, fake_render, LANGUAGES, site=site.Site(**settings))
        code, _, data = call(app, "GET", path)
        self.assertEqual(code, "200 OK")
        return Page(data.decode())

    def test_the_settings_come_from_the_environment(self):
        text = '{"nav": [{"name": "Builder", "url": "https://builder.example.org/"}], "cosmos": {"module": "/c.js", "cookie_domain": "example.org"}}'
        found = site.from_environment({site.VARIABLE: text})
        self.assertEqual(found.nav, NAV[:1])
        self.assertEqual(found.cosmos, {"module": "/c.js", "cookie_domain": "example.org"})
        self.assertEqual(site.from_environment({}), site.Site())

    def test_settings_that_are_wrong_stop_the_start(self):
        for text in ("", "[]", "{", '{"nva": []}', '{"nav": [{"name": "Builder"}]}', '{"nav": [{"name": "x", "url": "javascript:alert(1)"}]}',
                     '{"cosmos": {"module": "/c.js"}}', '{"cosmos": {"module": "https://other.example.org/c.js", "cookie_domain": "a"}}'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, site.VARIABLE):
                site.from_environment({site.VARIABLE: text})

    def test_the_header_holds_the_nav_entries_and_one_slot_for_the_avatar(self):
        shown = self.page(nav=NAV)
        links = [attrs["href"] for tag, attrs, inside in shown.found if tag == "a" and "nav" in inside and "header" in inside]
        self.assertEqual(links, [entry["url"] for entry in NAV])
        slots = [inside for _, attrs, inside in shown.found if attrs.get("class") == "brand-avatar"]
        self.assertEqual([("header" in inside) for inside in slots], [True])
        self.assertEqual(shown.all("b"), [])
        self.assertEqual(self.page().all("nav"), [])

    def test_the_page_works_without_javascript(self):
        shown = self.page(nav=NAV)
        self.assertEqual(shown.all("script"), [])
        self.assertEqual([len(shown.all(tag)) for tag in ("header", "main", "footer", "form", "h1")], [1] * 5)

    def test_the_sky_is_there_only_while_cosmos_is_on(self):
        shown = self.page(cosmos=COSMOS)
        self.assertEqual(shown.all("script"), [{"type": "module", "src": COSMOS["module"]}])
        self.assertEqual(shown.all("cosmos-sky"), [{"cookie-domain": "example.org", "hotkey": 'a"b'}])
        without = self.page()
        self.assertEqual(without.all("script") + without.all("cosmos-sky"), [])

    def test_the_background_is_cleared_only_under_the_full_sky(self):
        for settings in ({}, {"cosmos": COSMOS}):
            sheet = "".join(self.page(**settings).sheets)
            cleared = [selector.strip() for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet) if re.search(r"background[a-z-]*:\s*(none|transparent)", body)]
            self.assertEqual(cleared, ['html[data-cosmos-mode="full"] body'])

    def test_every_style_takes_its_look_from_the_shared_tokens(self):
        for settings in ({}, {"nav": NAV, "cosmos": COSMOS}):
            shown = self.page(**settings)
            self.assertEqual([attrs for _, attrs, _ in shown.found if "style" in attrs], [])
            for name, value in DECLARATION.findall("".join(shown.sheets)):
                with self.subTest(name=name, value=value):
                    self.assertFalse(name.startswith("--"))
                    if STYLED.search(name):
                        self.assertRegex(value, r"^(transparent|var\(--(design|cosmos)-[a-z0-9-]+\))$")

    def test_no_font_is_loaded(self):
        shown = self.page(nav=NAV, cosmos=COSMOS)
        self.assertNotIn("@font-face", "".join(shown.sheets))
        self.assertNotIn("@import", "".join(shown.sheets))


if __name__ == "__main__":
    unittest.main()
