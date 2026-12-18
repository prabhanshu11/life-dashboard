"""Exercise · Future shape: the run-time vocabulary the page groups videos by.

The vocabulary is DATA, not code: a JSON file outside the repo ($EXERCISE_VOCAB, default
~/.local/share/life-dashboard/exercise-vocab.json). Shape:
  {"version": "v1", "context": "free text for the tagger",
   "facets": [{"key": "for", "label": "...", "lens": true, "stateful": true, "max": 3, "hint": "...",
               "states": {"on": "...", "off": "..."},
               "items": [{"slug": "topic-a", "label": "Topic A", "hint": "...", ...}]}]}
Unknown keys are passed through to the page. `context` and every `hint` are for the tagger only:
public_vocab() strips them. No file (or a broken one) = no shape: load_vocab() returns None.
This module must not import the pipeline.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

VOCAB_PATH = Path(os.environ.get("EXERCISE_VOCAB",
                                 str(Path.home() / ".local/share/life-dashboard/exercise-vocab.json")))
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
FACET_RE = re.compile(r"^[a-z][a-z0-9_]{0,19}$")
DEFAULT_MAX = 3
STATE_VALUES = ("on", "off")

_cache: dict = {"key": None, "vocab": None}


def _clean(raw) -> dict | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("facets"), list):
        return None
    facets, seen_keys = [], set()
    for f in raw["facets"]:
        if not isinstance(f, dict) or not isinstance(f.get("key"), str) or not FACET_RE.match(f["key"]):
            continue
        if f["key"] in seen_keys:
            continue
        seen_keys.add(f["key"])
        items, seen = [], set()
        for it in f.get("items") if isinstance(f.get("items"), list) else []:
            if isinstance(it, dict) and isinstance(it.get("slug"), str) and SLUG_RE.match(it["slug"]) \
                    and it["slug"] not in seen:
                seen.add(it["slug"])
                items.append(it)
        facets.append({**f, "items": items})
    out = dict(raw)
    out["facets"] = facets
    out["version"] = str(raw.get("version") or "")
    return out


def load_vocab(path: Path | str | None = None) -> dict | None:
    """The cleaned vocabulary, or None (missing, unreadable, not JSON, no facets list). Never raises.
    Re-read only when the file's mtime/size changes. Returns a copy: callers may change it."""
    p = Path(path or VOCAB_PATH)
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
        if _cache["key"] != key:
            _cache["vocab"] = _clean(json.loads(p.read_text()))
            _cache["key"] = key
    except (OSError, ValueError, TypeError):
        _cache["key"], _cache["vocab"] = None, None
        return None
    return copy.deepcopy(_cache["vocab"])


def facet_max(facet: dict) -> int:
    try:
        return max(0, int(facet.get("max", DEFAULT_MAX)))
    except (TypeError, ValueError):
        return DEFAULT_MAX


def public_vocab(vocab: dict | None) -> dict | None:
    """A deep copy for the page: no top-level `context`, no `hint` at facet or item level."""
    if vocab is None:
        return None
    out = copy.deepcopy(vocab)
    out.pop("context", None)
    for f in out.get("facets") or []:
        f.pop("hint", None)
        for it in f.get("items") or []:
            it.pop("hint", None)
    return out


def find_facet(vocab: dict | None, key: str) -> dict | None:
    for f in (vocab or {}).get("facets") or []:
        if f.get("key") == key:
            return f
    return None
