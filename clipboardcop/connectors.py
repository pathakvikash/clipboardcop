"""
Pluggable context connectors for the LLM.

A *connector* knows how to pull context from one source in the app — clipboard
entries, captured shell commands, meeting transcripts — and normalise it into
plain text the LLM can reason over. The chat feature is source-agnostic: it asks
a connector for context by id, then hands that text to the model.

Adding a new context source is deliberately a one-file change: subclass
``ContextConnector``, implement ``build_context`` (and optionally ``list_items``
so the UI can offer a picker), and ``register(MyConnector())``. Nothing in the
routes, the model, or the UI needs to know the new source exists — it shows up
in ``/api/connectors`` automatically. This is the seam that keeps every current
and future source (clipboard / commands / meetings / …) plugged into one chat.

Connectors receive a small ``ConnectorDeps`` bag (currently just the database)
so they stay decoupled from how the web app is wired. Heavy / app-specific
imports (config, meetings) are done lazily inside methods to avoid import
cycles, mirroring the rest of the codebase.
"""

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Prompts must stay bounded so a huge transcript / clipboard history can't blow
# past the model's context window. Connectors cap the text they return.
DEFAULT_CONTEXT_CHARS = 8000

# When the caller doesn't pick specific items, connectors include this many of
# the most recent ones. The UI lets you multi-select to override it.
DEFAULT_ITEM_LIMIT = 10


def cap_text(text: str, limit: int = DEFAULT_CONTEXT_CHARS) -> str:
    """Trim context text to ``limit`` chars, noting the truncation."""
    if text and len(text) > limit:
        return text[:limit].rstrip() + f"\n… [truncated, {len(text) - limit} more chars]"
    return text


@dataclass
class ContextItem:
    """One selectable thing a connector can offer to the UI picker."""
    id: str
    label: str
    sublabel: str = ""


@dataclass
class ContextBundle:
    """Normalised context handed to the LLM."""
    title: str
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ConnectorDeps:
    """What a connector may need from the host app (kept intentionally small)."""
    db: Any = None


class ContextConnector:
    """Base class: pull context from one source and normalise it to text.

    Subclasses set ``id`` / ``label`` / ``description`` and implement
    ``build_context``. Override ``list_items`` when the source has discrete,
    selectable items (entries, commands, transcripts) so the UI can offer a
    picker; leave it as-is for sources that only make sense in bulk.
    """

    id: str = "base"
    label: str = "Base"
    description: str = ""
    supports_items: bool = True

    def list_items(self, deps: ConnectorDeps, limit: int = 50) -> List[ContextItem]:
        """Enumerate selectable items (most recent first). Default: none."""
        return []

    def build_context(self, deps: ConnectorDeps, params: dict) -> ContextBundle:
        """Fetch data per ``params`` and return normalised context.

        Conventions honoured by the built-in connectors:
          * ``params['ids']`` — a list of specific item ids to include (the UI
            supports multi-select), else
          * ``params['limit']`` — how many recent items to include
            (defaults to ``DEFAULT_ITEM_LIMIT``).
        """
        raise NotImplementedError


# ======================================================================
# Registry — connectors register themselves; the app discovers them here
# ======================================================================

_REGISTRY: "Dict[str, ContextConnector]" = {}


def register(connector: ContextConnector) -> ContextConnector:
    """Register a connector by its id (idempotent; last registration wins)."""
    _REGISTRY[connector.id] = connector
    return connector


def get_connector(connector_id: str) -> Optional[ContextConnector]:
    return _REGISTRY.get(connector_id)


def list_connectors() -> List[ContextConnector]:
    return list(_REGISTRY.values())


# ======================================================================
# Built-in connectors
# ======================================================================

