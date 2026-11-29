"""Plan report: how a multi-gameweek plan compares with the field and where its points and risks come from.

A plan is a list of gameweek steps: {gw, squad, xi, cap, vice, bench, tr: [(out, in)], ft, itb, hits, chip}.
"The field" is the average FPL manager, estimated from overall ownership: a player's effective ownership (EO) is
ownership x chance he starts, plus an estimated captaincy share (the field captains highly owned, high-xPts
players). It's an estimate: FPL doesn't publish live EO before the deadline.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .optimizer import best_xi


def field_eo(players: pd.DataFrame, xp: pd.DataFrame, slots: pd.DataFrame, gws) -> pd.DataFrame:
    """Estimated field EO (in managers per manager: 1.0 = 100%) per player and gameweek."""
    own = (players["selected"].clip(0, 100) / 100).reindex(xp.index).fillna(0)
    ps = slots.groupby(["pid", "gw"])["p_start"].max().unstack().reindex(index=xp.index, columns=gws).fillna(0)
    eo = ps.mul(own, axis=0)
    for g in gws:
        w = own * np.power(xp[g].clip(lower=0), 4)
        w = w / w.sum() if w.sum() > 0 else w
        eo[g] = eo[g] + w  # captaincy: one extra multiplier spread over the field's likely captains
    return eo


def mults(step) -> dict:
    m = {p: 1 for p in step["xi"]}
    m[step["cap"]] = 3 if step.get("chip") == "Triple Captain" else 2
    if step.get("chip") == "Bench Boost":
        m |= {p: 1 for p in step["bench"]}
    return m


def analyse(plan, players, xp, slots, eo, base_squad, team_tier, scoring=None):
    gws = [s["gw"] for s in plan]
    P = players
    out = {"gws": gws}

    # ---- swing vs the field
    rows, tot_you, overlap = {}, 0.0, 0.0
    team_sw = {}
    for s in plan:
        g, m = s["gw"], mults(s)
        ids = set(m) | set(eo.index[eo[g] > 0.05])
        for p in ids:
            mp, e, x = m.get(p, 0), float(eo.at[p, g]) if p in eo.index else 0.0, float(xp.at[p, g])
            tot_you += mp
            overlap += min(mp, e)
            r = rows.setdefault(p, {"swing": 0.0, "gws": 0, "cap": 0, "eo": []})
            r["swing"] += (mp - e) * x
            r["gws"] += mp > 0
            r["cap"] += mp >= 2
            r["eo"].append(e)
            t = int(P.at[p, "team"])
            ts = team_sw.setdefault(t, {"you": 0.0, "field": 0.0, "swing": 0.0})
            ts["you"] += mp / len(plan)
            ts["field"] += e / len(plan)
            ts["swing"] += abs(mp - e) * x
    bets = pd.DataFrame([{"pid": p, "swing": r["swing"], "gws": r["gws"], "cap": r["cap"], "eo": float(np.mean(r["eo"]))}
                         for p, r in rows.items()]).set_index("pid")
    out["template"] = overlap / tot_you if tot_you else 0.0
    out["bets_for"] = bets[bets.swing > 0.3].sort_values("swing", ascending=False).head(8)
    out["bets_against"] = bets[bets.swing < -0.3].sort_values("swing").head(8)
    # Swing = typical gap between your score and the field's in a gameweek (std of the difference, simulated
    # jointly so players you share with the field cancel out).
    if scoring is not None:
        from .sim import simulate_many
        sds = []
        for s in plan:
            g = s["gw"]
            field = {p: float(v) for p, v in eo[g].items() if v > 0.01}
            S = simulate_many(slots, P["pos"], scoring, [mults(s), field], g, n=3000)
            sds.append(float((S[0] - S[1]).std()))
        out["swing_pg"] = float(np.mean(sds))
    else:
        out["swing_pg"] = float("nan")
    tsw = pd.DataFrame(team_sw).T
    tsw["share"] = tsw["swing"] / tsw["swing"].sum() if tsw["swing"].sum() else 0
    out["team_swing"] = tsw.sort_values("share", ascending=False)

    # ---- health: expected points vs the field, weak spots
    you_pg = [sum(xp.at[p, s["gw"]] * k for p, k in mults(s).items()) - 4 * s.get("hits", 0) for s in plan]
    field_pg = [float((eo[s["gw"]] * xp[s["gw"]]).sum()) for s in plan]
    out["you_pg"], out["field_pg"] = you_pg, field_pg
    out["health"] = float(np.mean(you_pg) - np.mean(field_pg))
    weak = []
    started = pd.Series([p for s in plan for p in s["xi"]]).value_counts()
    core = started[started >= max(1, len(plan) / 2)].index
    tot = xp[gws].sum(axis=1)
    owned = set(p for s in plan for p in s["squad"])
    for p in core:
        alt = tot[(P["pos"] == P.at[p, "pos"]) & (P["price"] <= P.at[p, "price"]) & ~P.index.isin(owned)]
        if len(alt) and alt.max() > tot[p] + 1.5:
            a = alt.idxmax()
            weak.append({"pid": p, "alt": a, "gain": float(alt.max() - tot[p]),
                         "price": float(P.at[p, "price"]), "alt_price": float(P.at[a, "price"])})
    out["weak"] = sorted(weak, key=lambda w: -w["gain"])

    # ---- transfer contribution vs making none
    base = list(base_squad)
    base_pts = 0.0
    for s in plan:
        g = s["gw"]
        xi, _ = best_xi(base, xp[g], P["pos"])
        base_pts += sum(xp.at[p, g] for p in xi) + max(xp.at[p, g] for p in xi)
    out["transfer_gain"] = float(sum(you_pg) - base_pts)
    moves = []
    for i, s in enumerate(plan):
        for o, n in s.get("tr", []):
            later = [x["gw"] for x in plan[i:] if n in x["squad"]]
            gain = float(sum(xp.at[n, g] - xp.at[o, g] for g in later))
            near = float(sum(xp.at[n, g] - xp.at[o, g] for g in later[:2]))
            kind = "Fixture target" if gain > 0 and near >= 0.6 * gain and len(later) > 2 else (
                "Upgrade" if gain > 0 else "Sideways")
            moves.append({"gw": s["gw"], "out": o, "in": n, "gain": gain, "kind": kind})
    out["moves"] = moves
    out["hits_total"] = int(sum(s.get("hits", 0) for s in plan))

    # ---- robustness: free transfers and money left after each week's moves
    rob = []
    for s in plan:
        left = max(0, int(s.get("ft", 1)) - len(s.get("tr", []))) if s.get("chip") not in ("Wildcard", "Free Hit") else int(s.get("ft", 1))
        itb = float(s.get("itb", 0))
        state = "At risk" if left == 0 and itb < 1.0 else ("Tight" if left == 0 or itb < 0.5 else "Flexible")
        rob.append({"gw": s["gw"], "ft_left": left, "itb": itb, "state": state})
    out["robust"] = rob

    # ---- availability: autosub risk of the starting XI
    av = []
    sl = slots.groupby(["pid", "gw"]).agg(p_app=("p_app", "max"), xp=("xpts", "sum"))
    for s in plan:
        g = s["gw"]
        pa = [float(sl.at[(p, g), "p_app"]) if (p, g) in sl.index else 0.0 for p in s["xi"]]
        exp_subs = sum(1 - a for a in pa)
        bench_out = [p for p in s["bench"] if P.at[p, "pos"] != "GKP"]
        cover = float(np.mean([xp.at[p, g] for p in bench_out[:2]])) if bench_out else 0.0
        lost = sum((1 - a) * max(0.0, (xp.at[p, g] / a if a > 0.05 else 0) - cover) for p, a in zip(s["xi"], pa))
        av.append({"gw": g, "p_any": 1 - float(np.prod(pa)), "exp_subs": exp_subs, "lost": lost})
    out["avail"] = av

    # ---- points DNA
    parts = ["pts_goals", "pts_assists", "pts_cs", "pts_bonus", "pts_saves", "pts_dc", "pts_app", "pts_conceded", "pts_cards"]
    dna = {k: 0.0 for k in parts}
    counts = {"goals": 0.0, "assists": 0.0, "cs": 0.0, "bonus": 0.0, "saves": 0.0, "dc": 0.0, "apps": 0.0}
    for s in plan:
        g, m = s["gw"], mults(s)
        d = slots[(slots.gw == g) & slots.pid.isin(list(m))]
        for r in d.itertuples():
            k = m[r.pid]
            for c in parts:
                dna[c] += getattr(r, c) * k
            counts["goals"] += r.xg * k
            counts["assists"] += r.xa * k
            counts["cs"] += r.p60 * r.cs_prob * (k if P.at[r.pid, "pos"] in ("GKP", "DEF", "MID") else 0)
            counts["bonus"] += r.pts_bonus * k
            counts["saves"] += r.pts_saves * 3 * k
            counts["dc"] += r.pts_dc / 2 * k
            counts["apps"] += r.p_app * k
    out["dna"], out["dna_counts"] = dna, counts

    # ---- fixture distribution: your team's strength tier vs the opponent's
    tiers = ["Strong", "Medium", "Weak"]
    mat = pd.DataFrame(0.0, index=tiers, columns=tiers)
    for s in plan:
        g, m = s["gw"], mults(s)
        d = slots[(slots.gw == g) & slots.pid.isin(list(m))]
        for r in d.itertuples():
            mat.at[team_tier[r.team], team_tier[r.opp]] += r.xpts * m[r.pid]
    out["fixture_mat"] = mat
    fav = mat.at["Strong", "Medium"] + mat.at["Strong", "Weak"] + mat.at["Medium", "Weak"]
    out["favourable"] = float(fav / mat.values.sum()) if mat.values.sum() else 0.0
    return out


def team_tiers(base_att: pd.Series, base_conc: pd.Series) -> dict:
    """Strong / Medium / Weak by expected goal difference against an average side (7 / 6 / 7 teams)."""
    gd = (np.log(base_att) - np.log(base_conc)).sort_values(ascending=False)
    n = len(gd)
    return {int(t): ("Strong" if i < math.ceil(n * 0.35) else "Medium" if i < n - math.ceil(n * 0.35) else "Weak")
            for i, t in enumerate(gd.index)}
