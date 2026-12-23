"""Projection model.

Pipeline
  1. Team ratings: Poisson attack/defence fit on recent match xG + goals, with
     bookmaker clean-sheet odds for upcoming fixtures added as heavy observations.
  2. Fixture expected goals (lambda) for every fixture in the horizon. Clean-sheet
     odds or a CS% you type override the model for that fixture.
  3. Minutes: start / sub probabilities from recent gameweeks, scaled by injury
     status, then replaced by any xMins you type.
  4. Per-player rates (xG, xA, saves, defensive actions, cards per 90), shrunk
     toward position averages. Anytime-scorer / assist odds replace the rate for
     the gameweek they are entered for and partly carry forward.
  5. Expected points per fixture from the official FPL scoring rules.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize, nnls
from scipy.stats import nbinom, poisson

POS_LIST = ["GKP", "DEF", "MID", "FWD"]

DEFAULT_SETTINGS = {
    "horizon": 6,
    # odds
    "scorer_margin": 1.20,       # divide anytime-scorer probabilities by this when no team line to normalise to
    "assist_margin": 1.25,
    "cs_margin": 1.05,           # used when only the "Yes" clean-sheet price is entered
    "assist_uplift": 1.15,       # FPL gives more assists than bookmakers settle
    "goal_odds_weight": 1.0,     # 1 = use scorer odds fully in the gameweek they are entered for
    "assist_odds_weight": 0.6,   # assist markets are weaker, so blend with xA
    "carry_forward": 0.5,        # share of odds-implied rate carried into later gameweeks
    "normalize_scorers": True,   # scale scorer odds so the team's goals match its clean-sheet line
    # team ratings
    "rating_xg_share": 0.7,      # target = 70% xG + 30% actual goals
    "rating_half_life": 15.0,    # gameweeks
    "rating_odds_weight": 3.0,   # one fixture's odds count as this many recent matches
    "rating_ridge": 3.0,
    # players
    "minutes_half_life": 4.0,    # gameweeks
    "rate_half_life": 12.0,      # gameweeks
    "dc_threshold_def": 10,      # CBIT needed by defenders for defensive-contribution points
    "dc_threshold_other": 12,    # CBIRT needed by midfielders / forwards
    # top-down split: a team's expected goals in a match are shared among its players
    "team_split": True,
    "own_goal_share": 0.03,      # part of a team's goals that are own goals (credited to nobody)
    "rate_prior_minutes": 300,   # how many minutes of "average player" the xG/xA rates are shrunk with
    # past seasons (fpl/priors.csv): a player's earlier xG/xA per 90 counts like this many extra minutes at most
    "past_season_minutes": 900,  # 0 = ignore past seasons
}

# What FPL pays out per unit of xG / xA, by position: totals of 419 players over 2022/23-2025/26, and alike in every
# season. Forwards get far more FPL assists than their xA (rebounds, penalties won), defenders score less than their xG.
GOALS_PER_XG = {"GKP": 1.0, "DEF": 0.83, "MID": 1.03, "FWD": 0.98}
ASSISTS_PER_XA = {"GKP": 1.3, "DEF": 1.27, "MID": 1.34, "FWD": 2.41}

PRIORS_FILE = Path(__file__).with_name("priors.csv")


@lru_cache(maxsize=1)
def past_seasons():
    """Past-season minutes, xG and xA per player code (built by tools/build_priors.py)."""
    try:
        return pd.read_csv(PRIORS_FILE).set_index("code")
    except (OSError, ValueError):
        return pd.DataFrame(columns=["minutes", "xg", "xa"])


def num(x):
    """Return a float, or None for blanks/NaN/invalid."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def fair_prob(yes, no=None, margin=1.0):
    """Fair probability from decimal odds: both sides normalised, else divided by an assumed margin."""
    yes, no = num(yes), num(no)
    if yes is None or yes <= 1.0:
        return None
    p = 1.0 / yes
    p = p / (p + 1.0 / no) if (no is not None and no > 1.0) else p / margin
    return float(np.clip(p, 0.005, 0.99))


def _decay(age, half_life):
    return np.power(0.5, np.asarray(age, dtype=float) / max(float(half_life), 0.1))


