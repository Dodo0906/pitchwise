"""Mini-league rival analysis: projected points, simulated league table, ownership, threats.

Rivals' new transfers are hidden by FPL until the deadline, so every rival is projected with the squad they
had at the last deadline. Their line-up for next week is either the model's best XI and captain from that
squad, or exactly what they picked last week.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import optimizer, sim

CHIP_ICON = {"wildcard": "WC", "freehit": "FH", "bboost": "BB", "3xc": "TC"}  # short codes for table cells
CHIP_NAME = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}


def lineup(team: dict, xp_gw: pd.Series, pos: pd.Series, mode: str = "best"):
    """(xi, bench, captain, vice) for one gameweek. mode 'best' = model's pick, 'last' = as last picked."""
    squad = [p for p in team["squad"] if p in xp_gw.index]
    if mode == "last" and team.get("xi"):
        xi = [p for p in team["xi"] if p in xp_gw.index]
        bench = [p for p in team.get("bench", []) if p in xp_gw.index]
        cap = team.get("captain") if team.get("captain") in xi else max(xi, key=lambda p: xp_gw[p])
        vice = team.get("vice")
        return xi, bench, cap, vice
    xi, bench = optimizer.best_xi(squad, xp_gw, pos)
    ranked = sorted(xi, key=lambda p: -xp_gw[p])
    return xi, bench, ranked[0], ranked[1] if len(ranked) > 1 else None


def mult_of(xi, cap) -> dict:
    return {p: 1 for p in xi} | ({cap: 2} if cap is not None else {})


def planned(week: dict, xp_gw: pd.Series):
    """(xi, bench, captain, vice) for one gameweek of your own plan."""
    xi = [p for p in week["xi"] if p in xp_gw.index]
    bench = [p for p in week.get("bench", []) if p in xp_gw.index]
    cap = week.get("cap") if week.get("cap") in xi else max(xi, key=lambda p: xp_gw[p])
    return xi, bench, cap, week.get("vice")


def analyse(teams: dict, rows: list[dict], me: int, xp: pd.DataFrame, pos: pd.Series, slots: pd.DataFrame,
            scoring: dict, mode: str = "best", n_sims: int = 10000, my_plan: dict | None = None) -> dict:
    """
    teams: entry -> team dict (squad, xi, bench, captain, ...). rows: league standings rows (entry, total, ...).
    me: your entry id. my_plan: gw -> {squad, xi, bench, cap, vice, hits}, your plan from the pitch; your row then
    follows it week by week (hits included). Without it, your line-up is the model's best XI from your squad.
    """
    gws = list(xp.columns)
    gw = gws[0]
    rows = [r for r in rows if r["entry"] in teams]
    entries = [r["entry"] for r in rows]
    my_plan = my_plan or {}
    hits = {g: 4 * int(my_plan[g].get("hits", 0)) for g in my_plan}
    lus, xph = {}, {}
    for e in entries:
        mine = e == me
        lus[e] = planned(my_plan[gw], xp[gw]) if mine and gw in my_plan else lineup(teams[e], xp[gw], pos,
                                                                                     "best" if mine else mode)
        tot = 0.0
        for i, g in enumerate(gws):  # later weeks: your plan, or the best XI from the same squad
            if mine and g in my_plan:
                xi, _, cap, _ = planned(my_plan[g], xp[g])
                tot -= hits[g]
            else:
                xi, _, cap, _ = lus[e] if i == 0 else lineup(teams[e], xp[g], pos, "best")
            tot += float(sum(xp.at[p, g] for p in xi) + xp.at[cap, g])
        xph[e] = tot
    xp_next = {e: float(sum(xp.at[p, gw] for p in lus[e][0]) + xp.at[lus[e][2], gw])
               - (hits.get(gw, 0) if e == me else 0) for e in entries}

    # Joint simulation of next gameweek: shared players score the same for everyone.
    S = sim.simulate_many(slots, pos, scoring, [mult_of(lus[e][0], lus[e][2]) for e in entries], gw, n=n_sims)
    S = np.asarray(S, dtype=float)
    if me in entries and hits.get(gw):
        S[entries.index(me)] -= hits[gw]  # your hits come off your gameweek score
    totals = np.array([float(r["total"]) for r in rows])
    proj = totals[:, None] + S
    ranks = 1 + (proj[None, :, :] > proj[:, None, :]).sum(axis=1)
    top_gw = S >= S.max(axis=0, keepdims=True)
    i_me = entries.index(me) if me in entries else None

    table = pd.DataFrame({
        "entry": entries,
        "xpts_next": [xp_next[e] for e in entries],
        "xpts_h": [xph[e] for e in entries],
        "sim_mean": S.mean(axis=1),
        "proj_rank": ranks.mean(axis=1),
        "p_lead": (ranks == 1).mean(axis=1),
        "p_top_gw": top_gw.mean(axis=1),
        "p_beat_me": (S > S[i_me]).mean(axis=1) if i_me is not None else np.nan,
        "captain": [lus[e][2] for e in entries],
    }).set_index("entry")
    my_sq = set(teams[me]["squad"]) if me in teams else set()
    table["in_common"] = [len(my_sq & set(teams[e]["squad"])) for e in entries]

    # League ownership and effective ownership (start + captain) among your rivals.
    rivals = [e for e in entries if e != me]
    n = max(len(rivals), 1)
    own, start, capt = {}, {}, {}
    for e in rivals:
        xi, _, cap, _ = lus[e]
        for p in teams[e]["squad"]:
            own[p] = own.get(p, 0) + 1
        for p in xi:
            start[p] = start.get(p, 0) + 1
        capt[cap] = capt.get(cap, 0) + 1
    my_mult = mult_of(lus[me][0], lus[me][2]) if me in lus else {}
    pids = sorted(set(own) | set(my_sq))
    eo = pd.DataFrame({
        "pid": pids,
        "owned": [100 * own.get(p, 0) / n for p in pids],
        "start": [100 * start.get(p, 0) / n for p in pids],
        "captain": [100 * capt.get(p, 0) / n for p in pids],
        "you": [my_mult.get(p, 0) for p in pids],
        "you_own": [p in my_sq for p in pids],
    }).set_index("pid")
    eo["eo"] = eo["start"] + eo["captain"]
    eo["xpts"] = [float(xp.at[p, gw]) if p in xp.index else 0.0 for p in eo.index]
    eo["swing"] = (eo["you"] - eo["eo"] / 100) * eo["xpts"]

    # Chance you outscore each rival next week (ties count as half).
    beat = {}
    if i_me is not None:
        for i, e in enumerate(entries):
            if e != me:
                beat[e] = float((S[i_me] > S[i]).mean() + 0.5 * (S[i_me] == S[i]).mean())
    return {"gw": gw, "table": table, "eo": eo, "lineups": lus, "beat": beat, "n_rivals": len(rivals)}
