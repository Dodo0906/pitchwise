"""Bookmaker odds from The Odds API (the-odds-api.com), matched to FPL fixtures and players.

Match odds (1X2 + over/under goals) come from the regions you pick (UK and EU by default). A
Poisson fit turns them into each side's expected goals, which gives the clean-sheet chances
(CS = e^-xG of the opponent). Anytime-scorer and assist odds come from US bookmakers, the only
ones The Odds API carries for soccer player props.

Fetched odds are saved to data/odds_feed.json and fill gaps in the model inputs. Odds or CS% you
type yourself always win. Your API key stays on this computer (data/odds_api_key.txt or the
ODDS_API_KEY environment variable) and is only sent to api.the-odds-api.com.
"""
from __future__ import annotations

import difflib
import json
import math
import os
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from scipy.optimize import minimize
from scipy.stats import poisson

API = "https://api.the-odds-api.com/v4"
SPORT = "soccer_epl"
ROOT = Path(__file__).resolve().parent.parent
FEED_PATH = ROOT / "data" / "odds_feed.json"
KEY_PATH = ROOT / "data" / "odds_api_key.txt"
MATCH_MARKETS = "h2h,totals"
PLAYER_MARKETS = "player_goal_scorer_anytime,player_assists"
REGIONS = {"uk": "UK", "eu": "Europe", "us": "US", "au": "Australia"}
HEADERS = {"User-Agent": "local-fpl-planner"}


class OddsError(Exception):
    def __init__(self, msg, status=None, quota=None):
        super().__init__(msg)
        self.status, self.quota = status, quota or {}


# --------------------------------------------------------------------------- key + feed files

def load_key() -> str:
    k = os.environ.get("ODDS_API_KEY", "").strip()
    if k:
        return k
    try:
        return KEY_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def key_source() -> str:
    if os.environ.get("ODDS_API_KEY", "").strip():
        return "env"
    return "file" if KEY_PATH.exists() else ""


def save_key(key: str) -> None:
    key = (key or "").strip()
    if key:
        KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
        KEY_PATH.write_text(key, encoding="utf-8")
    else:
        KEY_PATH.unlink(missing_ok=True)