def _e_floor_div(mu, k, jmax=10):
    """E[floor(X / k)] for X ~ Poisson(mu), vectorised."""
    mu = np.asarray(mu, dtype=float)
    out = np.zeros_like(mu)
    for j in range(1, jmax + 1):
        out += poisson.sf(j * k - 1, mu)
    return out


# --------------------------------------------------------------------------- team ratings

def fit_ratings(matches: pd.DataFrame, team_ids, odds_obs, s, last_gw):
    """Poisson rating fit: lambda = exp(mu + home*h + att[scoring] + dfn[conceding])."""
    team_ids = list(team_ids)
    n = len(team_ids)
    idx = {t: i for i, t in enumerate(team_ids)}
    a_i, d_i, hh, y, w = [], [], [], [], []
    share = s["rating_xg_share"]
    for m in matches.itertuples():
        wt = float(_decay(last_gw - m.gw, s["rating_half_life"]))
        for att, dfn, home, xg, g in ((m.home, m.away, 1, m.xg_h, m.g_h), (m.away, m.home, 0, m.xg_a, m.g_a)):
            a_i.append(idx[att]); d_i.append(idx[dfn]); hh.append(home)
            y.append(share * xg + (1 - share) * g); w.append(wt)
    for h, a, lam_h, lam_a in odds_obs:
        for att, dfn, home, lam in ((h, a, 1, lam_h), (a, h, 0, lam_a)):
            if lam is not None:
                a_i.append(idx[att]); d_i.append(idx[dfn]); hh.append(home)
                y.append(lam); w.append(s["rating_odds_weight"])
    if not y:
        z = pd.Series(0.0, index=team_ids)
        return {"mu": math.log(1.35), "home": 0.12, "att": z, "dfn": z.copy()}

    a_i, d_i = np.array(a_i), np.array(d_i)
    hh, y, w = np.array(hh, float), np.array(y, float), np.array(w, float)
    ridge = float(s["rating_ridge"])

    def f(x):
        att, dfn = x[2:2 + n], x[2 + n:]
        eta = x[0] + x[1] * hh + att[a_i] + dfn[d_i]
        lam = np.exp(eta)
        loss = np.sum(w * (lam - y * eta)) + 0.5 * ridge * (att @ att + dfn @ dfn)
        r = w * (lam - y)
        g = np.empty_like(x)
        g[0] = r.sum()
        g[1] = (r * hh).sum()
        g[2:2 + n] = np.bincount(a_i, weights=r, minlength=n) + ridge * att
        g[2 + n:] = np.bincount(d_i, weights=r, minlength=n) + ridge * dfn
        return loss, g

    x0 = np.zeros(2 + 2 * n)
    x0[0] = math.log(max(np.average(y, weights=w), 0.3))
    res = minimize(f, x0, jac=True, method="L-BFGS-B")
    x = res.x
    return {"mu": float(x[0]), "home": float(x[1]),
            "att": pd.Series(x[2:2 + n], index=team_ids), "dfn": pd.Series(x[2 + n:], index=team_ids)}


def fixture_odds_obs(fixtures_h, ov_fixture, s):
    """Market-implied lambdas from clean-sheet odds: P(home CS) = exp(-lambda_away)."""
    out = []
    for f in fixtures_h.itertuples():
        o = ov_fixture.get(str(f.id), {})
        p_hcs = fair_prob(o.get("h_yes"), o.get("h_no"), s["cs_margin"])
        p_acs = fair_prob(o.get("a_yes"), o.get("a_no"), s["cs_margin"])
        lam_a = -math.log(p_hcs) if p_hcs else None
        lam_h = -math.log(p_acs) if p_acs else None
        if lam_h is not None or lam_a is not None:
            out.append((f.team_h, f.team_a, lam_h, lam_a, f.id))
    return out


