"""Live mini-league: every manager's points right now, with provisional bonus and the automatic substitutions and
captain changes FPL only makes after the gameweek.

`load` turns FPL's live feed into one state per player; `score` applies FPL's rules to one manager's picks; `league`
builds the table. Checked against the official points of finished gameweeks (see README).
"""
from __future__ import annotations

import pandas as pd

from . import data

BONUS_FROM = 30         # minutes: earlier, the bonus-point race is mostly ties and would jump around
MIN_PLAY = {"GKP": 1, "DEF": 3, "MID": 2, "FWD": 1}


# --------------------------------------------------------------------------- state of the gameweek

def provisional_bonus(bps: list[dict]) -> dict[int, int]:
    """3, 2, 1 for the best bonus-point scores. Ties share the higher bonus and use up the places after them."""
    out = {}
    for x in bps:
        place = 1 + sum(y["value"] > x["value"] for y in bps)
        if place <= 3 and x["value"] > 0:
            out[x["element"]] = 4 - place
    return out


def state(fixtures: list[dict], elements: list[dict], team_of: dict[int, int], final: bool = False) -> dict:
    """fixtures / elements: the gameweek's fixtures and FPL's live elements. team_of: player id -> club id."""
    given = {}  # fixture -> True when FPL's points already include its bonus
    for e in elements:
        for x in e.get("explain", []):
            if any(s["identifier"] == "bonus" and s["points"] for s in x["stats"]):
                given[x["fixture"]] = True
    prov, by_team, games = {}, {}, []
    for f in sorted(fixtures, key=lambda f: (f["kickoff_time"] or "", f["id"])):
        over = bool(f["finished_provisional"] or f["finished"])
        st = "done" if over else "playing" if f["started"] else "to_play"
        mins = int(f.get("minutes") or 0)
        for t in (f["team_h"], f["team_a"]):
            by_team.setdefault(t, []).append(st)
        stats = {s["identifier"]: s["h"] + s["a"] for s in f.get("stats", [])}
        official = given.get(f["id"]) or bool(stats.get("bonus"))
        if not official and not final and st != "to_play" and (over or mins >= BONUS_FROM):
            for p, b in provisional_bonus(stats.get("bps", [])).items():
                prov[p] = prov.get(p, 0) + b
        games.append({"id": f["id"], "home": f["team_h"], "away": f["team_a"], "hg": f["team_h_score"],
                      "ag": f["team_a_score"], "minutes": mins, "state": st, "kickoff": f["kickoff_time"]})

    pl = {}
    for e in elements:
        s, pid = e["stats"], e["id"]
        sts = by_team.get(team_of.get(pid), [])
        now = "playing" if "playing" in sts else "to_play" if "to_play" in sts else "done"
        pl[pid] = {"pts": int(s["total_points"]) + prov.get(pid, 0), "bonus": prov.get(pid, 0), "mins": int(s["minutes"]),
                   # FPL counts a card without a minute played as having played.
                   "played": s["minutes"] > 0 or s["yellow_cards"] > 0 or s["red_cards"] > 0, "state": now}
    sts = [g["state"] for g in games]
    phase = ("done" if games and all(x == "done" for x in sts) else
             "live" if any(x != "to_play" for x in sts) else "pre")
    return {"players": pl, "games": games, "phase": phase, "in_play": "playing" in sts, "final": final,
            "provisional": bool(prov)}


def load(core: dict, ttl: float = 45) -> dict:
    """The current gameweek's state. Shared by all visitors through the download cache, `ttl` seconds fresh."""
    gw = core["current_gw"]
    final = bool(core["events"].set_index("id").at[gw, "data_checked"])
    if final:
        fx = [f for f in data.get("fixtures/") if f["event"] == gw]
        live = data.get(f"event/{gw}/live/", ttl=None, key=f"final_event_{gw}_live")
    else:
        fx, live = data.get_many([(f"fixtures/?event={gw}", ttl), (f"event/{gw}/live/", ttl)])
    P = core["players"]
    return {"gw": gw, **state(fx, live["elements"], dict(zip(P["id"], P["team"])), final)}


# --------------------------------------------------------------------------- one manager

NOBODY = {"pts": 0, "bonus": 0, "mins": 0, "played": False, "state": "done"}


