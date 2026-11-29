"""Multi-gameweek transfer planner (mixed-integer program solved with PuLP/CBC)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pulp

POS_COUNT = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
LINEUP_MIN = {"GKP": 1, "DEF": 3, "MID": 2, "FWD": 1}
LINEUP_MAX = {"GKP": 1, "DEF": 5, "MID": 5, "FWD": 3}


def best_xi(squad, xp_gw: pd.Series, pos: pd.Series):
    """Best valid line-up from a 15-man squad for one gameweek (greedy is optimal for FPL formations).
    Returns (lineup, bench) with bench ordered GK first, then outfield by expected points."""
    by = lambda ids: sorted(ids, key=lambda p: -xp_gw.get(p, 0.0))
    gks = by([p for p in squad if pos[p] == "GKP"])
    out = by([p for p in squad if pos[p] != "GKP"])
    xi = gks[:1]
    count = {k: 0 for k in POS_COUNT}
    for ps in ("DEF", "MID", "FWD"):  # formation minimums first
        for p in [q for q in out if pos[q] == ps][:LINEUP_MIN[ps]]:
            xi.append(p)
            count[ps] += 1
    for p in out:
        if len(xi) == 11:
            break
        if p not in xi and count[pos[p]] < LINEUP_MAX[pos[p]]:
            xi.append(p)
            count[pos[p]] += 1
    bench = gks[1:] + [p for p in out if p not in xi]
    return xi, bench


def rule_match(r: dict, p, pos, team, price, players) -> bool:
    """Does player p fit a rule's filters (position, club, max price, on penalties)?"""
    if r.get("pos") not in (None, "Any", "players") and pos[p] != r["pos"]:
        return False
    if r.get("team") and team[p] != int(r["team"]):
        return False
    if r.get("max_price") and price[p] > float(r["max_price"]) + 1e-9:
        return False
    if r.get("pens") and not (players.at[p, "pen_order"] == 1 if "pen_order" in players.columns else False):
        return False
    return True


def rule_text(r: dict, team_names: dict | None = None) -> str:
    what = {"GKP": "goalkeepers", "DEF": "defenders", "MID": "midfielders", "FWD": "forwards"}.get(r.get("pos"), "players")
    if r.get("team"):
        what += f" from {(team_names or {}).get(int(r['team']), r['team'])}"
    if r.get("max_price"):
        what += f" under £{float(r['max_price']):.1f}m"
    if r.get("pens"):
        what += " on penalties"
    span = f"GW{r['gw_from']}" if r["gw_from"] == r["gw_to"] else f"GW{r['gw_from']}–GW{r['gw_to']}"
    if r.get("kind") == "nobuy":
        return f"Must not buy {what} in {span}"
    lead = "Must have" if r.get("kind") == "must" else "Prefer to have"
    tail = f", worth {float(r.get('bonus', 1)):g} pts per GW" if r.get("kind") == "prefer" else ""
    return f"{lead} {r.get('op', 'at least')} {int(r.get('n', 1))} {what} in {span}{tail}"


def _candidates(xp, players, keep, pool):
    """Keep the solver small: best players per position, cheap bench options, and anything forced."""
    tot = xp.sum(axis=1)
    ids = set(keep)
    for pos, n in pool.items():
        p = players[players["pos"] == pos]
        ids |= set(tot.loc[p.index].sort_values(ascending=False).index[:n])
        cheap = p[p["price"] <= p["price"].min() + 0.5].index
        ids |= set(tot.loc[cheap].sort_values(ascending=False).index[:6])
    return sorted(i for i in ids if i in xp.index)