def fixture_lambdas(fixtures_h, ratings, ov, s):
    """Expected goals for each side of each horizon fixture, with the source of each number."""
    mu, home, att, dfn = ratings["mu"], ratings["home"], ratings["att"], ratings["dfn"]
    tm = ov.get("team", {})
    am = lambda t: float(tm.get(str(t), {}).get("att", 1.0) or 1.0)
    dm = lambda t: float(tm.get(str(t), {}).get("def", 1.0) or 1.0)
    odds = {o[4]: o for o in fixture_odds_obs(fixtures_h, ov.get("fixture", {}), s)}
    rows = []
    for f in fixtures_h.itertuples():
        h, a = f.team_h, f.team_a
        lh = math.exp(mu + home + att[h] + dfn[a]) * am(h) / dm(a)
        la = math.exp(mu + att[a] + dfn[h]) * am(a) / dm(h)
        lh_m, la_m, src_h, src_a = lh, la, "model", "model"
        if f.id in odds:
            if odds[f.id][2] is not None:
                lh, src_h = odds[f.id][2], "odds"
            if odds[f.id][3] is not None:
                la, src_a = odds[f.id][3], "odds"
        lh_base, la_base = lh, la  # model or odds, before any CS% you typed
        o = ov.get("fixture", {}).get(str(f.id), {})
        hcs, acs = num(o.get("h_cs")), num(o.get("a_cs"))
        if hcs is not None and 0 < hcs < 100:
            la, src_a = -math.log(hcs / 100), "manual"
        if acs is not None and 0 < acs < 100:
            lh, src_h = -math.log(acs / 100), "manual"
        rows.append({"fid": f.id, "gw": f.event, "kickoff": f.kickoff_time, "home": h, "away": a,
                     "lam_h_model": lh_m, "lam_a_model": la_m, "lam_h_base": lh_base, "lam_a_base": la_base,
                     "lam_h": lh, "lam_a": la,
                     "src_h": src_h, "src_a": src_a})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- players

def _team_fixture_counts(fixtures, gws):
    f = fixtures[fixtures["event"].isin(gws)]
    c = pd.concat([f[["team_h", "event"]].rename(columns={"team_h": "team"}),
                   f[["team_a", "event"]].rename(columns={"team_a": "team"})])
    return c.groupby(["team", "event"]).size().rename("nfix").reset_index().rename(columns={"event": "gw"})


def minutes_profile(core, hist, s):
    """Start/sub probabilities and minutes per start/sub appearance, recency weighted."""
    players = core["players"]
    finished = sorted(hist["gw"].unique()) if len(hist) else []
    prof = pd.DataFrame(index=players["id"])
    prof["p_start"], prof["mis"], prof["s60"], prof["p_sub"], prof["mib"] = 0.2, 80.0, 0.8, 0.1, 20.0
    if not finished:
        prof["base_xmins"] = prof.p_start * prof.mis + prof.p_sub * prof.mib
        return prof

    h = hist.merge(players[["id", "team", "join_date"]], left_on="pid", right_on="id", how="inner")
    h = h.merge(_team_fixture_counts(core["fixtures"], finished), on=["team", "gw"], how="left")
    h = h[h["nfix"].fillna(0) > 0]
    deadlines = core["events"].set_index("id")["deadline_time"].str[:10]
    joined = pd.to_datetime(h["join_date"], errors="coerce")
    h = h[~(joined > pd.to_datetime(h["gw"].map(deadlines)))]

    last = max(finished)
    w = _decay(last - h["gw"], s["minutes_half_life"]) * h["nfix"]
    start_pm = (h["starts"] / h["nfix"]).clip(0, 1)
    mins_pm = h["minutes"] / h["nfix"]
    sub_pm = ((h["minutes"] > 0).astype(float) - start_pm).clip(0, 1)
    d = pd.DataFrame({
        "pid": h["pid"], "w": w,
        "ws": w * start_pm, "wsub": w * sub_pm,
        "wmins_s": w * np.where(h["starts"] > 0, mins_pm, 0) ,
        "ws60": w * np.where((h["starts"] > 0) & (mins_pm >= 60), start_pm, 0),
        "wmins_b": w * np.where((h["starts"] == 0) & (h["minutes"] > 0), mins_pm, 0),
    })
    g = d.groupby("pid").sum()
    # Light priors. With heavier ones (0.5 and 1.0) players who started the last three matches got 72 minutes on
    # average; over GW4-16 they got 80 when they played, and known absences are already in availability().
    k, m = 0.2, 0.4
    prof.loc[g.index, "p_start"] = (g.ws + k * 0.2) / (g.w + k)
    prof.loc[g.index, "p_sub"] = (g.wsub + k * 0.1) / (g.w + k)
    prof.loc[g.index, "mis"] = (g.wmins_s + m * 80) / (g.ws + m)
    prof.loc[g.index, "s60"] = (g.ws60 + m * 0.8) / (g.ws + m)
    prof.loc[g.index, "mib"] = (g.wmins_b + 1.0 * 20) / (g.wsub + 1.0)
    gk = players.set_index("id")["pos"] == "GKP"
    prof.loc[gk[gk].index, "mib"] = prof.loc[gk[gk].index, "mib"].clip(upper=45)
    prof["base_xmins"] = prof.p_start * prof.mis + prof.p_sub * prof.mib
    return prof