def load_feed() -> dict:
    try:
        return json.loads(FEED_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_feed(feed: dict) -> None:
    FEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = FEED_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(feed, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, FEED_PATH)


def clear_feed() -> None:
    FEED_PATH.unlink(missing_ok=True)


def feed_age_hours(feed: dict) -> float | None:
    try:
        t = datetime.fromisoformat(feed["fetched_at"])
    except (KeyError, ValueError, TypeError):
        return None
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


_REFRESH_LOCK = threading.Lock()
ATTEMPT_PATH = ROOT / "data" / "odds_last_attempt.txt"


def auto_refresh(core: dict, max_age_h: float = 12.0, retry_h: float = 1.0, regions=("uk", "eu")) -> str | None:
    """Website mode: refresh the shared match odds with the owner's key when they're older than `max_age_h`.

    Match odds only (2 markets x 2 regions = 4 credits), at most once per `max_age_h` hours, and failed attempts
    are retried after `retry_h` hours at the earliest. Scorer / assist odds from an earlier owner fetch are kept.
    Returns "ok", an error message, or None when nothing was done.
    """
    key = load_key()
    if not key:
        return None
    age = feed_age_hours(load_feed())
    if age is not None and age < max_age_h:
        return None
    try:
        last = float(ATTEMPT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < retry_h * 3600 or not _REFRESH_LOCK.acquire(blocking=False):
        return None
    try:
        old = load_feed()
        age = feed_age_hours(old)
        if age is not None and age < max_age_h:  # someone else refreshed meanwhile
            return None
        ATTEMPT_PATH.parent.mkdir(parents=True, exist_ok=True)
        ATTEMPT_PATH.write_text(str(time.time()), encoding="utf-8")
        new = fetch(key, core, regions=regions, player_gws=0)
        if old.get("player_odds") and not new.get("player_odds"):
            new["player_odds"], new["player_matches"] = old["player_odds"], old.get("player_matches", 0)
            new["player_regions"] = old.get("player_regions", [])
        save_feed(new)
        return "ok"
    except OddsError as e:
        return str(e)
    finally:
        _REFRESH_LOCK.release()


def estimate_cost(n_regions: int, n_player_matches: int) -> int:
    """Credits: 1 per market per region. Match odds = 2 markets; player props = up to 2 markets per match (US)."""
    return 2 * max(n_regions, 0) + 2 * max(n_player_matches, 0)


# --------------------------------------------------------------------------- HTTP

def _get(path: str, params: dict, key: str):
    if not key:
        raise OddsError("No API key saved yet.")
    try:
        r = requests.get(API + path, params={**params, "apiKey": key}, headers=HEADERS, timeout=30)
    except requests.RequestException as e:  # message would contain the URL (and key), so don't pass it on
        raise OddsError(f"Couldn't reach The Odds API ({type(e).__name__}). Check your internet connection.") from None
    quota = {k: r.headers.get(f"x-requests-{k}") for k in ("remaining", "used", "last")}
    quota = {k: v for k, v in quota.items() if v is not None}
    if r.status_code != 200:
        try:
            msg = str(r.json().get("message", ""))
        except ValueError:
            msg = r.text[:200]
        msg = msg.replace(key, "***")
        hint = {401: "The API key was rejected.", 429: "Out of credits, or too many requests at once.",
                422: "The request wasn't accepted."}.get(r.status_code, "")
        raise OddsError(f"The Odds API answered {r.status_code}. {hint} {msg}".strip(), r.status_code, quota)
    return r.json(), quota


# --------------------------------------------------------------------------- names

_CHARS = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "ł": "l", "Ł": "L", "đ": "d",
                        "Đ": "D", "ı": "i", "þ": "th", "ð": "d"})


def norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "").translate(_CHARS)).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ")
    s = re.sub(r"['’`.]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


_TEAM_SUBS = [("manchester united", "man utd"), ("man united", "man utd"), ("manchester city", "man city"),
              ("tottenham hotspur", "spurs"), ("tottenham", "spurs"), ("nottingham forest", "nottm forest"),
              ("nott m forest", "nottm forest"), ("wolverhampton wanderers", "wolves"), ("wolverhampton", "wolves"),
              ("brighton and hove albion", "brighton"), ("west bromwich albion", "west brom"),
              ("west ham united", "west ham"), ("sheffield united", "sheffield utd"),
              ("queens park rangers", "qpr")]
_TEAM_DROP = {"fc", "afc", "city", "town", "united", "the"}


def team_canon(name) -> str:
    n = norm(name)
    for a, b in _TEAM_SUBS:
        n = re.sub(rf"\b{a}\b", b, n)
    toks = [t for t in n.split() if t not in _TEAM_DROP]
    return " ".join(toks) or n


def team_matcher(teams: pd.DataFrame):
    idx = {}
    for t in teams.itertuples():
        idx[team_canon(t.name)] = int(t.id)
    keys = list(idx)

    def match(name):
        c = team_canon(name)
        if c in idx:
            return idx[c]
        close = difflib.get_close_matches(c, keys, n=1, cutoff=0.8)
        return idx[close[0]] if close else None
    return match


class PlayerIndex:
    """Match a bookmaker's player name to an FPL player of one of the two teams in the match."""

    def __init__(self, players: pd.DataFrame):
        self.by_team = {}
        for p in players.itertuples():
            full = norm(p.full_name)
            ft = full.split() or [""]
            web = norm(p.name)
            keys = {full, web, f"{ft[0]} {ft[-1]}"}
            self.by_team.setdefault(int(p.team), []).append(
                (int(p.id), full, ft, web, keys, {k.replace(" ", "") for k in keys}, float(p.minutes or 0)))

    @staticmethod
    def _score(n, nt, c):
        _, full, ft, web, keys, keys_nz, _ = c
        if n in keys or n.replace(" ", "") in keys_nz:
            return 1.0
        if len(nt) >= 2 and set(nt) <= set(ft):
            return 0.95
        if len(nt) >= 2 and nt[-1] in (web, ft[-1]) and nt[0][:1] == ft[0][:1]:
            return 0.9
        if len(nt) >= 2 and web and " ".join(nt[1:]) == web:
            return 0.85
        if len(nt) == 1 and len(nt[0]) >= 4 and nt[0] in ft:  # nickname, e.g. "Rodri" in "Rodrigo 'Rodri' Hernandez"
            return 0.82
        return 0.9 * max(difflib.SequenceMatcher(None, n, full).ratio(), difflib.SequenceMatcher(None, n, web).ratio())

    def match(self, name, team_ids):
        n = norm(name)
        if not n:
            return None
        nt = n.split()
        best = None
        for t in team_ids:
            for c in self.by_team.get(int(t), []):
                sc = self._score(n, nt, c)
                if sc >= 0.8 and (best is None or (sc, c[6]) > best[:2]):
                    best = (sc, c[6], c[0])
        return best[2] if best else None


# --------------------------------------------------------------------------- odds → numbers

def _price(o):
    try:
        p = float(o.get("price"))
    except (TypeError, ValueError):
        return None
    return p if math.isfinite(p) and p > 1.0 else None


def _fair(prices):
    inv = [1.0 / p for p in prices]
    s = sum(inv)
    return [x / s for x in inv]


def match_consensus(ev: dict):
    """Median over bookmakers of the margin-free 1X2 and over/under probabilities."""
    home, away = ev.get("home_team"), ev.get("away_team")
    x12, overs, books = [], {}, set()
    for bk in ev.get("bookmakers") or []:
        for mk in bk.get("markets") or []:
            oc = mk.get("outcomes") or []
            if mk.get("key") in ("h2h", "h2h_3_way"):
                pr = {}
                for o in oc:
                    nm, p = o.get("name"), _price(o)
                    side = ("h" if nm == home else "a" if nm == away
                            else "d" if norm(nm) in ("draw", "tie", "x") else None)
                    if side and p:
                        pr[side] = p
                if len(pr) == 3:
                    x12.append(_fair([pr["h"], pr["d"], pr["a"]]))
                    books.add(bk.get("key"))
            elif mk.get("key") == "totals":
                by = {}
                for o in oc:
                    nm, p = norm(o.get("name")), _price(o)
                    try:
                        pt = float(o.get("point"))
                    except (TypeError, ValueError):
                        continue
                    side = "over" if nm.startswith("over") else "under" if nm.startswith("under") else None
                    if side and p and abs(pt % 1 - 0.5) < 1e-9:  # half-goal lines only
                        by.setdefault(pt, {})[side] = p
                for pt, d in by.items():
                    if len(d) == 2:
                        overs.setdefault(pt, []).append(_fair([d["over"], d["under"]])[0])
                        books.add(bk.get("key"))
    if not x12:
        return None
    m = np.median(np.array(x12), axis=0)
    m = m / m.sum()
    return {"books": len(books), "x12": [float(v) for v in m],
            "overs": {f"{pt:.1f}": float(np.median(v)) for pt, v in sorted(overs.items())}}


_K = np.arange(0, 12)


def _probs(lh, la):
    ph, pa = poisson.pmf(_K, lh), poisson.pmf(_K, la)
    M = np.outer(ph, pa)
    M /= M.sum()
    tot = np.convolve(ph, pa)
    tot /= tot.sum()
    return np.tril(M, -1).sum(), np.trace(M), np.triu(M, 1).sum(), tot


def fit_goals(x12, overs=None):
    """Home and away expected goals (independent Poisson) that best match 1X2 and over/under prices."""
    overs = {float(k): v for k, v in (overs or {}).items()}
    w_tot = 1.5 / len(overs) if overs else 0.0

    def loss(x):
        lh, la = np.exp(x)
        h, d, a, tot = _probs(lh, la)
        out = (h - x12[0]) ** 2 + (d - x12[1]) ** 2 + (a - x12[2]) ** 2
        for pt, p in overs.items():
            out += w_tot * (tot[int(math.floor(pt)) + 1:].sum() - p) ** 2
        return out

    res = minimize(loss, np.log([1.45, 1.15]), method="Nelder-Mead",
                   options={"xatol": 1e-5, "fatol": 1e-12, "maxiter": 400})
    lh, la = np.clip(np.exp(res.x), 0.1, 5.0)
    return float(lh), float(la)


def player_consensus(ev: dict):
    """Median 'Yes' anytime-scorer price and 'Over 0.5' assist price per player name."""
    gs, ast = {}, {}
    for bk in ev.get("bookmakers") or []:
        for mk in bk.get("markets") or []:
            key = mk.get("key")
            for o in mk.get("outcomes") or []:
                p = _price(o)
                nm = norm(o.get("name"))
                who = o.get("description") or ""
                if not who and nm not in ("yes", "no", "over", "under"):
                    who, nm = o.get("name"), "yes"  # older format: outcome named after the player
                if not who or not p:
                    continue
                if key == "player_goal_scorer_anytime" and nm == "yes":
                    gs.setdefault(who, []).append(p)
                elif key == "player_assists" and nm == "over":
                    try:
                        pt = float(o.get("point", 0.5))
                    except (TypeError, ValueError):
                        continue
                    if abs(pt - 0.5) < 1e-9:
                        ast.setdefault(who, []).append(p)
    med = lambda d: {k: float(np.median(v)) for k, v in d.items()}
    return med(gs), med(ast)


# --------------------------------------------------------------------------- fetch

def _find_fixture(fx: pd.DataFrame, h: int, a: int, commence):
    c = fx[(fx.team_h == h) & (fx.team_a == a)]
    if c.empty:
        return None
    t = pd.to_datetime(commence, utc=True, errors="coerce")
    if pd.isna(t):
        return c.iloc[0].to_dict()
    k = pd.to_datetime(c.kickoff_time, utc=True, errors="coerce")
    gap = (k - t).abs()
    i = gap.idxmin()
    return c.loc[i].to_dict() if pd.notna(gap[i]) and gap[i] <= pd.Timedelta(days=4) else None


def fetch(key: str, core: dict, regions=("uk", "eu"), player_gws: int = 1, player_regions=("us",),
          progress=None) -> dict:
    """Download odds, match them to FPL fixtures/players and return the feed dict (not saved)."""
    teams = core["teams"]
    tshort = teams.set_index("id")["short"]
    tmatch = team_matcher(teams)
    fx = core["fixtures"]
    fx = fx[~fx["started"].astype(bool) & fx["event"].notna()].copy()
    feed = {"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "regions": list(regions),
            "player_regions": list(player_regions) if player_gws else [], "fixtures": {}, "player_odds": {},
            "unmatched": [], "notes": [], "quota": {}, "player_matches": 0}

    evs, q = _get(f"/sports/{SPORT}/odds", {"regions": ",".join(regions), "markets": MATCH_MARKETS,
                                             "oddsFormat": "decimal", "dateFormat": "iso"}, key)
    feed["quota"] = q
    matched = []
    for ev in evs if isinstance(evs, list) else []:
        h, a = tmatch(ev.get("home_team")), tmatch(ev.get("away_team"))
        if h is None or a is None:
            feed["unmatched"].append(f"Team: {ev.get('home_team')} v {ev.get('away_team')}")
            continue
        f = _find_fixture(fx, h, a, ev.get("commence_time"))
        if f is None:
            continue  # already started, or not in the FPL fixture list
        cons = match_consensus(ev)
        if not cons:
            continue
        lh, la = fit_goals(cons["x12"], cons["overs"])
        p_hcs, p_acs = math.exp(-la), math.exp(-lh)
        feed["fixtures"][str(int(f["id"]))] = {
            "gw": int(f["event"]), "home": int(h), "away": int(a), "event_id": ev.get("id"),
            "commence": ev.get("commence_time"), "books": cons["books"], "x12": cons["x12"], "overs": cons["overs"],
            "lam_h": lh, "lam_a": la,
            "h_yes": 1 / p_hcs, "h_no": 1 / (1 - p_hcs), "a_yes": 1 / p_acs, "a_no": 1 / (1 - p_acs)}
        matched.append(f)

    if player_gws and matched:
        gws = set(range(int(core["next_gw"]), int(core["next_gw"]) + int(player_gws)))
        # The model applies player odds to a team's first match of the gameweek, so only fetch those.
        first = {}
        for f in fx.sort_values("kickoff_time").itertuples():
            first.setdefault((int(f.team_h), int(f.event)), int(f.id))
            first.setdefault((int(f.team_a), int(f.event)), int(f.id))
        targets = sorted([f for f in matched if int(f["event"]) in gws], key=lambda f: str(f["kickoff_time"]))
        pidx = PlayerIndex(core["players"])
        pteam = core["players"].set_index("id")["team"]
        no_props = 0
        for i, f in enumerate(targets):
            fid, gw_i, th, ta = int(f["id"]), int(f["event"]), int(f["team_h"]), int(f["team_a"])
            label = f"{tshort[th]} v {tshort[ta]}"
            if progress:
                progress(i, len(targets), label)
            ev_id = feed["fixtures"][str(fid)]["event_id"]
            try:
                ev, q = _get(f"/sports/{SPORT}/events/{ev_id}/odds",
                             {"regions": ",".join(player_regions), "markets": PLAYER_MARKETS,
                              "oddsFormat": "decimal", "dateFormat": "iso"}, key)
            except OddsError as e:
                if e.status in (401, 429) or e.status is None:
                    feed["notes"].append(f"Stopped fetching player odds: {e}")
                    feed["quota"] = e.quota or feed["quota"]
                    break
                feed["notes"].append(f"{label}: {e}")
                continue
            feed["quota"] = q or feed["quota"]
            gs, ast = player_consensus(ev if isinstance(ev, dict) else {})
            if not gs and not ast:
                no_props += 1
                continue
            feed["player_matches"] += 1
            gw = str(gw_i)
            for kind, prices in (("gs", gs), ("ast", ast)):
                for who, price in prices.items():
                    pid = pidx.match(who, (th, ta))
                    if pid is None:
                        feed["unmatched"].append(f"Player: {who} ({label})")
                        continue
                    if first.get((int(pteam[pid]), gw_i)) != fid:
                        continue
                    feed["player_odds"].setdefault(gw, {}).setdefault(str(pid), {}).setdefault(kind, round(price, 3))
        if no_props:
            feed["notes"].append(f"No scorer/assist odds offered yet for {no_props} of {len(targets)} matches "
                                 "(US bookmakers usually post them a few days before kick-off).")
    feed["unmatched"] = sorted(set(feed["unmatched"]))
    return feed


def merge_into(d: dict, feed: dict) -> dict:
    """Fill gaps in the model inputs (fixture / player_odds sections) with fetched odds. Your entries win."""
    fxo = d.setdefault("fixture", {})
    for fid, f in (feed.get("fixtures") or {}).items():
        fo = fxo.setdefault(fid, {})
        for s in ("h", "a"):
            if fo.get(f"{s}_yes") is None and fo.get(f"{s}_no") is None:
                fo[f"{s}_yes"], fo[f"{s}_no"] = f[f"{s}_yes"], f[f"{s}_no"]
    po = d.setdefault("player_odds", {})
    for gw, g in (feed.get("player_odds") or {}).items():
        for pid, v in g.items():
            cur = po.setdefault(gw, {}).setdefault(pid, {})
            for k in ("gs", "ast"):
                if k in v and cur.get(k) is None:
                    cur[k] = v[k]
    return d
