"""Monte Carlo simulation of a line-up's gameweek score, for the points distribution chart."""
from __future__ import annotations

import numpy as np
import pandas as pd


def simulate(slots: pd.DataFrame, positions: pd.Series, scoring: dict, mult: dict, gw: int,
             n: int = 20000, seed: int = 7) -> np.ndarray:
    """
    mult: player id -> points multiplier (1 starter, 2 captain, 3 triple captain, 1 bench on Bench Boost).
    Appearances, goals, assists and goals conceded are random. Goals conceded are shared by team-mates,
    so defenders' clean sheets move together. Saves, defensive contributions, cards and bonus use their
    expected value given an appearance.
    """
    s = slots[(slots["gw"] == gw) & slots["pid"].isin(list(mult))]
    rng = np.random.default_rng(seed)
    total = np.zeros(n)
    conceded = {}
    for r in s.itertuples():
        key = (r.fid, r.team)
        if key not in conceded:
            conceded[key] = rng.poisson(max(r.xgc, 0.0), n)
        G = conceded[key]
        pa = float(r.p_app)
        if pa <= 1e-6:
            continue
        pos = positions[r.pid]
        app = rng.random(n) < pa
        sixty = app & (rng.random(n) < min(1.0, r.p60 / pa))
        goals = rng.poisson(r.xg / pa, n) * app
        assists = rng.poisson(r.xa / pa, n) * app
        pts = np.where(sixty, scoring["long_play"], np.where(app, scoring["short_play"], 0)).astype(float)
        pts += goals * scoring["goals_scored"][pos] + assists * scoring["assists"]
        pts += (sixty & (G == 0)) * scoring["clean_sheets"][pos]
        pts += app * (G // 2) * scoring["goals_conceded"][pos]
        pts += app * (r.pts_saves + r.pts_dc + r.pts_cards + r.pts_bonus) / pa
        total += pts * mult[r.pid]
    return total


def simulate_many(slots: pd.DataFrame, positions: pd.Series, scoring: dict, mults: list[dict], gw: int,
                  n: int = 10000, seed: int = 11) -> np.ndarray:
    """
    Joint simulation of several line-ups in the same simulated worlds (a shared player scores the same for
    everyone who has him). Returns an array of shape (len(mults), n).
    """
    union = set().union(*[set(m) for m in mults]) if mults else set()
    s = slots[(slots["gw"] == gw) & slots["pid"].isin(list(union))].sort_values(["fid", "team", "pid"])
    rng = np.random.default_rng(seed)
    conceded, per = {}, {}
    for r in s.itertuples():
        key = (r.fid, r.team)
        if key not in conceded:
            conceded[key] = rng.poisson(max(r.xgc, 0.0), n)
        G = conceded[key]
        pa = float(r.p_app)
        if pa <= 1e-6:
            continue
        pos = positions[r.pid]
        app = rng.random(n) < pa
        sixty = app & (rng.random(n) < min(1.0, r.p60 / pa))
        goals = rng.poisson(r.xg / pa, n) * app
        assists = rng.poisson(r.xa / pa, n) * app
        pts = np.where(sixty, scoring["long_play"], np.where(app, scoring["short_play"], 0)).astype(float)
        pts += goals * scoring["goals_scored"][pos] + assists * scoring["assists"]
        pts += (sixty & (G == 0)) * scoring["clean_sheets"][pos]
        pts += app * (G // 2) * scoring["goals_conceded"][pos]
        pts += app * (r.pts_saves + r.pts_dc + r.pts_cards + r.pts_bonus) / pa
        per[r.pid] = per.get(r.pid, 0) + pts
    out = np.zeros((len(mults), n))
    for i, m in enumerate(mults):
        for p, k in m.items():
            if p in per:
                out[i] += per[p] * k
    return out