def availability(status, chance, k):
    """Multiplier on minutes for a gameweek k steps ahead (0 = next) from FPL injury flags."""
    c = np.where(np.isnan(chance), 100.0, chance) / 100.0
    k = np.asarray(k, dtype=float)
    ramp = c + (1 - c) * np.clip(k / 3.0, 0, 1)
    return np.select(
        [status == "a", np.isin(status, ["u", "n"]), status == "s"],
        [1.0, 0.0, np.where(k == 0, 0.0, 1.0)],
        default=ramp,
    )


def player_rates(core, hist, s):
    """Per-90 rates shrunk toward position averages. For xG and xA, the player's past seasons are added as
    extra minutes first, so new arrivals and players with few minutes start from their own record."""
    players = core["players"].set_index("id")
    rates = pd.DataFrame(index=players.index)
    kp = float(s.get("rate_prior_minutes", 450))
    cols = {"xg": kp, "xa": kp, "saves": 360, "dc": 270, "yc": 900, "rc": 3000}
    if hist.empty:
        for c in cols:
            rates[c] = 0.0
        return rates
    h = hist[hist["pid"].isin(players.index)].copy()
    h["pos"] = h["pid"].map(players["pos"])
    last = h["gw"].max()
    h["w"] = _decay(last - h["gw"], s["rate_half_life"])
    tot = h.groupby("pos")[list(cols) + ["minutes"]].sum()
    for c in cols:
        h["w_" + c] = h["w"] * h[c]
    h["w_min"] = h["w"] * h["minutes"]
    g = h.groupby("pid")[[f"w_{c}" for c in cols] + ["w_min"]].sum()
    pos = players["pos"]
    cap = float(s.get("past_season_minutes", 0) or 0)
    past = past_seasons()
    use_past = cap > 0 and "code" in players and len(past)
    if use_past:
        pp = past.reindex(players["code"].values)
        pm = pp["minutes"].fillna(0).values
        eff = pm * cap / (pm + cap)                     # saturates at `cap` for players with long records
        scale = np.where(pm > 0, eff / np.maximum(pm, 1e-9), 0.0)
    for c, K in cols.items():
        prior90 = (tot[c] / tot["minutes"].clip(lower=1) * 90).reindex(pos.values).values
        wx = g[f"w_{c}"].reindex(players.index).fillna(0).values
        wm = g["w_min"].reindex(players.index).fillna(0).values
        if use_past and c in ("xg", "xa"):
            wx = wx + pp[c].fillna(0).values * scale
            wm = wm + eff
        rates[c] = (wx + prior90 * K / 90) / ((wm + K) / 90)
    rates.loc[pos != "GKP", "saves"] = 0.0
    rates.loc[pos == "GKP", "dc"] = 0.0
    return rates


# How many "average" bonus points a player's own bonus record is mixed with. Bonus is mostly luck over a few months:
# replaying 2021/22-2026/27 week by week, 24 beat both no player factor and a light 2, which overreacted 3-4 times.
BONUS_SHRINK = 24.0
BONUS_FEATURES = ["g_gkdef", "g_mid", "g_fwd", "assists", "cs_gkdef", "cs_mid", "p60", "saves3", "dc_hit"]