def original_order(picks: list, subs: list) -> list:
    """Picks as they were at the deadline: undoes the substitutions FPL has already made (it swaps the places)."""
    at = {p[0]: list(p) for p in picks}
    for out_p, in_p in reversed(subs):
        if out_p in at and in_p in at:
            at[out_p][1], at[in_p][1] = at[in_p][1], at[out_p][1]
    return sorted(at.values(), key=lambda p: p[1])


def score(team: dict, pl: dict, pos: dict) -> dict:
    """team: {"picks": [[player, place 1-15, captain?, vice?]], "subs": [[out, in]], "chip", "hits"}.

    A starter who can no longer play is replaced by the first bench player who fits the formation. A bench player
    whose match is still to come counts as playing until it turns out he didn't."""
    picks = original_order(team["picks"], team.get("subs") or [])
    who = lambda p: pl.get(p, NOBODY)  # noqa: E731
    absent = lambda p: who(p)["state"] == "done" and not who(p)["played"]  # noqa: E731
    xi, bench = [p[0] for p in picks if p[1] <= 11], [p[0] for p in picks if p[1] > 11]
    chip, subs = team.get("chip"), []
    if chip != "bboost":
        missing = [p for p in xi if absent(p)]
        for b in list(bench):
            if absent(b):
                continue
            for m in missing:
                n = {k: 0 for k in MIN_PLAY}
                for p in xi:
                    n[pos.get(b if p == m else p, "MID")] += 1
                if (pos.get(b) == "GKP") == (pos.get(m) == "GKP") and all(n[k] >= v for k, v in MIN_PLAY.items()):
                    xi[xi.index(m)], bench[bench.index(b)] = b, m
                    missing.remove(m)
                    subs.append((m, b))
                    break
    cap = next((p[0] for p in picks if p[2]), None)
    vice = next((p[0] for p in picks if p[3]), None)
    armband = vice if cap is not None and absent(cap) and vice is not None and not absent(vice) else cap
    mult = {p: 1 for p in (xi + bench if chip == "bboost" else xi)}
    if armband in mult:
        mult[armband] = 3 if chip == "3xc" else 2
    gross = sum(m * who(p)["pts"] for p, m in mult.items())
    hits = int(team.get("hits") or 0)
    return {"xi": xi, "bench": bench, "subs": subs, "mult": mult, "captain": armband, "picked_captain": cap,
            "vice": vice, "gross": gross, "hits": hits, "net": gross - hits, "chip": chip,
            "bench_pts": 0 if chip == "bboost" else sum(who(p)["pts"] for p in bench),
            "playing": [p for p in mult if who(p)["state"] == "playing"],
            "to_play": [p for p in mult if who(p)["state"] == "to_play"]}


# --------------------------------------------------------------------------- the league

def _ranks(v: pd.Series) -> pd.Series:
    return v.rank(method="min", ascending=False).astype(int)


def league(teams: dict, me: int, st: dict, pos: dict) -> dict:
    """teams: entry -> manager with "live" ({picks, subs, chip, hits, prev}). Table sorted by live total."""
    pl = st["players"]
    sc = {e: score(t["live"], pl, pos) for e, t in teams.items() if t.get("live")}
    tb = pd.DataFrame({
        "gw": {e: s["net"] for e, s in sc.items()},
        "hits": {e: s["hits"] for e, s in sc.items()},
        "prev": {e: teams[e]["live"]["prev"] for e in sc},
    })
    tb["total"] = tb["prev"] + tb["gw"]
    tb["rank"], tb["rank_before"] = _ranks(tb["total"]), _ranks(tb["prev"])
    tb = tb.sort_values(["total", "gw"], ascending=False)

    # What each player has done to you: (your multiplier - the rivals' average multiplier) x points.
    rivals = [e for e in sc if e != me]
    n, mine = max(len(rivals), 1), sc[me]["mult"] if me in sc else {}
    avg = {}
    for e in rivals:
        for p, m in sc[e]["mult"].items():
            avg[p] = avg.get(p, 0) + m / n
    ids = sorted(set(avg) | set(mine))
    sw = pd.DataFrame({"pts": [pl.get(p, NOBODY)["pts"] for p in ids], "you": [mine.get(p, 0) for p in ids],
                       "eo": [100 * avg.get(p, 0) for p in ids]}, index=ids)
    sw["swing"] = (sw["you"] - sw["eo"] / 100) * sw["pts"]
    return {"table": tb, "scores": sc, "swing": sw, "n_rivals": len(rivals)}
