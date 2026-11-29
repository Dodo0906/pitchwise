"""Your planned team: transfers, captaincy and line-ups you set by hand on the pitch, gameweek by gameweek.

Saved in the overrides under "draft" = {"for": team id, "base": first gameweek, "gws": {gw: {...}}} where each
gameweek can hold "tr" (list of [out, in]), "cap", "vice" and "xi" (11 player ids picked by hand).
A draft made before a deadline is dropped automatically once that deadline has passed.
"""
from __future__ import annotations

import pandas as pd

from .optimizer import LINEUP_MAX, LINEUP_MIN, best_xi


def valid_xi(xi, squad, pos) -> bool:
    if len(xi) != 11 or len(set(xi)) != 11 or any(p not in squad for p in xi):
        return False
    cnt = pd.Series([pos[p] for p in xi]).value_counts().to_dict()
    return all(LINEUP_MIN[k] <= cnt.get(k, 0) <= LINEUP_MAX[k] for k in LINEUP_MIN)


def gw_data(draft: dict, team_id, base_gw) -> dict:
    """The per-gameweek part of the draft, or {} if it belongs to another team or an earlier deadline."""
    if not draft or draft.get("for") != team_id or draft.get("base") != base_gw:
        return {}
    return draft.get("gws", {})


def states(base_squad, bank, ft, sell, price, pos, team, xp: pd.DataFrame, gws, G: dict, max_ft: int = 5):
    """Squad, bank, free transfers, hits, line-up and captain for every gameweek of the plan."""
    sq = list(base_squad)
    sell = dict(sell)
    out = {}
    for g in gws:
        d = G.get(str(g), {})
        tr = []
        for o, i in d.get("tr", []):
            if o in sq and i not in sq and pos[o] == pos[i]:
                bank += sell.get(o, price[o]) - price[i]
                sq[sq.index(o)] = i
                sell[i] = price[i]
                tr.append([o, i])
        n = len(tr)
        hits = max(0, n - ft)
        xg = xp[g]
        xi_m = d.get("xi")
        if xi_m and valid_xi(xi_m, sq, pos):
            xi = list(xi_m)
            bench = sorted([p for p in sq if p not in xi], key=lambda p: (pos[p] != "GKP", -xg.get(p, 0)))
        else:
            xi, bench = best_xi(sq, xg, pos)
        ranked = sorted(xi, key=lambda p: -xg.get(p, 0))
        cap = d.get("cap") if d.get("cap") in xi else ranked[0]
        vice = d.get("vice") if d.get("vice") in xi and d.get("vice") != cap else next(p for p in ranked if p != cap)
        xpts = sum(xg.get(p, 0) for p in xi) + xg.get(cap, 0) - 4 * hits
        clubs = pd.Series([team[p] for p in sq]).value_counts().to_dict()
        out[g] = {"squad": list(sq), "bank": round(bank, 1), "ft": ft, "n": n, "hits": hits, "tr": tr,
                  "xi": xi, "bench": bench, "cap": cap, "vice": vice, "xpts": xpts, "clubs": clubs,
                  "sell": dict(sell), "manual_xi": bool(xi_m and valid_xi(xi_m, sq, pos))}
        ft = min(max_ft, max(0, ft - n) + 1)
    return out


def apply(o: dict, ev: dict, team_id, base_gw, gws, st_all: dict, pos, price, team) -> str | None:
    """Apply one editor event to the overrides dict `o`. Returns an error message, or None."""
    d = o.setdefault("draft", {})
    if d.get("for") != team_id or d.get("base") != base_gw:
        d.clear()
        d.update({"for": team_id, "base": base_gw, "gws": {}})
    d.setdefault("gws", {})  # saving drops empty dicts, so an emptied draft comes back without "gws"
    t, g = ev.get("t"), int(ev.get("gw", base_gw))
    G = d["gws"].setdefault(str(g), {})
    s = st_all[g]
    pid = ev.get("pid")

    if t in ("cap", "vice"):
        if pid not in s["xi"]:
            return "Only a player in your starting XI can be captain or vice."
        G[t] = pid
        other = "vice" if t == "cap" else "cap"
        if G.get(other) == pid:
            G.pop(other, None)
    elif t in ("lock", "ban"):
        sol = o.setdefault("solver", {})
        lists = {k: sol.setdefault(f"{k}_gw", {}).setdefault(str(g), []) for k in ("lock", "ban")}
        if pid in lists[t]:
            lists[t].remove(pid)
        else:
            lists[t].append(pid)
            other = "ban" if t == "lock" else "lock"
            if pid in lists[other]:
                lists[other].remove(pid)
    elif t == "transfer":
        o_, i_ = ev["out"], ev["in"]
        if o_ not in s["squad"] or i_ in s["squad"]:
            return "That transfer doesn't fit the squad any more."
        if pos[o_] != pos[i_]:
            return "Transfers have to be like for like (same position)."
        clubs = dict(s["clubs"])
        clubs[team[o_]] -= 1
        if clubs.get(team[i_], 0) >= 3:
            return "You'd have more than 3 players from one club."
        # Budget: everything already planned this week plus this one.
        if s["bank"] + s["sell"].get(o_, price[o_]) - price[i_] < -0.05:
            short = price[i_] - s["bank"] - s["sell"].get(o_, price[o_])
            return f"Not enough money: £{short:.1f}m short."
        G.setdefault("tr", []).append([o_, i_])
        _replace_later(d["gws"], g, o_, i_)
    elif t == "undo":
        tr = G.get("tr", [])
        hit = [x for x in tr if x[1] == pid]
        if not hit:
            return None
        o_, i_ = hit[0]
        tr.remove(hit[0])
        _replace_later(d["gws"], g, i_, o_)
    elif t == "swap":
        a, b = ev.get("a"), ev.get("b")
        xi, sq = list(s["xi"]), s["squad"]
        if a not in sq or b not in sq or a == b:
            return None
        if (a in xi) == (b in xi):
            return "Drag a starter onto a bench player (or the other way round) to substitute."
        if (pos[a] == "GKP") != (pos[b] == "GKP"):
            return "Goalkeepers can only swap with goalkeepers."
        new = [b if p == a else a if p == b else p for p in xi]
        if not valid_xi(new, sq, pos):
            return "That would break the formation (at least 3 DEF, 2 MID and 1 FWD)."
        G["xi"] = new
        for k in ("cap", "vice"):
            if G.get(k) not in new:
                G.pop(k, None)
    elif t == "reset_gw":
        d["gws"].pop(str(g), None)
    elif t == "reset_all":
        d["gws"] = {}
    _prune(d["gws"])
    return None


def _replace_later(gws_d: dict, g: int, old, new):
    """After a transfer (or its undo) keep later weeks' picks pointing at the right player."""
    for k, v in gws_d.items():
        if int(k) < g:
            continue
        if "xi" in v:
            v["xi"] = [new if p == old else p for p in v["xi"]]
        for c in ("cap", "vice"):
            if v.get(c) == old:
                v[c] = new
        if int(k) > g:
            v["tr"] = [[o, i] for o, i in v.get("tr", []) if o != old] if old != new else v.get("tr", [])


def _prune(gws_d: dict):
    for k in [k for k, v in gws_d.items() if not any(v.get(x) for x in ("tr", "cap", "vice", "xi"))]:
        gws_d.pop(k)
