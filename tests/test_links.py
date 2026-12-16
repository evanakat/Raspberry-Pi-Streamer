import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import links  # noqa: E402
import webremote  # noqa: E402


class NormalizeTest(unittest.TestCase):
    def test_adds_https(self):
        self.assertEqual(links.normalize_url("  example.com/live  "), "https://example.com/live")

    def test_keeps_http_and_https(self):
        self.assertEqual(links.normalize_url("http://a.example/x?y=1"), "http://a.example/x?y=1")
        self.assertEqual(links.normalize_url("https://a.example"), "https://a.example")

    def test_rejects(self):
        for bad in ["", "   ", "javascript:alert(1)", "file:///etc/passwd", "ftp://a.example",
                    "not a link", "https://", "hello", "chrome://settings", None, "a" * 3000]:
            with self.subTest(bad=bad), self.assertRaises(links.LinkError):
                links.normalize_url(bad)


class SavedLinksTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sites.json")
        with open(self.path, "w") as f:
            json.dump({"_help": "keep me", "sites": [
                {"name": "ESPN Watch", "url": "https://www.espn.com/watch/", "category": "Live sports"}]}, f)

    def tearDown(self):
        self.dir.cleanup()

    def data(self):
        with open(self.path) as f:
            return json.load(f)

    def test_add_then_update_by_name(self):
        entry, how = links.add_link("My stream", "example.com/game", path=self.path)
        self.assertEqual(how, "added")
        self.assertEqual(entry, {"name": "My stream", "url": "https://example.com/game"})
        _, how = links.add_link("my STREAM", "https://example.com/other", path=self.path)
        self.assertEqual(how, "updated")
        d = self.data()
        self.assertEqual(d["_help"], "keep me")
        self.assertEqual([s["url"] for s in d["sites"]],
                         ["https://www.espn.com/watch/", "https://example.com/other"])

    def test_update_keeps_category(self):
        links.add_link("ESPN Watch", "https://www.espn.com/watch/live", path=self.path)
        self.assertEqual(self.data()["sites"][0]["category"], "Live sports")

    def test_default_name_is_host(self):
        entry, _ = links.add_link("", "https://www.example.org/x", path=self.path)
        self.assertEqual(entry["name"], "example.org")

    def test_saved_links_are_menu_tiles(self):
        links.add_link("Two", "two.example", path=self.path)
        self.assertEqual([s["name"] for s in links.list_links(self.path)], ["ESPN Watch", "Two"])

    def test_remove(self):
        links.add_link("Two", "two.example", path=self.path)
        links.remove_link("two", path=self.path)
        self.assertEqual(len(self.data()["sites"]), 1)
        with self.assertRaises(links.LinkError):
            links.remove_link("nope", path=self.path)

    def test_wont_remove_last(self):
        with self.assertRaises(links.LinkError):
            links.remove_link("ESPN Watch", path=self.path)

    def test_broken_json_is_not_overwritten(self):
        with open(self.path, "w") as f:
            f.write("{oops")
        with self.assertRaises(links.LinkError):
            links.add_link("x", "x.example", path=self.path)
        with open(self.path) as f:
            self.assertEqual(f.read(), "{oops")

    def test_missing_file_is_created(self):
        os.unlink(self.path)
        links.add_link("x", "x.example", path=self.path)
        self.assertEqual(self.data()["sites"], [{"name": "x", "url": "https://x.example"}])


class OpenTest(unittest.TestCase):
    def test_open_then_take_once(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "kiosk", "open-url")
            restarts = []
            url = links.open_link("example.com/a", state_file=state, restart=lambda: restarts.append(1))
            self.assertEqual(url, "https://example.com/a")
            self.assertEqual(restarts, [1])
            self.assertEqual(links.take_pending(state), "https://example.com/a")
            self.assertIsNone(links.take_pending(state))

    def test_take_ignores_bad_file(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "open-url")
            with open(state, "w") as f:
                f.write("javascript:alert(1)")
            self.assertIsNone(links.take_pending(state))
            self.assertFalse(os.path.exists(state))


class WebRemoteLinkTest(unittest.TestCase):
    def test_parse(self):
        kind, arg = webremote.parse_command({"link": {"url": "example.com"}})
        self.assertEqual((kind, arg), ("link", {"url": "https://example.com", "name": "", "save": False, "open": True}))
        kind, arg = webremote.parse_command({"link": {"url": "https://e.example", "save": True, "name": "E"}})
        self.assertTrue(arg["save"])
        self.assertEqual(webremote.parse_command({"forget": "E"}), ("forget", "E"))

    def test_parse_rejects(self):
        for bad in [{"link": "https://e.example"}, {"link": {"url": "file:///x"}},
                    {"link": {"url": "e.example", "extra": 1}}, {"link": {"url": "e.example", "save": "yes"}},
                    {"link": {"url": "e.example", "open": False}}, {"forget": ""}, {"forget": 3}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                webremote.parse_command(bad)

    def test_use_link(self):
        calls = []

        class FakeLinks:
            def add_link(self, name, url):
                calls.append(("add", name, url))
                return {"name": name or "e.example", "url": url}, "added"

            def list_links(self):
                return [{"name": "e.example", "url": "https://e.example"}]

            def open_link(self, url):
                calls.append(("open", url))
                return url

        r = webremote.use_link({"url": "https://e.example", "name": "", "save": True, "open": True}, FakeLinks())
        self.assertEqual(calls, [("add", "", "https://e.example"), ("open", "https://e.example")])
        self.assertEqual(r["saved"], "added")
        self.assertEqual(r["opened"], "https://e.example")


if __name__ == "__main__":
    unittest.main()
