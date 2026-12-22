"""Fetch and cache data from the public FPL API (no login needed)."""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

BASE = "https://fantasy.premierleague.com/api/"
ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path(os.environ.get("PITCHWISE_CACHE_DIR") or ROOT / "data" / "cache")
HEADERS = {"User-Agent": "Mozilla/5.0 (Pitchwise FPL planner)"}
POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}


def _cache_file(key: str) -> Path:
    safe = key.strip("/").replace("/", "_").replace("?", "_").replace("=", "-").replace("&", "_")
    return CACHE_DIR / f"{safe}.json"


def get(path: str, ttl: float | None = 1800, key: str | None = None):
    """GET an API path with an on-disk cache. ttl=None caches forever."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    f = _cache_file(key or path)
    if f.exists() and (ttl is None or time.time() - f.stat().st_mtime < ttl):
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        r = requests.get(BASE + path, headers=HEADERS, timeout=30)
        r.raise_for_status()
        data = r.json()
    except Exception:
        if f.exists():  # offline or API hiccup: fall back to the stale copy
            return json.loads(f.read_text(encoding="utf-8"))
        raise
    # Written to a temporary file first, so a visitor reading at the same moment never sees half a file.
    tmp = f.with_name(f"{f.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, f)
    return data


def clear_cache():
    """Delete cached responses, keeping finished gameweeks (they never change)."""
    if CACHE_DIR.exists():
        for f in CACHE_DIR.glob("*.json"):
            if not f.name.startswith("final_"):
                f.unlink(missing_ok=True)


# --------------------------------------------------------------------------- core

def load_core() -> dict:
    bs, fx = get_many([("bootstrap-static/",), ("fixtures/",)])

    teams = pd.DataFrame(bs["teams"])[["id", "name", "short_name"]].rename(columns={"short_name": "short"})
    events = pd.DataFrame(bs["events"])[["id", "deadline_time", "finished", "data_checked", "is_current", "is_next"]]

    el = pd.DataFrame(bs["elements"])
    tshort = teams.set_index("id")["short"]
    players = pd.DataFrame({
        "id": el["id"],
        "code": el["code"],  # stable across seasons (used to look up past-season numbers)
        "name": el["web_name"],
        "full_name": el["first_name"] + " " + el["second_name"],
        "team": el["team"],
        "team_short": el["team"].map(tshort),
        "pos": el["element_type"].map(POS),
        "price": el["now_cost"] / 10,
        "start_price": (el["now_cost"] - el["cost_change_start"]) / 10,
        "status": el["status"],
        "chance": pd.to_numeric(el["chance_of_playing_next_round"], errors="coerce"),
        "news": el["news"].fillna(""),
        "selected": pd.to_numeric(el["selected_by_percent"], errors="coerce").fillna(0),
        "minutes": el["minutes"],
        "total_points": el["total_points"],
        "join_date": el.get("team_join_date"),
        "pen_order": pd.to_numeric(el.get("penalties_order"), errors="coerce"),
    })
    players = players[players["pos"].notna()].reset_index(drop=True)

    fixtures = pd.DataFrame(fx)
    fixtures = fixtures[fixtures["event"].notna()].copy()
    fixtures["event"] = fixtures["event"].astype(int)
    fixtures = fixtures[["id", "event", "team_h", "team_a", "kickoff_time", "started", "finished",
                         "team_h_score", "team_a_score"]].reset_index(drop=True)

    nxt = events.loc[events["is_next"], "id"]
    cur = events.loc[events["is_current"], "id"]
    current_gw = int(cur.iloc[0]) if len(cur) else 0
    next_gw = int(nxt.iloc[0]) if len(nxt) else min(current_gw + 1, 38)

    return {
        "players": players,
        "teams": teams,
        "events": events,
        "fixtures": fixtures,
        "scoring": bs["game_config"]["scoring"],
        "rules": bs["game_config"]["rules"],
        "chips": bs.get("chips", []),
        "current_gw": current_gw,
        "next_gw": next_gw,
    }


def get_many(calls: list[tuple], workers: int = 8) -> list:
    """Several get() calls at once: (path, ttl, key) tuples, results in the same order."""
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(calls)))) as ex:
        return list(ex.map(lambda c: get(*c), calls))


def load_history(core: dict):
    """Per-player per-gameweek stats for finished gameweeks, plus per-match team xG."""
    events = core["events"]
    players = core["players"].set_index("id")
    done = [ev for ev in events.itertuples() if ev.finished]
    # Downloaded together: one by one this was most of a cold start (finished weeks are then kept for good).
    lives = get_many([(f"event/{ev.id}/live/", None if ev.data_checked else 900,
                       f"final_event_{ev.id}_live" if ev.data_checked else None) for ev in done])
    rows = []
    for ev, live in zip(done, lives):
        for e in live["elements"]:
            st = e["stats"]
            fix_ids = [x["fixture"] for x in e.get("explain", [])]
            rows.append({
                "pid": e["id"], "gw": ev.id,
                "minutes": st["minutes"], "starts": st.get("starts", 0),
                "goals": st["goals_scored"], "assists": st["assists"],
                "cs": st["clean_sheets"], "bonus": st["bonus"], "bps": st["bps"],
                "saves": st["saves"], "dc": st.get("defensive_contribution", 0),
                "yc": st["yellow_cards"], "rc": st["red_cards"],
                "xg": float(st["expected_goals"]), "xa": float(st["expected_assists"]),
                "fixtures": fix_ids,
            })
    hist = pd.DataFrame(rows)
    if hist.empty:
        return hist, pd.DataFrame(columns=["fid", "gw", "home", "away", "xg_h", "xg_a", "g_h", "g_a"])

    # Team xG per finished match = sum of its players' xG (split evenly in double gameweeks).
    h = hist[(hist["xg"] > 0) & hist["pid"].isin(players.index)][["pid", "xg", "fixtures"]]
    h = h[h["fixtures"].str.len() > 0]
    h = h.assign(share=h["xg"] / h["fixtures"].str.len(), team=h["pid"].map(players["team"])).explode("fixtures")
    h["fixtures"] = h["fixtures"].astype(int)
    fx = core["fixtures"].set_index("id")[["team_h", "team_a"]]
    h = h.join(fx, on="fixtures", how="inner")
    h["side"] = np.where(h["team"] == h["team_h"], "h", np.where(h["team"] == h["team_a"], "a", ""))
    xg = h[h["side"] != ""].groupby(["fixtures", "side"])["share"].sum().to_dict()
    fin = core["fixtures"][core["fixtures"]["finished"]]
    matches = pd.DataFrame({
        "fid": fin["id"], "gw": fin["event"], "home": fin["team_h"], "away": fin["team_a"],
        "xg_h": [xg.get((f, "h"), 0.0) for f in fin["id"]],
        "xg_a": [xg.get((f, "a"), 0.0) for f in fin["id"]],
        "g_h": fin["team_h_score"].astype(float), "g_a": fin["team_a_score"].astype(float),
    }).reset_index(drop=True)
    hist = hist.drop(columns=["fixtures"])
    return hist, matches


# --------------------------------------------------------------------------- your team

def _selling_price(buy: float, now: float) -> float:
    """FPL keeps half of any rise (rounded down to 0.1m); falls are passed on in full."""
    b, n = round(buy * 10), round(now * 10)
    return (b + (n - b) // 2) / 10 if n > b else n / 10


def free_transfers(history: dict, next_gw: int, max_ft: int = 5) -> int:
    """Free transfers available for `next_gw`, replayed from the public gameweek history.

    Rules: 1 FT after your first gameweek, +1 each gameweek up to the cap, transfers use them up (extra ones
    cost a hit). In a Wildcard or Free Hit week your banked FTs are kept exactly as they were: none are used
    and none are added (official example: 4 saved before a Free Hit in GW29 -> still 4 in GW30).
    Checked against hit costs: this replays all 1,001 transfer weeks of 168 managers without a mismatch.
    """
    chips = {c["event"]: c["name"] for c in history.get("chips", [])}
    rows = sorted(history.get("current", []), key=lambda r: r["event"])
    if not rows:
        return 1
    first = rows[0]["event"]
    ft = 1
    for r in rows:
        e = r["event"]
        if e == first or e >= next_gw:
            continue
        if chips.get(e) in ("wildcard", "freehit"):
            continue  # frozen: no transfers used, no extra one added
        ft = max(0, ft - r["event_transfers"])
        ft = min(max_ft, ft + 1)
    return ft


def load_entry(team_id: int, core: dict) -> dict:
    players = core["players"].set_index("id")

    def safe(path):
        try:
            return get(path, ttl=300)
        except Exception:  # noqa: BLE001
            return None

    # All at once; the picks are guessed for the current gameweek and fetched again only if that was wrong.
    cg = core["current_gw"]
    with ThreadPoolExecutor(max_workers=4) as ex:
        f_entry = ex.submit(get, f"entry/{team_id}/", 300)
        f_hist = ex.submit(get, f"entry/{team_id}/history/", 300)
        f_tr = ex.submit(safe, f"entry/{team_id}/transfers/")
        f_pk = ex.submit(safe, f"entry/{team_id}/event/{cg}/picks/")
        entry, hist, transfers, picks = f_entry.result(), f_hist.result(), f_tr.result(), f_pk.result()
    gw = entry.get("current_event") or cg
    if picks is None or gw != cg:
        picks = get(f"entry/{team_id}/event/{gw}/picks/", ttl=300)
    transfers = transfers or []
    fh_events = {c["event"] for c in hist.get("chips", []) if c["name"] == "freehit"}
    if picks.get("active_chip") == "freehit" and gw > 1:
        # A Free Hit squad reverts, so the squad you carry forward is the previous one.
        picks = get(f"entry/{team_id}/event/{gw - 1}/picks/", ttl=300)

    bought = {}
    for t in sorted(transfers, key=lambda t: t["time"]):
        if t["event"] in fh_events:
            continue
        bought[t["element_in"]] = t["element_in_cost"] / 10

    squad = []
    for p in picks["picks"]:
        pid = p["element"]
        now = float(players.at[pid, "price"]) if pid in players.index else 0.0
        buy = bought.get(pid, float(players.at[pid, "start_price"]) if pid in players.index else now)
        squad.append({"pid": pid, "buy_price": buy, "sell_price": _selling_price(buy, now)})

    chips_used = [(c["name"], c["event"]) for c in hist.get("chips", [])]
    return {
        "team_name": entry.get("name", ""),
        "squad": squad,
        "bank": picks["entry_history"]["bank"] / 10,
        "ft": free_transfers(hist, core["next_gw"], 1 + core["rules"].get("max_extra_free_transfers", 4)),
        "chips_used": chips_used,
        "picks_gw": picks["entry_history"]["event"],
    }


# --------------------------------------------------------------------------- leagues and rivals

def entry_leagues(team_id: int) -> list[dict]:
    """Your classic leagues: private / invitational ones first, then the big public ones."""
    entry = get(f"entry/{team_id}/", ttl=300)
    out = []
    for lg in entry.get("leagues", {}).get("classic", []):
        out.append({"id": lg["id"], "name": lg["name"], "rank": lg.get("entry_rank"),
                    "last_rank": lg.get("entry_last_rank"), "private": lg.get("league_type") == "x"})
    return sorted(out, key=lambda x: (not x["private"], x["name"].lower()))


def league_standings(league_id: int, page: int = 1) -> dict:
    d = get(f"leagues-classic/{league_id}/standings/?page_standings={page}", ttl=600)
    return {"name": d["league"]["name"], "has_next": d["standings"]["has_next"], "page": d["standings"]["page"],
            "rows": [{"entry": r["entry"], "team": r["entry_name"], "manager": r["player_name"], "rank": r["rank"],
                      "last_rank": r["last_rank"], "gw_points": r["event_total"], "total": r["total"]}
                     for r in d["standings"]["results"]]}


def chips_left(chips_used: list, chip_rules: list, gw: int) -> list[str]:
    """Chips still available for gameweek `gw` (each chip can be played once per window)."""
    left = []
    for c in chip_rules:
        if c["start_event"] <= gw <= c["stop_event"]:
            used = any(n == c["name"] and c["start_event"] <= e <= c["stop_event"] for n, e in chips_used)
            if not used and c["name"] not in left:
                left.append(c["name"])
    return left


def load_rival(entry_id: int, core: dict) -> dict:
    """A manager's squad as of the last deadline (FPL hides new transfers until the next one)."""
    gw = core["current_gw"]

    def picks_for(g):
        # Picks, bank and transfers are fixed once the deadline has passed, so they're cached for good.
        return get(f"entry/{entry_id}/event/{g}/picks/", ttl=None, key=f"final_entry_{entry_id}_event_{g}_picks")

    hist = get(f"entry/{entry_id}/history/", ttl=1800)
    picks = picks_for(gw)
    active = picks.get("active_chip")
    live = {  # what they actually play this gameweek (a Free Hit squad included), for the live table
        "gw": gw, "chip": active, "hits": picks["entry_history"]["event_transfers_cost"],
        "picks": [[p["element"], p["position"], p["is_captain"], p["is_vice_captain"]] for p in picks["picks"]],
        "subs": [[s["element_out"], s["element_in"]] for s in picks.get("automatic_subs", [])],
        "prev": max(((r["event"], r["total_points"]) for r in hist.get("current", []) if r["event"] < gw),
                    default=(0, 0))[1],
    }
    if active == "freehit" and gw > 1:  # the Free Hit squad reverts
        try:
            picks = picks_for(gw - 1)
        except Exception:
            pass
    pk = sorted(picks["picks"], key=lambda p: p["position"])
    eh = picks["entry_history"]
    chips_used = [(c["name"], c["event"]) for c in hist.get("chips", [])]
    max_ft = 1 + core["rules"].get("max_extra_free_transfers", 4)
    return {
        "entry": entry_id,
        "squad": [p["element"] for p in pk],
        "xi": [p["element"] for p in pk if p["position"] <= 11],
        "bench": [p["element"] for p in pk if p["position"] > 11],
        "captain": next((p["element"] for p in pk if p["is_captain"]), None),
        "vice": next((p["element"] for p in pk if p["is_vice_captain"]), None),
        "active_chip": active,
        "bank": eh["bank"] / 10, "value": eh["value"] / 10,
        "transfers": eh["event_transfers"], "hits": eh["event_transfers_cost"],
        "chips_used": chips_used,
        "chips_left": chips_left(chips_used, core.get("chips", []), core["next_gw"]),
        "ft": free_transfers(hist, core["next_gw"], max_ft),
        "season": [(r["event"], r["total_points"], r["points"]) for r in hist.get("current", [])],
        "live": live,
    }


def load_rivals(entry_ids: list[int], core: dict, workers: int = 6, progress=None) -> tuple[dict, dict]:
    """Load many managers in parallel. Returns ({entry: rival}, {entry: error message})."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    out, errs = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(load_rival, e, core): e for e in entry_ids}
        for i, f in enumerate(as_completed(futs)):
            e = futs[f]
            try:
                out[e] = f.result()
            except Exception as ex:  # noqa: BLE001
                errs[e] = str(ex)[:200]
            if progress:
                progress(i + 1, len(futs))
    for e in [e for e, msg in errs.items() if "404" not in msg][:15]:  # FPL turns some requests away when it's busy
        try:
            out[e] = load_rival(e, core)
            del errs[e]
        except Exception:  # noqa: BLE001
            pass
    return out, errs