"""
Unit tests for the pluggable context connectors.

These are platform-independent: connectors are exercised with a tiny fake
database and a temporary meetings directory, so no real DB, audio, or LLM is
needed.

    python3 -m unittest discover -s tests -p 'test_*.py'
"""

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from clipboardcop import connectors
from clipboardcop.connectors import ConnectorDeps, ContextBundle, cap_text
from clipboardcop.db.database import ClipboardEntry, CommandEntry


class _FakeDB:
    """Minimal stand-in for Database with just the methods connectors call."""

    def __init__(self, entries=None, commands=None):
        self._entries = entries or []
        self._commands = commands or []
        self.last_entry_limit = None
        self.last_command_limit = None

    def get_recent_entries(self, limit=50, **kw):
        self.last_entry_limit = limit
        return self._entries[:limit]

    def get_entry_by_id(self, entry_id):
        return next((e for e in self._entries if e.id == entry_id), None)

    def get_recent_commands(self, limit=50, **kw):
        self.last_command_limit = limit
        return self._commands[:limit]

    def get_command_by_id(self, entry_id):
        return next((c for c in self._commands if c.id == entry_id), None)


class TestRegistry(unittest.TestCase):
    def test_builtin_connectors_registered(self):
        ids = {c.id for c in connectors.list_connectors()}
        self.assertIn("clipboard", ids)
        self.assertIn("commands", ids)
        self.assertIn("meetings", ids)

    def test_get_connector_and_unknown(self):
        self.assertIsNotNone(connectors.get_connector("clipboard"))
        self.assertIsNone(connectors.get_connector("does-not-exist"))

    def test_register_makes_new_source_discoverable(self):
        class DummyConnector(connectors.ContextConnector):
            id = "dummy-test"
            label = "Dummy"

            def build_context(self, deps, params):
                return ContextBundle(title="Dummy", text="hi")

        try:
            connectors.register(DummyConnector())
            self.assertIn("dummy-test", {c.id for c in connectors.list_connectors()})
            self.assertEqual(
                connectors.get_connector("dummy-test").build_context(None, {}).text, "hi")
        finally:
            connectors._REGISTRY.pop("dummy-test", None)


class TestCapText(unittest.TestCase):
    def test_cap_truncates_and_notes(self):
        out = cap_text("x" * 100, limit=10)
        self.assertTrue(out.startswith("x" * 10))
        self.assertIn("truncated", out)

    def test_cap_passthrough_when_short(self):
        self.assertEqual(cap_text("short", limit=100), "short")


class TestClipboardConnector(unittest.TestCase):
    def _entries(self):
        return [
            ClipboardEntry(id=1, content_type="text", text_content="hello world",
                           timestamp=datetime(2026, 7, 16, 9, 0)),
            ClipboardEntry(id=2, content_type="image", image_path="images/a.png",
                           timestamp=datetime(2026, 7, 16, 9, 5)),
        ]

    def test_build_context_recent(self):
        deps = ConnectorDeps(db=_FakeDB(entries=self._entries()))
        b = connectors.get_connector("clipboard").build_context(deps, {"limit": 20})
        self.assertIn("hello world", b.text)
        self.assertIn("[image]", b.text)
        self.assertEqual(b.meta["count"], 2)

    def test_build_context_by_ids(self):
        deps = ConnectorDeps(db=_FakeDB(entries=self._entries()))
        b = connectors.get_connector("clipboard").build_context(deps, {"ids": [1]})
        self.assertIn("hello world", b.text)
        self.assertNotIn("[image]", b.text)
        self.assertEqual(b.meta["count"], 1)

    def test_default_limit_is_ten(self):
        db = _FakeDB(entries=self._entries())
        connectors.get_connector("clipboard").build_context(ConnectorDeps(db=db), {})
        self.assertEqual(db.last_entry_limit, connectors.DEFAULT_ITEM_LIMIT)
        self.assertEqual(connectors.DEFAULT_ITEM_LIMIT, 10)

    def test_list_items(self):
        deps = ConnectorDeps(db=_FakeDB(entries=self._entries()))
        items = connectors.get_connector("clipboard").list_items(deps, limit=10)
        self.assertEqual(items[0].id, "1")
        self.assertIn("hello world", items[0].label)


class TestCommandsConnector(unittest.TestCase):
    def _commands(self):
        return [
            CommandEntry(id=1, command_text="git status", exit_code=0, working_dir="/repo"),
            CommandEntry(id=2, command_text="ls -la", exit_code=2, working_dir=None, run_count=3),
        ]

    def test_build_context_recent(self):
        deps = ConnectorDeps(db=_FakeDB(commands=self._commands()))
        b = connectors.get_connector("commands").build_context(deps, {})
        self.assertIn("$ git status", b.text)
        self.assertIn("exit 0", b.text)
        self.assertIn("/repo", b.text)
        self.assertEqual(b.meta["count"], 2)

    def test_build_context_by_ids(self):
        deps = ConnectorDeps(db=_FakeDB(commands=self._commands()))
        b = connectors.get_connector("commands").build_context(deps, {"ids": [2]})
        self.assertIn("ls -la", b.text)
        self.assertNotIn("git status", b.text)

    def test_default_limit_is_ten(self):
        db = _FakeDB(commands=self._commands())
        connectors.get_connector("commands").build_context(ConnectorDeps(db=db), {})
        self.assertEqual(db.last_command_limit, connectors.DEFAULT_ITEM_LIMIT)


class TestMeetingsConnector(unittest.TestCase):
    def test_build_context_reads_named_transcript(self):
        from clipboardcop.config import Config
        with tempfile.TemporaryDirectory() as d:
            mdir = Path(d) / "meetings"
            mdir.mkdir()
            (mdir / "2026-07-16 09-30 Standup.txt").write_text(
                "Me: hello team\nOthers: hi", encoding="utf-8")
            with mock.patch.object(Config, "MEETINGS_DIR", mdir):
                deps = ConnectorDeps(db=None)
                b = connectors.get_connector("meetings").build_context(
                    deps, {"ids": ["2026-07-16 09-30 Standup.txt"]})
                self.assertIn("hello team", b.text)
                self.assertIn("Standup", b.title)

    def test_build_context_multiple_transcripts(self):
        from clipboardcop.config import Config
        with tempfile.TemporaryDirectory() as d:
            mdir = Path(d) / "meetings"
            mdir.mkdir()
            (mdir / "a.txt").write_text("first meeting notes", encoding="utf-8")
            (mdir / "b.txt").write_text("second meeting notes", encoding="utf-8")
            with mock.patch.object(Config, "MEETINGS_DIR", mdir):
                b = connectors.get_connector("meetings").build_context(
                    ConnectorDeps(db=None), {"ids": ["a.txt", "b.txt"]})
                self.assertIn("first meeting notes", b.text)
                self.assertIn("second meeting notes", b.text)
                self.assertIn("2 transcripts", b.title)
                self.assertEqual(b.meta["names"], ["a.txt", "b.txt"])

    def test_build_context_blocks_path_traversal(self):
        from clipboardcop.config import Config
        with tempfile.TemporaryDirectory() as d:
            mdir = Path(d) / "meetings"
            mdir.mkdir()
            with mock.patch.object(Config, "MEETINGS_DIR", mdir):
                deps = ConnectorDeps(db=None)
                b = connectors.get_connector("meetings").build_context(
                    deps, {"ids": ["../../etc/passwd"]})
                # basename() collapses the traversal; the file won't exist here.
                self.assertIn("not found", b.text)


if __name__ == "__main__":
    unittest.main()