def _bonus_features(pos, goals, assists, cs, p60, saves, dc_hit):
    gkdef = np.isin(pos, ["GKP", "DEF"]).astype(float)
    mid = (pos == "MID").astype(float)
    fwd = (pos == "FWD").astype(float)
    return np.column_stack([goals * gkdef, goals * mid, goals * fwd, assists, cs * gkdef, cs * mid,
                            p60, saves / 3.0 * (pos == "GKP"), dc_hit])


def fit_bonus(core, hist, s):
    """Non-negative regression of bonus on goals, assists, clean sheets etc., plus a per-player factor."""
    players = core["players"].set_index("id")
    default = np.array([1.1, 1.0, 0.9, 0.5, 0.35, 0.05, 0.08, 0.2, 0.1])
    factor = pd.Series(1.0, index=players.index)
    if hist.empty:
        return default, factor
    h = hist[(hist["minutes"] > 0) & hist["pid"].isin(players.index)].copy()
    pos = h["pid"].map(players["pos"]).values
    thr = np.where(pos == "DEF", s["dc_threshold_def"], s["dc_threshold_other"])
    dc_hit = ((h["dc"].values >= thr) & (pos != "GKP")).astype(float)
    X = _bonus_features(pos, h["goals"].values, h["assists"].values, h["cs"].values,
                        (h["minutes"].values >= 60).astype(float), h["saves"].values, dc_hit)
    coef, _ = nnls(X, h["bonus"].values.astype(float))
    if not np.isfinite(coef).all() or coef.sum() == 0:
        coef = default
    h["fit"] = X @ coef
    g = h.groupby("pid")[["bonus", "fit"]].sum()
    factor.loc[g.index] = ((g["bonus"] + BONUS_SHRINK) / (g["fit"] + BONUS_SHRINK)).clip(0.5, 2.0)
    return coef, factor


def split_minutes(M, ps0, pb0, mis0, mib0, s60_0):
    """Turn an expected-minutes number into start/sub probabilities, keeping the player's shape."""
    M = np.clip(np.asarray(M, float), 0, 95)
    base = ps0 * mis0 + pb0 * mib0
    has = base > 1e-6
    r = np.where(has, M / np.where(has, base, 1.0), 0.0)
    ps = np.where(has, ps0 * r, np.minimum(1.0, M / 85.0))
    pb = np.where(has, pb0 * r, 0.0)
    mis = np.where(has, mis0, 85.0)
    mib = np.where(has, mib0, 20.0)
    cap = ps > 1
    ps = np.minimum(ps, 1.0)
    pb = np.where(cap, 0.0, pb)
    mis = np.where(cap, M, mis)
    over = ps + pb > 1
    pb = np.where(over, 1 - ps, pb)
    mis = np.where(over, (M - pb * mib) / np.maximum(ps, 1e-9), mis)
    mis = np.clip(mis, 1, 95)
    lift = np.clip((mis - mis0) / np.maximum(90 - mis0, 1), 0, 1)
    s60 = np.where(has, s60_0 + (1 - s60_0) * lift, np.where(mis >= 60, 0.9, 0.0))
    return ps, pb, mis, mib, s60


# --------------------------------------------------------------------------- projections

