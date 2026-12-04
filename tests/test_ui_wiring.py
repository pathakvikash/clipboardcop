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


def normalise(lit):
    return re.sub(r"\$\{[^}]*\}", "x", lit).split("?")[0]


def server_handlers():
    """{route path literal: handler source} sliced between @self.app.route decorators."""
    parts = re.split(r"(?=@self\.app\.route\()", APP)
    out = {}
    for part in parts[1:]:
        m = re.match(r"@self\.app\.route\(\s*'([^']+)'", part)
        out[m.group(1)] = part
    return out


def js_post_payloads():
    """[(path, {keys})] for api("POST", path, {literal}) calls with a plain object literal."""
    out = []
    for path, body in re.findall(r"api\(\s*\"POST\"\s*,\s*([`\"][^`\"]+[`\"])\s*,\s*\{([^}]*)\}", JS):
        keys = set(re.findall(r"(?:^|,)\s*(\w+)\s*(?::|(?=,|$))", body))
        out.append((normalise(path.strip("`\"")), keys))
    return out


# Keys app.py reads but the UI deliberately does not send (all optional server-side).
OPTIONAL_SERVER_KEYS = {"/api/meetings/record/start": {"name"}}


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

    def test_raw_fetch_calls_match(self):
        """Raw fetch() of an /api path with no options object is a GET: the route must allow it."""
        routes = server_routes()
        calls = re.findall(r"fetch\(\s*`(/api/[^`]*)`\s*(,|\))", JS)
        self.assertGreaterEqual(len(calls), 3)
        for lit, after in calls:
            self.assertEqual(after, ")", f"fetch({lit}) has options: check its method here")
            p = normalise(lit)
            self.assertTrue(any(rx.match(p) and "GET" in m for rx, m in routes), f"GET {p}")

    def test_every_server_route_is_used_by_the_ui(self):
        used = [re.compile("^" + re.sub(r"<[^>]+>", "[^/]+", p) + "$") for p in js_paths()]
        for path in server_handlers():
            if path == "/":
                continue
            probe = re.sub(r"<[^>]+>", "x", path)
            self.assertTrue(any(rx.match(probe) for rx in used), f"UI never calls {path}")

    def test_post_payload_keys_match_server(self):
        handlers = server_handlers()
        by_path = {re.sub(r"<[^>]+>", "x", k): v for k, v in handlers.items()}
        payloads = js_post_payloads()
        self.assertGreaterEqual(len(payloads), 8)
        for path, sent in payloads:
            src = by_path[path]
            read = set(re.findall(r"data\.get\(\s*'(\w+)'", src)) | set(re.findall(r"data\['(\w+)'\]", src))
            read |= set(re.findall(r"'(\w+)' in data", src))
            missing_on_server = sent - read
            unsent = read - sent - OPTIONAL_SERVER_KEYS.get(path, set())
            self.assertEqual((sorted(missing_on_server), sorted(unsent)), ([], []), f"payload keys for {path}")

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

    def test_skip_link_and_hash_guard(self):
        self.assertIn('href="#app-main"', HTML)
        self.assertRegex(HTML, r'id="app-main"[^>]*tabindex="-1"')
        self.assertRegex(JS, r"skip-link[^\n]*preventDefault\(\)[^\n]*\$\(\"app-main\"\)\.focus\(\)")
        self.assertRegex(JS, r'addEventListener\("hashchange", onHashChange\)')
        self.assertRegex(JS, r"function onHashChange\(\)[^}]*ROUTES\.includes\(r\)\) showRoute")

    def test_stale_async_results_are_dropped(self):
        self.assertRegex(JS, r'info\.resultId === "dlg-result"\) stopPolling')
        self.assertEqual(len(re.findall(r"stopViewerPolls\(\)", JS)), 3)  # definition, openViewer, explainText
        self.assertIn('withLoading("dlg-explain"', JS)
        self.assertIn("gen !== chatGen", JS)
        self.assertIn("chatGen++", JS)

    def test_theme_applied_before_paint_and_mic_default(self):
        head = HTML.split("</head>")[0]
        self.assertIn('localStorage.getItem("clipboardcop-theme")', head.split("style.css")[0])
        self.assertIn("let micOk = false;", JS)
        self.assertNotIn("micOk = true", JS)
        self.assertIn('currentRoute === "meetings"', JS)

    def test_dialog_dom_order_matches_visual_order(self):
        self.assertNotIn("reverse", HTML)
        for d in ("dlg-confirm", "dlg-prompt"):
            seg = HTML.split(f'id="{d}"')[1].split("</dialog>")[0]
            self.assertLess(seg.index("data-dlg-cancel"), seg.index('value="ok"'))

    def test_control_borders_have_strong_token(self):
        css = (WEB / "static" / "style.css").read_text()
        self.assertEqual(css.count("--border-strong:"), 3)  # light, dark, auto-dark
        self.assertIn("border: 1px solid var(--border-strong)", css)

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