def solve(xp: pd.DataFrame, players: pd.DataFrame, *, squad=None, sell_prices=None, bank=100.0, ft=1,
          decay=0.9, bench_weight=0.15, bench_gk_weight=0.03, hit_cost=4, allow_hits=True,
          max_transfers=None, ft_value=1.0, locks=(), bans=(), chips=None, time_limit=60,
          pool=None, lock_gw=None, ban_gw=None, risk=0.0, sigma=None, rules=None):
    """
    xp: expected points, index = player id, columns = gameweeks (in order).
    players: indexed by id with columns name, pos, team, price.
    squad: current 15 player ids (None = build a squad from scratch with `bank` as the budget).
    chips: {"wc": gw, "fh": gw, "bb": gw, "tc": gw} (any subset).
    lock_gw / ban_gw: {gw: [player ids]}: must / must not be in the squad in that gameweek.
    """
    chips = {k: v for k, v in (chips or {}).items() if v}
    gws = list(xp.columns)
    T = len(gws)
    scratch = not squad
    squad = list(squad or [])
    sell_prices = dict(sell_prices or {})
    lock_gw = {int(g): set(v) for g, v in (lock_gw or {}).items()}
    ban_gw = {int(g): set(v) for g, v in (ban_gw or {}).items()}
    pool = pool or {"GKP": 14, "DEF": 45, "MID": 55, "FWD": 25}
    week_locks = set().union(*lock_gw.values()) if lock_gw else set()
    # Players a "must have / prefer" rule can only be met with (e.g. cheap defenders) join the candidate pool.
    rule_keep = set()
    for r in rules or []:
        if r.get("kind") in ("must", "prefer") and r.get("op") == "at least":
            ok = [p for p in xp.index if rule_match(r, p, players["pos"], players["team"], players["price"], players)]
            rule_keep |= set(xp.loc[ok].sum(axis=1).sort_values(ascending=False).index[:12])
    cand = _candidates(xp, players, set(squad) | set(locks) | week_locks | rule_keep, pool)
    cand = [p for p in cand if p not in bans or p in squad]
    P = cand
    pos = players.loc[P, "pos"].to_dict()
    team = players.loc[P, "team"].to_dict()
    buy = players.loc[P, "price"].to_dict()
    sell = {p: sell_prices.get(p, buy[p]) for p in P}
    owned = {p: 1 if p in squad else 0 for p in P}
    teams = sorted(set(team.values()))
    X = xp.loc[P]

    prob = pulp.LpProblem("fpl", pulp.LpMaximize)
    B = pulp.LpBinary
    sq = pulp.LpVariable.dicts("sq", (P, range(T)), cat=B)
    ln = pulp.LpVariable.dicts("ln", (P, range(T)), cat=B)
    cp = pulp.LpVariable.dicts("cp", (P, range(T)), cat=B)
    tin = pulp.LpVariable.dicts("in", (P, range(T)), cat=B)
    tout = pulp.LpVariable.dicts("out", (P, range(T)), cat=B)
    itb = pulp.LpVariable.dicts("itb", range(T), lowBound=0)
    ftv = pulp.LpVariable.dicts("ft", range(T + 1), lowBound=0, upBound=5, cat="Integer")
    hits = pulp.LpVariable.dicts("hits", range(T), lowBound=0, cat="Integer")

    gw_idx = {g: i for i, g in enumerate(gws)}
    wc_i = gw_idx.get(chips.get("wc"))
    fh_i = gw_idx.get(chips.get("fh"))
    bb_i = gw_idx.get(chips.get("bb"))
    tc_i = gw_idx.get(chips.get("tc"))
    if scratch:
        wc_i = 0
    if fh_i is not None:
        fsq = pulp.LpVariable.dicts("fsq", P, cat=B)
        fln = pulp.LpVariable.dicts("fln", P, cat=B)
        fcp = pulp.LpVariable.dicts("fcp", P, cat=B)

    def squad_rules(v, tag):
        prob.addConstraint(pulp.lpSum(v[p] for p in P) == 15, f"n_{tag}")
        for ps, n in POS_COUNT.items():
            prob.addConstraint(pulp.lpSum(v[p] for p in P if pos[p] == ps) == n, f"pos_{ps}_{tag}")
        for t in teams:
            prob.addConstraint(pulp.lpSum(v[p] for p in P if team[p] == t) <= 3, f"team_{t}_{tag}")

    def lineup_rules(s, l, c, tag):
        for p in P:
            prob.addConstraint(l[p] <= s[p], f"ls_{p}_{tag}")
            prob.addConstraint(c[p] <= l[p], f"cl_{p}_{tag}")
        prob.addConstraint(pulp.lpSum(l[p] for p in P) == 11, f"l11_{tag}")
        prob.addConstraint(pulp.lpSum(c[p] for p in P) == 1, f"c1_{tag}")
        for ps in POS_COUNT:
            n = pulp.lpSum(l[p] for p in P if pos[p] == ps)
            prob.addConstraint(n >= LINEUP_MIN[ps], f"lmin_{ps}_{tag}")
            prob.addConstraint(n <= LINEUP_MAX[ps], f"lmax_{ps}_{tag}")

    prob.addConstraint(ftv[0] == (1 if scratch else int(ft)), "ft0")
    obj = []
    for i in range(T):
        g = gws[i]
        prev = {p: (owned[p] if i == 0 else sq[p][i - 1]) for p in P}
        itb_prev = bank if i == 0 else itb[i - 1]
        for p in P:
            prob.addConstraint(sq[p][i] == prev[p] + tin[p][i] - tout[p][i], f"flow_{p}_{i}")
            prob.addConstraint(tin[p][i] + tout[p][i] <= 1, f"io_{p}_{i}")
            if p in locks:
                prob.addConstraint(sq[p][i] == 1, f"lock_{p}_{i}")
            if p in bans:
                prob.addConstraint(sq[p][i] == 0 if p not in squad else tin[p][i] == 0, f"ban_{p}_{i}")
            if p in lock_gw.get(g, ()):
                prob.addConstraint((fsq[p] if i == fh_i else sq[p][i]) == 1, f"lockw_{p}_{i}")
            if p in ban_gw.get(g, ()):
                prob.addConstraint((fsq[p] if i == fh_i else sq[p][i]) == 0, f"banw_{p}_{i}")
        if scratch and i == 0:
            spend = pulp.lpSum(buy[p] * tin[p][i] for p in P)
            prob.addConstraint(itb[i] == itb_prev - spend, f"bud_{i}")
        else:
            prob.addConstraint(itb[i] == itb_prev + pulp.lpSum(sell[p] * tout[p][i] for p in P)
                               - pulp.lpSum(buy[p] * tin[p][i] for p in P), f"bud_{i}")
        squad_rules({p: sq[p][i] for p in P}, f"s{i}")
        n_tr = pulp.lpSum(tin[p][i] for p in P)

        # Wildcard / Free Hit week: banked free transfers are kept as they are (none used, none added).
        if i == wc_i:
            prob.addConstraint(hits[i] == 0, f"hit_{i}")
            prob.addConstraint(ftv[i + 1] <= (1 if scratch and i == 0 else ftv[i]), f"ftn_{i}")
        elif i == fh_i:
            prob.addConstraint(n_tr == 0, f"fh_nt_{i}")
            prob.addConstraint(hits[i] == 0, f"hit_{i}")
            prob.addConstraint(ftv[i + 1] <= ftv[i], f"ftn_{i}")
        else:
            prob.addConstraint(hits[i] >= n_tr - ftv[i], f"hit_{i}")
            prob.addConstraint(ftv[i + 1] <= ftv[i] - n_tr + 1 + hits[i], f"ftn_{i}")
            if not allow_hits:
                prob.addConstraint(hits[i] == 0, f"nohit_{i}")
            if max_transfers is not None:
                prob.addConstraint(n_tr <= int(max_transfers), f"maxt_{i}")
        prob.addConstraint(ftv[i + 1] >= 1, f"ftmin_{i}")

        w = decay ** i
        cap_extra = 2 if i == tc_i else 1
        if i == fh_i:
            squad_rules(fsq, "fh")
            lineup_rules(fsq, fln, fcp, "fh")
            value = pulp.lpSum(sell[p] * prev[p] for p in P) if i > 0 else sum(sell[p] * owned[p] for p in P)
            prob.addConstraint(pulp.lpSum(buy[p] * fsq[p] for p in P) <= itb_prev + value, "fh_bud")
            s_, l_, c_ = fsq, fln, fcp
            # The main squad's line-up this week doesn't score; still needs to be valid.
            lineup_rules({p: sq[p][i] for p in P}, {p: ln[p][i] for p in P}, {p: cp[p][i] for p in P}, f"l{i}")
        else:
            s_ = {p: sq[p][i] for p in P}
            l_ = {p: ln[p][i] for p in P}
            c_ = {p: cp[p][i] for p in P}
            lineup_rules(s_, l_, c_, f"l{i}")
        bonus_terms = []
        for j, r in enumerate(rules or []):
            if not (int(r.get("gw_from", g)) <= g <= int(r.get("gw_to", g))):
                continue
            S = [p for p in P if rule_match(r, p, pos, team, buy, players)]
            if r.get("kind") == "nobuy":
                for p in S:
                    prob.addConstraint(tin[p][i] == 0, f"r{j}_nb_{p}_{i}")
                continue
            n_have = pulp.lpSum(s_[p] for p in S)
            n = int(r.get("n", 1))
            if r.get("kind") == "must":
                prob.addConstraint(n_have >= n if r.get("op") == "at least" else n_have <= n, f"r{j}_{i}")
            else:  # preference: a bonus in the objective when it holds
                y = pulp.LpVariable(f"ry{j}_{i}", cat=B)
                prob.addConstraint(n_have >= n * y if r.get("op") == "at least" else n_have <= n + 15 * (1 - y),
                                   f"r{j}_{i}")
                bonus_terms.append(float(r.get("bonus", 1.0)) * y)
        pts = list(bonus_terms)
        for p in P:
            x = float(X.at[p, g])
            if risk and sigma is not None and p in sigma.index:
                x += 0.35 * float(risk) * float(sigma.at[p, g])  # aggressive likes upside, cautious likes steady
            pts.append(x * l_[p] + cap_extra * x * c_[p])
            bw = 1.0 if i == bb_i else (bench_gk_weight if pos[p] == "GKP" else bench_weight)
            pts.append(bw * x * (s_[p] - l_[p]))
        obj.append(w * (pulp.lpSum(pts) - hit_cost * hits[i]))
    prob += pulp.lpSum(obj) + ft_value * ftv[T]

    prob.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit, gapRel=0.002))
    status = pulp.LpStatus[prob.status]
    if status not in ("Optimal",) and pulp.value(prob.objective) is None:
        return {"status": status, "plan": []}

    v = lambda x: round(pulp.value(x) or 0)
    plan = []
    for i, g in enumerate(gws):
        if i == fh_i:
            s_, l_, c_ = ({p: fsq[p] for p in P}, {p: fln[p] for p in P}, {p: fcp[p] for p in P})
        else:
            s_, l_, c_ = ({p: sq[p][i] for p in P}, {p: ln[p][i] for p in P}, {p: cp[p][i] for p in P})
        sq_ids = [p for p in P if v(s_[p])]
        ln_ids = [p for p in sq_ids if v(l_[p])]
        cap = next(p for p in ln_ids if v(c_[p]))
        rest = sorted([p for p in ln_ids if p != cap], key=lambda p: -X.at[p, g])
        vice = rest[0] if rest else None
        bench = [p for p in sq_ids if p not in ln_ids]
        bench = sorted(bench, key=lambda p: (pos[p] != "GKP", -X.at[p, g]))
        cap_mult = 3 if i == tc_i else 2
        exp_pts = sum(X.at[p, g] for p in ln_ids) + (cap_mult - 1) * X.at[cap, g]
        if i == bb_i:
            exp_pts += sum(X.at[p, g] for p in bench)
        chip = {wc_i: "Wildcard", fh_i: "Free Hit", bb_i: "Bench Boost", tc_i: "Triple Captain"}.get(i)
        if scratch and i == 0:
            chip = "New squad"
        plan.append({
            "gw": g,
            "chip": chip,
            "in": [p for p in P if v(tin[p][i])],
            "out": [p for p in P if v(tout[p][i])],
            "ft": v(ftv[i]),
            "hits": v(hits[i]),
            "itb": round(pulp.value(itb[i]) or 0, 1),
            "lineup": ln_ids, "captain": cap, "vice": vice, "bench": bench,
            "xpts": round(exp_pts - hit_cost * v(hits[i]), 2),
        })
    return {"status": status, "plan": plan, "objective": pulp.value(prob.objective),
            "n_candidates": len(P)}