def run(core, hist, matches, ov, s):
    players = core["players"].set_index("id")
    sc = core["scoring"]
    next_gw = core["next_gw"]
    gws = [g for g in range(next_gw, min(38, next_gw + int(s["horizon"]) - 1) + 1)]
    fixtures_h = core["fixtures"][core["fixtures"]["event"].isin(gws) & ~core["fixtures"]["started"]]

    last_gw = int(matches["gw"].max()) if len(matches) else 0
    odds_obs = [o[:4] for o in fixture_odds_obs(fixtures_h, ov.get("fixture", {}), s)]
    ratings = fit_ratings(matches, core["teams"]["id"], odds_obs, s, last_gw)
    fx = fixture_lambdas(fixtures_h, ratings, ov, s)

    prof = minutes_profile(core, hist, s)
    rates = player_rates(core, hist, s)
    bcoef, bfactor = fit_bonus(core, hist, s)
    base_att = np.exp(ratings["mu"] + ratings["home"] / 2 + ratings["att"])
    base_conc = np.exp(ratings["mu"] + ratings["home"] / 2 + ratings["dfn"])

    pov = ov.get("player", {})
    podds = ov.get("player_odds", {})
    # FPL assists per goal this season (FPL also credits fouls won, rebounds and own-goal assists).
    apg = float(np.clip(hist["assists"].sum() / max(hist["goals"].sum(), 1), 0.6, 1.1)) if len(hist) else 0.9

    def pget(pid, key):
        return num(pov.get(str(pid), {}).get(key))

    # Default (model) values shown in the override tables.
    defaults = pd.DataFrame(index=players.index)
    defaults["xg90"] = rates["xg"]
    defaults["xa90"] = rates["xa"]
    for i, gw in enumerate(gws):
        defaults[f"mins_{gw}"] = prof["base_xmins"] * availability(
            players["status"].values, players["chance"].values.astype(float), i)

    # Rate used for each player before any odds carry-forward.
    rate_g = pd.Series([pget(p, "xg90") for p in players.index], index=players.index, dtype=float)
    rate_a = pd.Series([pget(p, "xa90") for p in players.index], index=players.index, dtype=float)
    g_over, a_over = rate_g.notna(), rate_a.notna()
    rate_g = rate_g.fillna(rates["xg"])
    rate_a = rate_a.fillna(rates["xa"])
    carry_g, carry_a = rate_g.copy(), rate_a.copy()

    # One row per player per fixture.
    sides = pd.concat([
        fx.assign(team=fx.home, opp=fx.away, is_home=1, lam_for=fx.lam_h, lam_against=fx.lam_a, src_for=fx.src_h),
        fx.assign(team=fx.away, opp=fx.home, is_home=0, lam_for=fx.lam_a, lam_against=fx.lam_h, src_for=fx.src_a),
    ])[["fid", "gw", "kickoff", "team", "opp", "is_home", "lam_for", "lam_against", "src_for"]]
    sides = sides.sort_values(["kickoff", "fid"])
    sides["match_no"] = sides.groupby(["team", "gw"]).cumcount()
    pl = players.reset_index()[["id", "team", "pos", "status", "chance"]].rename(columns={"id": "pid"})
    slots = pl.merge(sides, on="team", how="inner").reset_index(drop=True)

    out = []
    for i, gw in enumerate(gws):
        sl = slots[slots["gw"] == gw].copy()
        if sl.empty:
            continue
        pid = sl["pid"].values
        pos = sl["pos"].values
        M = defaults.loc[pid, f"mins_{gw}"].values.copy()
        for j, p in enumerate(pid):
            m = num(pov.get(str(p), {}).get("mins", {}).get(str(gw)))
            if m is not None:
                M[j] = m
        pr = prof.loc[pid]
        ps, pb, mis, mib, s60 = split_minutes(M, pr.p_start.values, pr.p_sub.values, pr.mis.values,
                                              pr.mib.values, pr.s60.values)
        p_app = np.clip(ps + pb, 0, 1)
        p60 = ps * s60
        p159 = np.clip(p_app - p60, 0, 1)
        m_app = np.where(p_app > 0, M / np.maximum(p_app, 1e-9), 0)

        team = sl["team"].values
        mult_att = sl["lam_for"].values / base_att.loc[team].values
        mult_conc = sl["lam_against"].values / base_conc.loc[team].values

        # If a team's expected minutes add up to less than 11 x 90, the missing minutes go to someone:
        # share them out in proportion so the team's attack isn't understated (capped at +15%).
        grp_key = sl["fid"].values * 100 + team
        team_mins = pd.Series(M).groupby(grp_key).transform("sum").values
        if s.get("team_split", True):
            # Top-down: the team's expected goals in this match (from the ratings, odds or your CS%) are
            # shared among its players by xG rate x expected minutes x goals per xG for the position; assists
            # likewise, scaled by FPL's assists-per-goal. Team and player numbers then always add up.
            cover = np.clip(team_mins / 990.0, 0.0, 1.0)
            lam_f = sl["lam_for"].values
            fg = np.array([GOALS_PER_XG[p] for p in pos])
            fa = np.array([ASSISTS_PER_XA[p] for p in pos])
            wg = carry_g.loc[pid].values * M / 90 * fg
            wa = carry_a.loc[pid].values * M / 90 * fa
            sg = pd.Series(wg).groupby(grp_key).transform("sum").values
            sa = pd.Series(wa).groupby(grp_key).transform("sum").values
            xg_model = np.where(sg > 0, wg / np.maximum(sg, 1e-9), 0) * lam_f * (1 - s["own_goal_share"]) * cover
            xa_model = np.where(sa > 0, wa / np.maximum(sa, 1e-9), 0) * lam_f * apg * cover
        else:
            fg = fa = np.ones(len(pid))
            fill = np.clip(990.0 / np.maximum(team_mins, 1.0), 1.0, 1.15)
            xg_model = carry_g.loc[pid].values * M / 90 * mult_att * fill
            xa_model = carry_a.loc[pid].values * M / 90 * mult_att * fill

        # Bookmaker odds for this gameweek (first match of a double gameweek).
        go = podds.get(str(gw), {})
        gs = np.array([num(go.get(str(p), {}).get("gs")) if mn == 0 else None
                       for p, mn in zip(pid, sl["match_no"].values)], dtype=float)
        ast = np.array([num(go.get(str(p), {}).get("ast")) if mn == 0 else None
                        for p, mn in zip(pid, sl["match_no"].values)], dtype=float)
        has_gs = np.isfinite(gs) & (gs > 1)
        has_as = np.isfinite(ast) & (ast > 1)

        p_raw = np.where(has_gs, 1 / np.where(has_gs, gs, 2), 0)
        lam_raw = -np.log(1 - np.clip(p_raw, 0, 0.97)) * p_app
        lam_marg = -np.log(1 - np.clip(p_raw / s["scorer_margin"], 0, 0.97)) * p_app
        xg_odds = lam_marg.copy()
        if s["normalize_scorers"] and has_gs.any():
            df = pd.DataFrame({"fid": sl["fid"].values, "team": team, "has": has_gs, "raw": lam_raw,
                               "model": np.where(has_gs, 0, xg_model), "lam": sl["lam_for"].values,
                               "src": sl["src_for"].values})
            grp = df.groupby(["fid", "team"]).agg(raw=("raw", "sum"), model=("model", "sum"),
                                                  lam=("lam", "first"), src=("src", "first"))
            fac = ((grp["lam"] * 0.97 - grp["model"]) / grp["raw"].replace(0, np.nan)).clip(0.55, 1.0)
            fac = fac.where(grp["src"] != "model")  # only normalise to a market (or manual) team line
            f_slot = pd.Series(list(zip(df.fid, df.team))).map(fac.to_dict()).values.astype(float)
            xg_odds = np.where(np.isfinite(f_slot), lam_raw * f_slot, lam_marg)
        wg = s["goal_odds_weight"]
        xg = np.where(has_gs, wg * xg_odds + (1 - wg) * xg_model, xg_model)

        pa = np.where(has_as, 1 / np.where(has_as, ast, 2) / s["assist_margin"], 0)
        xa_odds = -np.log(1 - np.clip(pa, 0, 0.97)) * s["assist_uplift"] * p_app
        wa = s["assist_odds_weight"]
        xa = np.where(has_as, wa * xa_odds + (1 - wa) * xa_model, xa_model)

        # Carry odds-implied rates into later gameweeks (unless you typed an xG/90).
        cf = s["carry_forward"]
        denom = M / 90 * mult_att
        ok = denom > 0.05
        for arr, has, carry, over, base, per in ((xg, has_gs, carry_g, g_over, rate_g, fg),
                                                 (xa, has_as, carry_a, a_over, rate_a, fa)):
            sel = has & ok
            if sel.any():
                ids = pid[sel]
                implied = arr[sel] / denom[sel] / per[sel]  # back to an xG / xA rate
                keep = ~over.loc[ids].values
                carry.loc[ids[keep]] = cf * implied[keep] + (1 - cf) * base.loc[ids[keep]].values

        lam_ag = sl["lam_against"].values
        p_cs = np.exp(-lam_ag)
        conc = _e_floor_div(lam_ag * np.minimum(m_app, 90) / 90, 2) * p_app
        sv_mu = rates.loc[pid, "saves"].values * m_app / 90 * mult_conc
        saves3 = _e_floor_div(sv_mu, 3) * p_app
        dc_mu = rates.loc[pid, "dc"].values * m_app / 90 * np.power(np.clip(mult_conc, 0.3, 3), 0.3)
        thr = np.where(pos == "DEF", s["dc_threshold_def"], s["dc_threshold_other"])
        r_nb = 15.0
        p_dc = np.where(dc_mu > 0, nbinom.sf(thr - 1, r_nb, r_nb / (r_nb + np.maximum(dc_mu, 1e-9))), 0) * p_app
        p_dc = np.where(pos == "GKP", 0, p_dc)

        gpts = np.array([sc["goals_scored"][p] for p in pos], float)
        cspts = np.array([sc["clean_sheets"][p] for p in pos], float)
        gcpts = np.array([sc["goals_conceded"][p] for p in pos], float)
        dcpts = np.array([sc["defensive_contribution"][p] for p in pos], float)

        X = _bonus_features(pos, xg, xa, p60 * p_cs, p60, sv_mu * p_app, p_dc)
        bonus = (X @ bcoef) * bfactor.loc[pid].values

        res = pd.DataFrame({
            "pid": pid, "gw": gw, "fid": sl["fid"].values, "team": team, "opp": sl["opp"].values,
            "p_app": p_app,
            "is_home": sl["is_home"].values, "match_no": sl["match_no"].values, "xmins": M, "p_start": ps, "p60": p60,
            "xg": xg, "xa": xa, "xg_model": xg_model, "xa_model": xa_model,
            "cs_prob": p_cs, "xgc": lam_ag, "lam_for": sl["lam_for"].values,
            "pts_app": sc["long_play"] * p60 + sc["short_play"] * p159,
            "pts_goals": gpts * xg,
            "pts_assists": sc["assists"] * xa,
            "pts_cs": cspts * p60 * p_cs,
            "pts_conceded": gcpts * conc,
            "pts_saves": sc["saves"] * saves3,
            "pts_dc": dcpts * p_dc,
            "pts_cards": (sc["yellow_cards"] * rates.loc[pid, "yc"].values
                          + sc["red_cards"] * rates.loc[pid, "rc"].values) * M / 90,
            "pts_bonus": bonus,
            "odds_g": has_gs, "odds_a": has_as,
        })
        out.append(res)

    slots_out = pd.concat(out, ignore_index=True) if out else pd.DataFrame()

    # Bonus override: you type the bonus per 90; fixture-to-fixture variation is kept.
    if len(slots_out):
        agg = slots_out.groupby("pid")[["pts_bonus", "xmins"]].sum()
        b90 = (agg["pts_bonus"] / agg["xmins"].replace(0, np.nan) * 90).fillna(0)
        defaults["bonus90"] = b90.reindex(players.index).fillna(0)
        bo = pd.Series({int(k): num(v.get("bonus90")) for k, v in pov.items()}, dtype=float).dropna()
        bo = bo[bo.index.isin(players.index)]
        if len(bo):
            fac = (bo / defaults.loc[bo.index, "bonus90"].replace(0, np.nan))
            m = slots_out["pid"].isin(bo.index)
            f = slots_out.loc[m, "pid"].map(fac)
            flat = slots_out.loc[m, "pid"].map(bo) * slots_out.loc[m, "xmins"] / 90
            slots_out.loc[m, "pts_bonus"] = np.where(f.notna(), slots_out.loc[m, "pts_bonus"] * f, flat)
        pts_cols = [c for c in slots_out.columns if c.startswith("pts_")]
        slots_out["xpts"] = slots_out[pts_cols].sum(axis=1)
    else:
        defaults["bonus90"] = 0.0

    xp = (slots_out.pivot_table(index="pid", columns="gw", values="xpts", aggfunc="sum")
          .reindex(index=players.index, columns=gws).fillna(0.0)) if len(slots_out) else \
        pd.DataFrame(0.0, index=players.index, columns=gws)

    return {"gws": gws, "fixtures": fx, "ratings": ratings, "profile": prof, "rates": rates,
            "defaults": defaults, "slots": slots_out, "xp": xp,
            "base_att": base_att, "base_conc": base_conc, "bonus_coef": dict(zip(BONUS_FEATURES, bcoef))}
