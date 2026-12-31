import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from infinito_builder import i18n
from infinito_builder.web import make_app

LOCALE = Path(__file__).resolve().parents[1] / "src" / "infinito_builder" / "locale"
SCHEMA = [{"name": "name", "help": "Name", "type": "string"}]
LANGUAGES = {
    "en": {"name": "English", "native": "English", "direction": "ltr"},
    "de": {"name": "German", "native": "Deutsch", "direction": "ltr"},
    "ar": {"name": "Arabic", "native": "العربية", "direction": "rtl"},
}
STRING = r'((?:"(?:[^"\\]|\\.)*"(?:\n|\Z))+)'
ENTRY = re.compile(rf'^msgctxt "builder:([^"]+)"\nmsgid {STRING}msgstr {STRING}', re.M)
PLACEHOLDER = re.compile(r"\{\w+\}")


def joined(lines):
    return "".join(json.loads(line) for line in lines.splitlines())


def faults(text, source):
    entries = {key: (joined(msgid), joined(msgstr)) for key, msgid, msgstr in ENTRY.findall(text)}
    found = sorted(entries.keys() ^ source.keys())
    for key in entries.keys() & source.keys():
        msgid, msgstr = entries[key]
        if msgid != source[key]:
            found.append(key)
        elif msgstr and sorted(PLACEHOLDER.findall(msgstr)) != sorted(PLACEHOLDER.findall(msgid)):
            found.append(key)
    return found


def get(app, path):
    status = {}
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": path, "CONTENT_TYPE": "", "CONTENT_LENGTH": "0",
               "wsgi.input": io.BytesIO()}
    data = b"".join(app(environ, lambda s, h: status.update(code=s)))
    return status["code"], data.decode("utf-8")


class CatalogTest(unittest.TestCase):
    def test_every_key_has_a_sound_entry_in_every_catalog(self):
        source = yaml.safe_load((LOCALE / "builder.yml").read_text(encoding="utf-8"))
        catalogs = sorted(LOCALE.glob("*/LC_MESSAGES/builder.po"))
        self.assertGreater(len(catalogs), 100)
        self.assertNotIn(i18n.SOURCE, [po.parts[-3] for po in catalogs])
        for po in catalogs:
            text = po.read_text(encoding="utf-8")
            self.assertEqual(faults(text, source), [], po)
            self.assertIn(f'"Language: {po.parts[-3]}\\n"', text, po)

    def test_a_translation_is_sound_while_it_keeps_the_placeholders(self):
        source = {"a": "Invalid: {field}"}
        entry = 'msgctxt "builder:a"\nmsgid "Invalid: {field}"\nmsgstr '
        for msgstr, expected in (
            ('""\n', []),
            ('"{field} ist falsch"\n', []),
            ('""\n"Falsch: "\n"{field}"\n', []),
            ('"Falsch"\n', ["a"]),
            ('"Falsch: {feld}"\n', ["a"]),
        ):
            with self.subTest(msgstr=msgstr):
                self.assertEqual(faults(entry + msgstr, source), expected)
        self.assertEqual(faults(entry + '""\n', {"a": "Other"}), ["a"])
        self.assertEqual(faults("", source), ["a"])


class RenderTest(unittest.TestCase):
    def test_an_empty_msgstr_renders_the_source_string(self):
        app = make_app("/nonexistent", SCHEMA, None, LANGUAGES)
        code, page = get(app, "/de/")
        self.assertEqual(code, "200 OK")
        self.assertIn('<html lang="de" dir="ltr">', page)
        self.assertIn("<h1>Make your app Infinito.Nexus compatible</h1>", page)
        self.assertIn('<button type="submit">Build role</button>', page)
        self.assertIn('action="/de/render"', page)

    def test_every_language_is_served_with_its_direction_and_hreflang(self):
        app = make_app("/nonexistent", SCHEMA, None, LANGUAGES)
        _, page = get(app, "/ar/")
        self.assertIn('<html lang="ar" dir="rtl">', page)
        for code in [*LANGUAGES, "x-default"]:
            self.assertIn(f'hreflang="{code}"', page)
        self.assertIn('<html lang="en" dir="ltr">', get(app, "/")[1])
        self.assertEqual(get(app, "/xx/")[0], "404 Not Found")

    def test_a_filled_catalog_entry_renders_the_translation(self):
        with tempfile.TemporaryDirectory() as tmp:
            locale = Path(tmp)
            shutil.copy(LOCALE / "builder.yml", locale / "builder.yml")
            po = locale / "de" / "LC_MESSAGES" / "builder.po"
            po.parent.mkdir(parents=True)
            po.write_text(
                'msgid ""\nmsgstr ""\n"Language: de\\n"\n\n'
                'msgctxt "builder:form.submit"\nmsgid "Build role"\nmsgstr "Rolle "\n"bauen"\n\n'
                '#, fuzzy\nmsgctxt "builder:page.heading"\nmsgid "Make your app Infinito.Nexus compatible"\n'
                'msgstr "Unreviewed"\n\n'
                'msgctxt "other:site.name"\nmsgid "Infinito.Nexus Builder"\nmsgstr "Wrong domain"\n',
                encoding="utf-8",
            )
            app = make_app("/nonexistent", SCHEMA, None, LANGUAGES, locale)
            _, page = get(app, "/de/")
            self.assertIn('<button type="submit">Rolle bauen</button>', page)
            self.assertIn("<h1>Make your app Infinito.Nexus compatible</h1>", page)
            self.assertIn("<title>Infinito.Nexus Builder</title>", page)
            self.assertIn('<button type="submit">Build role</button>', get(app, "/")[1])


if __name__ == "__main__":
    unittest.main()
