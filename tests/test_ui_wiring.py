"""Static wiring checks for the web UI (stdlib only): python3 -m unittest tests.test_ui_wiring"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "clipboardcop" / "web"
APP = (WEB / "app.py").read_text()
JS = (WEB / "static" / "script.js").read_text()
HTML = (WEB / "templates" / "index.html").read_text()
ROUTES = ["overview", "clipboard", "commands", "meetings", "summaries", "chat", "settings"]


def server_routes():
    """[(regex, {methods})] from @self.app.route(...) decorators in app.py."""
    out = []
    for path, methods in re.findall(r"route\(\s*'([^']+)'\s*,\s*methods=\[([^\]]+)\]", APP):
        rx = re.sub(r"<[^>]+>", "[^/]+", path)
        out.append((re.compile("^" + rx + "$"), set(re.findall(r"'(\w+)'", methods))))
    return out


def js_paths():
    """Every /api/... literal in script.js with ${...} and ?query stripped."""
    paths = set()
    for lit in re.findall(r"[`\"'](/api/[^`\"']*)[`\"']", JS):
        lit = re.sub(r"\$\{[^}]*\}", "x", lit).split("?")[0]
        if lit.endswith("/"):
            lit += "x"  # base URL later joined with a filename
        paths.add(lit)
    return paths


class UiWiring(unittest.TestCase):
    def test_endpoints_exist(self):
        routes = server_routes()
        self.assertGreater(len(routes), 40)
        for p in js_paths():
            self.assertTrue(any(rx.match(p) for rx, _ in routes), f"no route for {p}")

    def test_api_helper_methods_match(self):
        routes = server_routes()
        calls = re.findall(r"api\(\s*\"(GET|POST|DELETE)\"\s*,\s*[`\"](/api/[^`\"]*)[`\"]", JS)
        self.assertGreater(len(calls), 30)
        for method, lit in calls:
            p = re.sub(r"\$\{[^}]*\}", "x", lit).split("?")[0]
            self.assertTrue(any(rx.match(p) and method in m for rx, m in routes), f"{method} {p}")

    def test_ids_exist_in_html(self):
        ids = set(re.findall(r'\bid="([^"]+)"', HTML))
        used = set(re.findall(r"""["']((?:app|ov|cb|cmd|mt|sm|ch|st|dlg)-[\w-]+)["']""", JS))
        self.assertGreater(len(used), 60)
        self.assertEqual(sorted(used - ids), [])
        used |= set(re.findall(r"\$\(\s*[\"']([\w-]+)[\"']\s*\)", JS))
        self.assertEqual(sorted(used - ids), [])

    def test_routes_and_nav(self):
        for r in ROUTES:
            self.assertIn(f'id="view-{r}"', HTML)
            self.assertIn(f'href="#{r}"', HTML)
        self.assertIn('const ROUTES = [' + ", ".join(f'"{r}"' for r in ROUTES) + "]", JS)

    def test_no_external_assets(self):
        for name, text in (("html", HTML), ("js", JS), ("css", (WEB / "static" / "style.css").read_text())):
            bad = re.findall(r"""(?:src|href)=["']https?://|url\(\s*["']?https?://|@import|fetch\(\s*["']https?://""", text)
            self.assertEqual(bad, [], f"external asset in {name}")

    def test_icon_buttons_labelled_and_icons_defined(self):
        for m in re.finditer(r"<button[^>]*class=\"icon-btn[^>]*>", HTML):
            self.assertIn("aria-label=", m.group(0))
            self.assertIn("title=", m.group(0))
        symbols = set(re.findall(r'<symbol id="(i-[\w-]+)"', HTML))
        used = set(re.findall(r'#(i-[\w-]+)"', HTML)) | {"i-" + n for n in re.findall(r"ico\(\"([\w-]+)\"\)", JS)}
        used |= {"i-" + n for n in re.findall(r"ibtn\([^)]*?\"[^\"]+\",\s*\"[^\"]+\",\s*\"([\w-]+)\"", JS)}
        used |= {"i-" + n for n in re.findall(r"ico\(dark \? \"(\w+)\" : \"(\w+)\"\)", JS) for n in n}
        self.assertEqual(sorted(used - symbols), [])


if __name__ == "__main__":
    unittest.main()
