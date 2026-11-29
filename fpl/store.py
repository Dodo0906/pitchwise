"""Your edits (odds, overrides, settings, planned team).

Local mode: saved to data/overrides.json.
Website mode (PITCHWISE_WEB=1): kept per visitor in the browser session and mirrored to that visitor's
browser storage by the app, so friends using the same site never see or overwrite each other's edits.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "overrides.json"
SECTIONS = ("settings", "player", "player_odds", "fixture", "team", "solver", "odds", "leagues", "draft")


def is_web() -> bool:
    return os.environ.get("PITCHWISE_WEB", "").strip() in ("1", "true", "yes")


def _session():
    import streamlit as st
    return st.session_state


def load() -> dict:
    ov = {}
    if is_web():
        ov = copy.deepcopy(_session().get("_ov") or {})
    elif PATH.exists():
        try:
            ov = json.loads(PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            ov = {}
    for k in SECTIONS:
        ov.setdefault(k, {})
    return ov


def save(ov: dict) -> None:
    if is_web():
        _session()["_ov"] = copy.deepcopy(ov)
        return
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(ov, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, PATH)


def prune(d):
    """Drop empty dicts / None values recursively."""
    if isinstance(d, dict):
        out = {k: prune(v) for k, v in d.items()}
        return {k: v for k, v in out.items() if v not in (None, {}, [])}
    return d