class ClipboardConnector(ContextConnector):
    id = "clipboard"
    label = "Clipboard"
    description = "Recent clipboard entries (text and images)."

    def list_items(self, deps: ConnectorDeps, limit: int = 50) -> List[ContextItem]:
        items: List[ContextItem] = []
        for e in deps.db.get_recent_entries(limit=limit):
            if e.content_type == "text":
                label = (e.text_content or "").strip().replace("\n", " ")[:70] or "(empty)"
            else:
                label = f"[image] {os.path.basename(e.image_path or '')}"
            when = e.timestamp.strftime("%Y-%m-%d %H:%M") if e.timestamp else ""
            items.append(ContextItem(id=str(e.id), label=label, sublabel=when))
        return items

    def build_context(self, deps: ConnectorDeps, params: dict) -> ContextBundle:
        ids = params.get("ids")
        if ids:
            entries = [deps.db.get_entry_by_id(int(i)) for i in ids]
            entries = [e for e in entries if e]
        else:
            entries = deps.db.get_recent_entries(
                limit=int(params.get("limit", DEFAULT_ITEM_LIMIT)))
        lines = []
        for i, e in enumerate(entries, 1):
            if e.content_type == "text":
                lines.append(f"{i}. [text] {(e.text_content or '').strip()}")
            else:
                lines.append(f"{i}. [image] {e.image_path or ''}")
        text = "\n".join(lines) or "(no clipboard entries)"
        n = len(entries)
        return ContextBundle(
            title=f"Clipboard — {n} entr{'y' if n == 1 else 'ies'}",
            text=cap_text(text),
            meta={"count": n},
        )


class CommandsConnector(ContextConnector):
    id = "commands"
    label = "Commands"
    description = "Recently captured shell commands."

    def list_items(self, deps: ConnectorDeps, limit: int = 50) -> List[ContextItem]:
        items: List[ContextItem] = []
        for c in deps.db.get_recent_commands(limit=limit):
            sub = f"exit {c.exit_code}" if c.exit_code is not None else ""
            if c.run_count and c.run_count > 1:
                sub = (sub + f" · ×{c.run_count}").strip(" ·")
            items.append(ContextItem(
                id=str(c.id), label=(c.command_text or "").strip()[:70] or "(empty)", sublabel=sub))
        return items

    def build_context(self, deps: ConnectorDeps, params: dict) -> ContextBundle:
        ids = params.get("ids")
        if ids:
            cmds = [deps.db.get_command_by_id(int(i)) for i in ids]
            cmds = [c for c in cmds if c]
        else:
            cmds = deps.db.get_recent_commands(
                limit=int(params.get("limit", DEFAULT_ITEM_LIMIT)))
        lines = []
        for c in cmds:
            meta = []
            if c.exit_code is not None:
                meta.append(f"exit {c.exit_code}")
            if c.working_dir:
                meta.append(c.working_dir)
            suffix = f"    # {', '.join(meta)}" if meta else ""
            lines.append(f"$ {(c.command_text or '').strip()}{suffix}")
        text = "\n".join(lines) or "(no commands captured)"
        return ContextBundle(
            title=f"Commands — {len(cmds)}",
            text=cap_text(text),
            meta={"count": len(cmds)},
        )


class MeetingsConnector(ContextConnector):
    id = "meetings"
    label = "Meetings"
    description = "Saved meeting transcripts."

    def list_items(self, deps: ConnectorDeps, limit: int = 50) -> List[ContextItem]:
        from . import meetings as meetings_mod
        return [
            ContextItem(id=t["name"], label=t["name"],
                        sublabel=f"{round(t.get('size', 0) / 1024, 1)} KB")
            for t in meetings_mod.list_saved_transcripts(limit=limit)
        ]

    def build_context(self, deps: ConnectorDeps, params: dict) -> ContextBundle:
        from .config import Config
        from . import meetings as meetings_mod

        ids = params.get("ids")
        if not ids and params.get("id"):
            ids = [params["id"]]
        if not ids:
            recent = meetings_mod.list_saved_transcripts(
                limit=int(params.get("limit", DEFAULT_ITEM_LIMIT)))
            ids = [t["name"] for t in recent]
        if not ids:
            return ContextBundle(title="Meetings", text="(no saved transcripts)", meta={})

        base = Config.MEETINGS_DIR.resolve()
        blocks, names = [], []
        for name in ids:
            safe = (base / os.path.basename(name)).resolve()
            if safe.parent != base or safe.suffix != ".txt" or not safe.is_file():
                continue
            names.append(safe.name)
            body = safe.read_text(encoding="utf-8", errors="replace")
            # Cap each transcript so one long meeting can't crowd out the rest.
            blocks.append(f"=== {safe.name} ===\n{cap_text(body, 6000)}")
        if not blocks:
            return ContextBundle(title="Meeting", text="(transcript not found)", meta={})
        title = (f"Meeting — {names[0]}" if len(names) == 1
                 else f"Meetings — {len(names)} transcripts")
        return ContextBundle(
            title=title,
            # transcripts run long; allow a bigger overall slice than the default.
            text=cap_text("\n\n".join(blocks), 20000),
            meta={"names": names},
        )


register(ClipboardConnector())
register(CommandsConnector())
register(MeetingsConnector())
