"""Pitchwise: an odds-driven FPL projection, transfer and rival planner. Made by Doruk Çelik.

Run with:  streamlit run app.py
"""
import copy
import html
import json
import math
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from pathlib import Path

# After an update the server runs the new app.py but can keep the old fpl modules in memory (Streamlit Cloud does).
# When their files have changed, forget them, so the imports below load the new ones. The lock keeps visitors who
# arrive at the same moment from importing halfway through that.
with sys.__dict__.setdefault("_pitchwise_lock", threading.Lock()):
    _code = tuple(sorted((p.name, p.stat().st_mtime_ns)
                         for p in (Path(__file__).resolve().parent / "fpl").glob("*.py")))
    _was = getattr(sys, "_pitchwise_code", None)
    if _was != _code:
        _old = [m for m in sys.modules if m == "fpl" or m.startswith("fpl.")]
        for _m in _old:
            sys.modules.pop(_m, None)
        if _old or _was:  # Streamlit sometimes unloads the modules itself first, so _old alone isn't enough
            st.cache_data.clear()  # results worked out by the old code
        sys._pitchwise_code = _code
    from fpl import data, draft, icons, live, model, odds, optimizer, pitch, report, rivals, share, sim, store, ui
    from fpl.model import num

LOGO = Path(__file__).resolve().parent / "assets" / "logo.svg"
if not LOGO.exists():
    LOGO.parent.mkdir(parents=True, exist_ok=True)
    LOGO.write_text(icons.logo_svg("#7FF0C4", "#0B2A1F", 64), encoding="utf-8")
st.set_page_config(page_title="Pitchwise · FPL planner", page_icon=str(LOGO), layout="wide")
THEME = getattr(getattr(st.context, "theme", None), "type", None) or "dark"
PAL = ui.palette(THEME)
st.markdown(ui.css(PAL), unsafe_allow_html=True)
ss = st.session_state
ss.setdefault("token", 0)
ss.setdefault("ver", 0)

# Website mode: settings come from the host's secrets (PITCHWISE_WEB, ODDS_API_KEY, ADMIN_PASSWORD).
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float, bool)) and _k not in os.environ:
            os.environ[_k] = str(_v)
except Exception:  # noqa: BLE001 - no secrets file when running locally
    pass
WEB = store.is_web()
_COMP = Path(__file__).resolve().parent / "fpl" / "components"
PITCH_EDITOR = components.declare_component("pitch_editor", path=str(_COMP / "pitch_editor"))
BROWSER_STORE = components.declare_component("browser_store", path=str(_COMP / "browser_store"))
LS_KEY = "pitchwise-edits-v1"
if WEB and not ss.get("_ov_ready"):
    _v = ss.get("pw_load")
    if isinstance(_v, dict) and _v.get("loaded"):
        try:
            ss["_ov"] = json.loads(_v["data"]) if _v.get("data") else {}
        except (TypeError, ValueError):
            ss["_ov"] = {}
        ss["_ov_ready"] = True
    else:  # first run in this browser tab: read the visitor's saved edits, then continue
        st.html('<div class="fp-hint">Loading your saved settings…</div>')
        BROWSER_STORE(lskey=LS_KEY, read=True, save=None, key="pw_load", default=None)
        st.stop()

MODEL_KEYS = ("player", "player_odds", "fixture", "team")
NUM = st.column_config.NumberColumn
_light = THEME == "light"
PARTS = [("pts_app", "Appearance", PAL["mute"]), ("pts_goals", "Goals", PAL["acc"]),
         ("pts_assists", "Assists", "#138C84" if _light else "#4FC3B5"), ("pts_cs", "Clean sheet", PAL["info"]),
         ("pts_bonus", "Bonus", PAL["warn"]), ("pts_dc", "Def. contribution", PAL["violet"]),
         ("pts_saves", "Saves", "#2A8FB8" if _light else "#6FD3F0"), ("pts_conceded", "Conceded", PAL["neg"]),
         ("pts_cards", "Cards", "#C56A1E" if _light else "#FFA36B")]


# --------------------------------------------------------------------------- data + caching
@st.cache_data(ttl=1800, show_spinner="Loading FPL data…")
def load(token):
    core = data.load_core()
    hist, matches = data.load_history(core)
    core["stamp"] = time.time()  # results computed from this data are cached under this stamp
    return core, hist, matches


@st.cache_resource(ttl=1500, show_spinner=False)
def warm_up():
    """Download the FPL data in the background while a first-time visitor types their team ID."""
    def go():
        try:
            data.load_history(data.load_core())
        except Exception as e:  # noqa: BLE001
            print("warm-up:", e, flush=True)
    threading.Thread(target=go, daemon=True).start()
    return True


@st.cache_data(ttl=300, show_spinner="Loading your team…")
def load_team(team_id, token):
    core, _, _ = load(token)
    return data.load_entry(team_id, core)


@st.cache_data(max_entries=32, show_spinner=False)
def run_model(ov_json, s_json, token, stamp=None):
    """stamp: the data's load time, so projections are redone when the FPL data is refreshed."""
    core, hist, matches = load(token)
    return model.run(core, hist, matches, json.loads(ov_json), json.loads(s_json))


def model_ov(o):
    """Model inputs as JSON: your edits, with fetched bookmaker odds filling the gaps (your entries win)."""
    d = {k: copy.deepcopy(o.get(k, {})) for k in MODEL_KEYS}
    if FEED and o.get("odds", {}).get("use", True):
        odds.merge_into(d, FEED)
    return json.dumps(d, sort_keys=True)


def edit_ov(fn):
    """Apply a change to the saved edits. Widget callbacks use this; they run before the page redraws."""
    o = store.load()
    fn(o)
    store.save(store.prune(o))


def save_and_rerun(o):
    store.save(store.prune(o))
    ss.ver += 1
    st.rerun()


def visitor_tz():
    """The visitor's browser time zone, so times read right on the shared site too (server runs on UTC)."""
    name = getattr(st.context, "timezone", None)
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - unknown name or no tz database
            pass
    off = getattr(st.context, "timezone_offset", None)
    if off is not None:
        return timezone(-timedelta(minutes=int(off)))
    return None


VTZ = visitor_tz()


def local_time(iso):
    """FPL's UTC timestamp -> the visitor's local time."""
    dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    return dt.astimezone(VTZ) if VTZ else dt.astimezone()


def heat(v, lo, hi):
    if v is None or pd.isna(v) or hi <= lo:
        return ""
    a = float(np.clip((v - lo) / (hi - lo), 0, 1))
    return f"background-color: rgba({PAL['acc_rgb']},{0.04 + (0.42 if THEME == 'light' else 0.5) * a:.2f})"


ov = store.load()
# A team ID in the link (?team=123) wins, so friends can bookmark or share their own view.
_qt = st.query_params.get("team")
if _qt and _qt.isdigit() and int(_qt) != ov["solver"].get("team_id"):
    edit_ov(lambda o: o["solver"].__setitem__("team_id", int(_qt)))
    ov = store.load()

# --------------------------------------------------------------------------- welcome (first visit, no team yet)
# Shown straight away, without waiting for the FPL data: that downloads in the background meanwhile.
ID_HELP = ("On the FPL site open the Points page: your ID is the number in the address, "
           "fantasy.premierleague.com/entry/1234567/event/…")


def set_team(v):
    v = (v or "").strip()
    if v and not v.isdigit():
        return False
    edit_ov(lambda o: o["solver"].__setitem__("team_id", int(v) if v else None))
    if v:
        st.query_params["team"] = v
    elif "team" in st.query_params:
        del st.query_params["team"]
    return True


# --------------------------------------------------------------------------- shared plans (?plan=… links)
def fixture_label(core_, team, gw):
    ts = core_["teams"].set_index("id")["short"]
    fx_ = core_["fixtures"]
    f = fx_[(fx_["event"] == gw) & ((fx_["team_h"] == team) | (fx_["team_a"] == team))].sort_values("kickoff_time")
    return ", ".join(f"{ts[r.team_a]} (H)" if r.team_h == team else f"{ts[r.team_h]} (a)" for r in f.itertuples())


def share_info(core_, pids, gw):
    """What the share picture needs to know about each player."""
    P_ = core_["players"].set_index("id")
    return {int(p): {"name": P_.at[p, "name"], "team": P_.at[p, "team_short"], "team_id": int(P_.at[p, "team"]),
                     "pos": P_.at[p, "pos"], "opp": fixture_label(core_, P_.at[p, "team"], gw)}
            for p in set(pids) if p in P_.index}


def share_window(svg, gw, query="", text=""):
    components.html(share.widget_html(svg, query, f"pitchwise-gw{gw}.png", text, PAL, can_send=bool(query)),
                    height=640 if query else 570)


@st.dialog("Share your plan", width="medium")
def share_dialog(plan, info):
    st.caption("Send the picture, or a link that opens this plan on Pitchwise.")
    share_window(share.card_svg(plan, info), plan["g"], "plan=" + share.encode(plan),
                 f"My GW{plan['g']} plan on Pitchwise:")


def cb_close_shared():
    ss["shared_seen"] = st.query_params.get("plan")
    if "plan" in st.query_params:
        del st.query_params["plan"]


def show_shared(core_):
    """A friend opened a plan link: show that plan in a window (their own saved team is left alone)."""
    q = st.query_params.get("plan")
    if not q or ss.get("shared_seen") == q:
        return
    plan = share.decode(q, set(int(p) for p in core_["players"]["id"]))
    if not plan:
        ss["shared_seen"] = q
        st.toast("That plan link is broken or incomplete.")
        return
    pids = plan["xi"] + plan["b"] + [p for t in plan["tr"] for p in t[1:]]
    svg = share.card_svg(plan, share_info(core_, pids, plan["g"]))

    @st.dialog("A plan shared with you", width="medium", on_dismiss=cb_close_shared)
    def shared_view():
        st.caption("Made on Pitchwise. The expected points are the ones the sender saw when they shared it.")
        share_window(svg, plan["g"])

    shared_view()


if not ov["solver"].get("team_id") and not ss.get("explore"):
    warm_up()
    if st.query_params.get("plan"):
        try:
            show_shared(load(ss.token)[0])
        except Exception as e:  # noqa: BLE001
            print("shared plan:", e, flush=True)
    _, mid, _ = st.columns([1, 1.5, 1])
    with mid:
        st.html(ui.welcome())
        with st.form("welcome_form", border=False):
            v = st.text_input("Your FPL team ID", placeholder="Your FPL team ID, e.g. 1234567",
                              label_visibility="collapsed")
            go = st.form_submit_button("Open my team", type="primary", use_container_width=True, key="btn_welcome")
        if go:
            if v.strip() and set_team(v):
                st.rerun()
            st.error("A team ID is a number, e.g. 1234567.")
        st.html(f'<div class="fp-hint" style="text-align:center">{html.escape(ID_HELP)}</div>')
        c = st.columns([1, 1, 1])
        if c[1].button("Explore without a team", type="tertiary", use_container_width=True, key="btn_explore"):
            ss["explore"] = True
            st.rerun()
    st.html(ui.footer())
    st.stop()

try:
    core, hist, matches = load(ss.token)
except Exception as e:  # noqa: BLE001
    st.error(f"Couldn't reach the FPL API and there is no cached copy yet.\n\n{e}")
    st.stop()
STAMP = core.get("stamp")
show_shared(core)

if WEB:
    _r = odds.auto_refresh(core)  # shared match odds, at most twice a day with the owner's key
    if _r and _r != "ok":
        print("odds auto-refresh:", _r, flush=True)
FEED = (ss.get("_feed_own") or odds.load_feed()) if WEB else odds.load_feed()
USE_FEED = bool(FEED) and ov["odds"].get("use", True)
FEED_FX = FEED.get("fixtures", {}) if USE_FEED else {}
FEED_PO = FEED.get("player_odds", {}) if USE_FEED else {}
S = {**model.DEFAULT_SETTINGS, **ov["settings"]}
P = core["players"].set_index("id")
TS = core["teams"].set_index("id")["short"]
TNAME = core["teams"].set_index("id")["name"]


LABELS = (P["name"] + " · " + P["team_short"] + " " + P["pos"] + " £" + P["price"].map("{:.1f}".format)).to_dict()


def label(pid):
    return LABELS.get(pid, str(pid))  # built once per run: dropdowns list ~700 players


def rerun_fragment():
    """Rerun only the current section when possible (much faster than the whole page)."""
    try:
        st.rerun(scope="fragment")
    except st.errors.StreamlitAPIException:
        st.rerun()


# --------------------------------------------------------------------------- top bar (header is drawn above it later)
tid = ov["solver"].get("team_id")
if tid and st.query_params.get("team") != str(tid):
    st.query_params["team"] = str(tid)
HEADER = st.container()
bar = st.columns([1.5, 1.7, 1, 1.1, 1.9], vertical_alignment="center", gap="small")
with bar[0].popover(f"Team {tid}" if tid else "Add your team", use_container_width=True, key="pop_team"):
    with st.form("team_form", border=False):
        v = st.text_input("Your FPL team ID", value=str(tid or ""), placeholder="e.g. 1234567", help=ID_HELP)
        if st.form_submit_button("Open team", type="primary", use_container_width=True, key="btn_teamgo"):
            if set_team(v):
                ss.pop("explore", None) if not v.strip() else None
                st.rerun()
            st.error("A team ID is a number, e.g. 1234567.")
horizon = bar[1].slider("Plan ahead", 1, 8, int(S["horizon"]), format="%d GWs", label_visibility="collapsed",
                        help="How many gameweeks to plan ahead")
if bar[3].button("Refresh", use_container_width=True, key="btn_refresh",
                 help="Reload your squad from FPL. Player data refreshes on its own every 30 minutes." if WEB
                 else "Reload everything from FPL"):
    if WEB:  # on the shared site only your own team is reloaded; FPL data refreshes on its own
        load_team.clear()
    else:
        data.clear_cache()
        st.cache_data.clear()
        ss.token += 1
    st.rerun()
with bar[4]:
    components.html(ui.theme_switch(PAL), height=44)
with bar[2].popover("Model", use_container_width=True, key="pop_model"):
    st.html(ui.section("sliders", "Model settings"))
    new = {"horizon": horizon}
    new["goal_odds_weight"] = st.slider(
        "Trust in scorer odds", 0.0, 1.0, float(S["goal_odds_weight"]), 0.05,
        help="1 = use bookmaker anytime-scorer odds fully for the gameweek you entered them. 0 = ignore them.")
    new["assist_odds_weight"] = st.slider(
        "Trust in assist odds", 0.0, 1.0, float(S["assist_odds_weight"]), 0.05,
        help="Assist markets are thinner, so by default they're blended 60/40 with the player's xA.")
    new["carry_forward"] = st.slider(
        "Carry odds into later weeks", 0.0, 1.0, float(S["carry_forward"]), 0.05,
        help="How much an odds-implied scoring rate also counts for gameweeks without odds.")
    new["rating_xg_share"] = st.slider(
        "Team strength: xG ↔ real goals", 0.0, 1.0, float(S["rating_xg_share"]), 0.05,
        help="Share of xG in the team ratings (the rest is actual goals). 1 = xG only.")
    new["rating_half_life"] = st.slider(
        "Form memory (gameweeks)", 4.0, 38.0, float(S["rating_half_life"]), 1.0,
        help="How quickly older matches fade out of the team ratings. Lower = recent form matters more.")
    if st.toggle("Advanced settings", key="adv"):
        new["normalize_scorers"] = st.checkbox(
            "Scale scorer odds to the team's goal line", bool(S["normalize_scorers"]),
            help="When the opponent's clean-sheet odds are entered, scorer odds are scaled to match the team's "
                 "expected goals. This removes the bookmaker margin.")
        new["scorer_margin"] = st.slider("Scorer odds margin", 1.0, 1.6, float(S["scorer_margin"]), 0.01)
        new["assist_margin"] = st.slider("Assist odds margin", 1.0, 1.6, float(S["assist_margin"]), 0.01)
        new["cs_margin"] = st.slider("Clean-sheet margin (only 'Yes' entered)", 1.0, 1.2, float(S["cs_margin"]), 0.01)
        new["assist_uplift"] = st.slider("FPL assist uplift vs bookmakers", 1.0, 1.5, float(S["assist_uplift"]), 0.01)
        new["rating_odds_weight"] = st.slider("One fixture's odds count as N matches", 0.0, 10.0,
                                              float(S["rating_odds_weight"]), 0.5)
        new["minutes_half_life"] = st.slider("Minutes memory (gameweeks)", 1.0, 12.0, float(S["minutes_half_life"]), 0.5)
        new["team_split"] = st.checkbox(
            "Split each team's expected goals among its players", bool(S["team_split"]),
            help="Top-down: the team's goals in a match are shared by xG rate x minutes, so team and player numbers "
                 "always add up. Off = each player's rate times a fixture factor (older method).")
        new["rate_prior_minutes"] = st.slider("xG/xA shrink toward position average (minutes)", 0, 1200,
                                              int(S["rate_prior_minutes"]), 30,
                                              help="Higher = trust a player's own numbers less until he has played more.")
        new["past_season_minutes"] = st.slider("Past seasons count as up to N minutes", 0, 3000,
                                               int(S["past_season_minutes"]), 150,
                                               help="A player's xG/xA from the last two seasons is added to this "
                                                    "season's, worth at most this many minutes. 0 = this season only.")
        c1, c2 = st.columns(2)
        new["dc_threshold_def"] = c1.number_input("DC threshold DEF", 1, 30, int(S["dc_threshold_def"]))
        new["dc_threshold_other"] = c2.number_input("DC threshold MID/FWD", 1, 30, int(S["dc_threshold_other"]))
    if st.button("Reset model settings", use_container_width=True, key="btn_reset_model"):
        edit_ov(lambda o: o.__setitem__("settings", {}))
        st.rerun()
changed = {k: v for k, v in new.items() if S.get(k) != v}
if changed:
    edit_ov(lambda o: o["settings"].update(changed))
    S.update(changed)

# --------------------------------------------------------------------------- model
S_JSON = json.dumps(S, sort_keys=True)
R = run_model(model_ov(ov), S_JSON, ss.token, STAMP)
gws, slots, xp, D, fx = R["gws"], R["slots"], R["xp"], R["defaults"], R["fixtures"]
if not gws or slots.empty:
    st.warning("No upcoming fixtures found.")
    st.stop()

opp_lbl = {}
for f in fx.sort_values("kickoff").itertuples():
    opp_lbl.setdefault((f.home, f.gw), []).append(f"{TS[f.away]} (H)")
    opp_lbl.setdefault((f.away, f.gw), []).append(f"{TS[f.home]} (a)")


def opp(team, gw):
    return ", ".join(opp_lbl.get((team, gw), [])) or "—"


edited_ids = {int(k) for k in ov["player"]} | {int(p) for g in ov["player_odds"].values() for p in g}

entry, entry_err = None, None
if tid:
    try:
        entry = load_team(tid, ss.token)
    except Exception as e:  # noqa: BLE001
        entry_err = str(e)
fpl_ids = [x["pid"] for x in entry["squad"]] if entry else []
# A squad edited in Solver holds transfers FPL doesn't show yet, so it only counts until that deadline:
# after it FPL's own picks are right again, and an old edit must not hide them.
SQ_KEYS = ("squad", "squad_for", "squad_gw")
_sv = ov["solver"]
_saved_sq = _sv.get("squad") if _sv.get("squad_for") == tid and _sv.get("squad_gw") == core["next_gw"] else None
my_squad = [p for p in (_saved_sq or fpl_ids) if p in P.index]

# Your planned team (transfers, captaincy and substitutions made on the pitch), week by week.
def compute_dstate(o):
    """Recomputed from the saved edits each time, so the pitch can rerun on its own (it's cheap)."""
    if not (entry and len(my_squad) == 15):
        return None
    sell = {x["pid"]: x["sell_price"] for x in entry["squad"]}
    sell |= {int(k): float(v) for k, v in o["solver"].get("sell", {}).items()}
    return draft.states(my_squad, float(entry["bank"]), int(entry["ft"]), sell, P["price"], P["pos"], P["team"],
                        xp, gws, draft.gw_data(o.get("draft"), tid, gws[0]),
                        1 + core["rules"].get("max_extra_free_transfers", 4))


DSTATE = compute_dstate(ov)

# --------------------------------------------------------------------------- header
stats = []
ev = core["events"].set_index("id")
if core["next_gw"] in ev.index:
    dl = local_time(ev.at[core["next_gw"], "deadline_time"])
    left = dl - datetime.now(dl.tzinfo)
    secs = max(0, int(left.total_seconds()))
    stats.append((f"GW{core['next_gw']} deadline", dl.strftime("%a %d %b %H:%M"), False))
    stats.append(("Time left", f"{secs // 86400}d {secs % 86400 // 3600}h" if secs >= 86400
                  else f"{secs // 3600}h {secs % 3600 // 60}m", False))
if entry:
    stats.append(("Bank", f"£{entry['bank']:.1f}m", False))
    stats.append(("Free transfers", str(entry["ft"]), False))
    stats.append(("Squad value", f"£{P.loc[my_squad, 'price'].sum():.1f}m", False))
if len(my_squad) == 15:  # your current team (the pitch shows your plan's own number)
    _xi, _ = optimizer.best_xi(my_squad, xp[gws[0]], P["pos"])
    stats.append((f"GW{gws[0]} xPts", f"{xp.loc[_xi, gws[0]].sum() + xp.loc[_xi, gws[0]].max():.1f}", True))
sub = (f"FPL planner · {entry['team_name']}" if entry else
       "FPL planner · " + ("couldn't load your team" if entry_err else "exploring: add your team with Team below"))
with HEADER:
    st.html(ui.header(sub, stats))

# Switching tabs reruns the page, so a tab always shows what you just did on the pitch (which on its own only
# reruns the Lineup tab, to stay fast). Leagues is only built while it's open.
t_lineup, t_proj, t_fix, t_players, t_teams, t_solve, t_leagues, t_help = st.tabs(
    ["Lineup", "Projections", "Fixtures", "Players", "Teams", "Solver", "Leagues", "Help"], key="main_tabs",
    on_change="rerun")


def fixture_goodness(d):
    """0 (hard) .. 1 (easy) for colouring a player's fixtures."""
    defend = d["pos"].isin(["GKP", "DEF"]) if "pos" in d else False
    cs = (d["cs_prob"] * 100 - 10) / 40
    att = (d["lam_for"] - 0.8) / 1.6
    return np.where(defend, cs, att)


def player_card_html(pid, uid):
    r = P.loc[pid]
    d = slots[slots.pid == pid].sort_values(["gw", "match_no"]).assign(pos=r.pos)
    good = fixture_goodness(d)
    fxs = [(f"GW{g} {TS[o]}{'' if h else ' (a)'}", float(x)) for g, o, h, x in zip(d.gw, d.opp, d.is_home, good)]
    return ui.player_card(uid, r["name"], r.full_name, r.team_short, int(r.team), r.pos, float(r.price),
                          float(r.selected), r.news if r.status != "a" else "", fxs)


# --------------------------------------------------------------------------- projections
with t_proj:
    c = st.columns([2, 3, 2, 2, 2])
    pos_f = c[0].multiselect("Position", model.POS_LIST, key="pf")
    team_f = c[1].multiselect("Team", sorted(TS.values), key="tf")
    maxp = c[2].slider("Max price", 3.5, 16.0, 16.0, 0.1, key="mp", format="£%.1f")
    metric = c[3].selectbox("Show", ["xPts", "xMins", "xG", "xA", "Bonus", "CS %"], key="metric")
    q = c[4].text_input("Search", key="q", placeholder="Player name")
    col = {"xPts": "xpts", "xMins": "xmins", "xG": "xg", "xA": "xa", "Bonus": "pts_bonus", "CS %": "cs_prob"}[metric]
    piv = (slots.pivot_table(index="pid", columns="gw", values=col, aggfunc="mean" if col == "cs_prob" else "sum")
           .reindex(index=P.index, columns=gws))
    if col == "cs_prob":
        piv = piv * 100
    tbl = pd.DataFrame({
        "Player": P["name"] + np.where(P.index.isin(edited_ids), " *", ""),
        "Team": P.team_short, "Pos": P.pos, "Price": P.price, "Own %": P.selected,
        "News": np.where(P.status != "a", P.news, ""),
    })
    gw_cols = [f"GW{g}" for g in gws]
    for g in gws:
        tbl[f"GW{g}"] = piv[g]
    tbl["Total"] = piv.mean(axis=1) if col == "cs_prob" else piv.sum(axis=1)
    m = tbl["Price"] <= maxp
    if pos_f:
        m &= tbl["Pos"].isin(pos_f)
    if team_f:
        m &= tbl["Team"].isin(team_f)
    if q:
        m &= P["name"].str.contains(q, case=False) | P["full_name"].str.contains(q, case=False)
    tbl = tbl[m].sort_values("Total", ascending=False).head(400)
    vals = tbl[gw_cols].to_numpy(dtype=float).ravel()
    vals = vals[np.isfinite(vals)]
    lo, hi = (np.percentile(vals, [35, 98]) if len(vals) else (0, 1))
    tlo, thi = (np.percentile(tbl["Total"].dropna(), [35, 98]) if tbl["Total"].notna().any() else (0, 1))
    fmt = "{:.0f}" if col in ("xmins", "cs_prob") else "{:.2f}"
    sty = (tbl.style.map(lambda v: heat(v, lo, hi), subset=gw_cols)
           .map(lambda v: heat(v, tlo, thi), subset=["Total"])
           .format({**{c_: fmt for c_ in gw_cols}, "Total": "{:.0f}" if col in ("xmins", "cs_prob") else "{:.1f}",
                    "Price": "£{:.1f}", "Own %": "{:.1f}"}, na_rep="–"))
    st.dataframe(sty, hide_index=True, use_container_width=True, height=470,
                 column_config={"News": st.column_config.TextColumn(width="small")})
    st.caption("Names marked with * have odds or edits you entered. Double gameweeks are summed. "
               "Stronger colour = better relative to the players shown.")

    st.html(ui.heading("search", "Player breakdown"))
    pick = st.selectbox("Player", tbl.index, format_func=label, key="bd", label_visibility="collapsed")
    if pick is not None:
        d = slots[slots.pid == pick].sort_values(["gw", "match_no"])
        a, b = st.columns([1, 1.7], gap="large")
        with a:
            st.html(player_card_html(pick, f"bd{pick}"))
            m1, m2 = st.columns(2)
            m1.metric(f"xPts, {len(gws)} GWs", f"{xp.loc[pick].sum():.1f}")
            m2.metric("Avg xMins", f"{d.groupby('gw').xmins.sum().mean():.0f}")
        with b:
            comp = d.groupby("gw")[[p[0] for p in PARTS]].sum()
            comp.columns = [p[1] for p in PARTS]
            long = comp.reset_index().melt("gw", var_name="Part", value_name="Pts")
            long["GW"] = "GW" + long["gw"].astype(str)
            chart = alt.Chart(long).mark_bar().encode(
                x=alt.X("GW:N", sort=[f"GW{g}" for g in gws], title=None),
                y=alt.Y("sum(Pts):Q", title="Expected points"),
                color=alt.Color("Part:N", scale=alt.Scale(domain=[p[1] for p in PARTS], range=[p[2] for p in PARTS]),
                                legend=alt.Legend(orient="bottom", title=None, columns=5)),
                tooltip=["GW", "Part", alt.Tooltip("Pts:Q", format=".2f")],
            ).properties(height=260)
            st.altair_chart(chart, use_container_width=True)
        with st.expander("Per-fixture numbers", key="exp_fixnums"):
            st.dataframe(pd.DataFrame({
                "GW": d.gw, "Opp": [f"{TS[o]} ({'H' if h else 'a'})" for o, h in zip(d.opp, d.is_home)],
                "xMins": d.xmins, "Start %": d.p_start * 100, "xG": d.xg, "xA": d.xa, "CS %": d.cs_prob * 100,
                **{p[1]: d[p[0]] for p in PARTS}, "xPts": d.xpts,
                "Odds used": (d.odds_g | d.odds_a).astype(bool),
            }), hide_index=True, use_container_width=True,
                column_config={k: NUM(format="%.0f") for k in ("xMins", "Start %", "CS %")}
                | {"Odds used": st.column_config.CheckboxColumn()}
                | {k: NUM(format="%.2f") for k in ["xG", "xA", "xPts"] + [p[1] for p in PARTS]})


# --------------------------------------------------------------------------- fixtures
def cb_cs(fid, side, key, base):
    v = ss[key]

    def f(o):
        fo = o["fixture"].setdefault(str(fid), {})
        if v is None or abs(v - base) < 0.3:
            fo.pop(f"{side}_cs", None)
        else:
            fo[f"{side}_cs"] = float(v)
    edit_ov(f)


def cb_fix_odds(fid, k):
    def f(o):
        fo = o["fixture"].setdefault(str(fid), {})
        for name in ("h_yes", "h_no", "a_yes", "a_no"):
            v = num(ss.get(k + name))
            if v is None:
                fo.pop(name, None)
            else:
                fo[name] = v
        fo.pop("h_cs", None)  # new odds replace any CS% typed earlier
        fo.pop("a_cs", None)
    edit_ov(f)
    ss.ver += 1


def cb_fix_reset(fids):
    edit_ov(lambda o: [o["fixture"].pop(str(x), None) for x in fids])
    ss.ver += 1


# --------------------------------------------------------------------------- auto odds (The Odds API)
def cb_odds_opt(name, key, empty=None):
    v = ss.get(key)
    edit_ov(lambda o: o["odds"].__setitem__(name, empty if v is None else v))


def cb_remove_key():
    odds.save_key("")
    ss["odds_msg"] = ("ok", "Key removed from this computer.")


def cb_clear_feed():
    odds.clear_feed()
    ss["odds_msg"] = ("ok", "Fetched odds cleared. Projections are back to your entries and the team ratings.")
    ss.ver += 1


def feed_text():
    """(state, text) for the status line: state is ok (fresh), old (over a day or switched off) or none."""
    if not FEED:
        return "none", "not fetched yet"
    age = odds.feed_age_hours(FEED) or 0
    age_s = ("just now" if age < 1 / 30 else f"{age * 60:.0f} min ago" if age < 1 else
             f"{age:.0f} h ago" if age < 48 else f"{age / 24:.0f} days ago")
    fids = set(fx.fid)
    n_fx = sum(1 for f in FEED.get("fixtures", {}) if int(f) in fids)
    n_pl = sum(len(v) for g, v in FEED.get("player_odds", {}).items() if int(g) in gws)
    parts = [f"fetched {age_s}", f"{n_fx} matches", f"{n_pl} players"]
    if FEED.get("quota", {}).get("remaining") is not None:
        parts.append(f"{FEED['quota']['remaining']} credits left")
    if not ov["odds"].get("use", True):
        parts.append("switched off")
    return ("ok" if age < 24 and ov["odds"].get("use", True) else "old"), " · ".join(parts)


def render_odds_feed():
    if WEB:
        render_odds_web()
        return
    oo = ov["odds"]
    has_key = bool(odds.load_key())
    msg = ss.pop("odds_msg", None)
    with st.container(border=True):
        if not has_key:
            st.html(ui.feed_status("none", "set up once, then fetch with one click"))
            st.markdown(
                "Pull **clean-sheet chances** (from match-result and over/under prices) and **anytime-scorer and assist "
                "odds** straight from bookmakers via [The Odds API](https://the-odds-api.com). Its free plan has "
                "500 credits a month, and one fetch uses about 4–24.\n\n"
                "1. Sign up for a free key on the-odds-api.com.\n"
                "2. Paste it here. It's saved only on this computer (`data/odds_api_key.txt`) and only sent to "
                "api.the-odds-api.com.")
            with st.form("odds_key_form", border=False):
                c = st.columns([3, 1], vertical_alignment="bottom")
                key_in = c[0].text_input("API key", type="password", placeholder="Paste your key")
                if c[1].form_submit_button("Save key", type="primary", use_container_width=True, key="btn_savekey"):
                    if key_in.strip():
                        odds.save_key(key_in)
                        ss["odds_msg"] = ("ok", "Key saved on this computer. Press Fetch odds to download prices.")
                        st.rerun()
                    msg = ("err", "Paste your key first.")
            if msg:
                (st.success if msg[0] == "ok" else st.error)(msg[1])
            return

        regions = [r for r in oo.get("regions", ["uk", "eu"]) if r in odds.REGIONS]
        pgws = int(oo.get("player_gws", 1) or 0)
        n_pm = int(fx[fx.gw.isin(gws[:pgws])].shape[0]) if pgws else 0
        cost = odds.estimate_cost(len(regions), n_pm)
        state, text = feed_text()
        st.html(ui.feed_status(state, text))
        c = st.columns([1.5, 1, 1, 1.6], vertical_alignment="center", gap="small")
        fetch = c[0].button("Fetch odds", type="primary", use_container_width=True, disabled=not regions, key="btn_fetch",
                            help=f"Uses about {cost} credits: match odds for every listed fixture, plus scorer and "
                                 "assist odds for the gameweeks picked in Setup. Credits are only charged when "
                                 "odds come back.")
        c[3].caption(f"~{cost} credits per fetch")
        with c[1].popover("Setup", use_container_width=True, key="pop_odds_setup"):
            k = f"oo_{ss.ver}_"
            st.pills("Match odds from", list(odds.REGIONS), selection_mode="multi", default=regions,
                     format_func=odds.REGIONS.get, key=k + "reg", on_change=cb_odds_opt, args=("regions", k + "reg", []),
                     help="Bookmaker regions for match-result and over/under prices. 2 credits per region. "
                          "UK + Europe includes sharp books such as Pinnacle and Betfair.")
            st.segmented_control("Scorer & assist odds", [0, 1, 2], default=pgws,
                                 format_func=lambda n: "Off" if n == 0 else f"Next {n} GW" + ("s" if n > 1 else ""),
                                 key=k + "pg", on_change=cb_odds_opt, args=("player_gws", k + "pg", 0),
                                 help="Player props come from US bookmakers only, about 2 credits per match. "
                                      "They're usually posted a few days before kick-off.")
            st.toggle("Use auto odds in projections", value=bool(oo.get("use", True)), key=k + "use",
                      on_change=cb_odds_opt, args=("use", k + "use", True),
                      help="Odds or CS% you type yourself always win over fetched odds.")
            b1, b2 = st.columns(2)
            b1.button("Clear odds", on_click=cb_clear_feed, disabled=not FEED, use_container_width=True,
                      help="Delete the fetched odds. Odds you typed yourself are kept.", key="btn_clear")
            b2.button("Remove key", on_click=cb_remove_key, disabled=odds.key_source() != "file",
                      use_container_width=True, key="btn_rmkey",
                      help="Set via the ODDS_API_KEY environment variable" if odds.key_source() == "env" else None)
        with c[2].popover("Details", use_container_width=True, disabled=not FEED, key="pop_odds_details"):
            odds_details_body()
        if fetch:
            run_fetch(odds.load_key(), tuple(regions), pgws, own=False)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])


def odds_details_body():
    rows, fids = [], set(fx.fid)
    for fid, f in sorted(FEED.get("fixtures", {}).items(), key=lambda kv: str(kv[1].get("commence"))):
        if int(fid) not in fids:
            continue
        x = f["x12"]
        rows.append({"GW": f["gw"], "Match": f"{TS[f['home']]} v {TS[f['away']]}", "Books": f["books"],
                     "Home %": 100 * x[0], "Draw %": 100 * x[1], "Away %": 100 * x[2],
                     "Over 2.5 %": 100 * f["overs"]["2.5"] if "2.5" in f["overs"] else None,
                     "xG home": f["lam_h"], "xG away": f["lam_a"],
                     "Home CS %": 100 / f["h_yes"], "Away CS %": 100 / f["a_yes"]})
    st.markdown("**Match odds** (margin removed, median across bookmakers)")
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                     column_config={c_: NUM(format="%.0f") for c_ in
                                    ("Home %", "Draw %", "Away %", "Over 2.5 %", "Home CS %", "Away CS %")}
                     | {c_: NUM(format="%.2f") for c_ in ("xG home", "xG away")})
    for n in FEED.get("notes", []):
        st.html(f'<div class="fp-hint">{ui.icon("info")} {html.escape(n)}</div>')
    um = FEED.get("unmatched", [])
    if um:
        st.markdown(f"**Not matched to FPL** ({len(um)}): usually players who aren't in the FPL game.")
        st.caption(", ".join(um[:80]) + (" …" if len(um) > 80 else ""))


def run_fetch(key, regions, pgws, own):
    """Fetch odds now. own=True keeps them for this visitor only (their key); otherwise they're the shared odds."""
    bar = st.progress(0.0, text="Fetching match odds…")

    def prog(i, n, lbl):
        bar.progress((i + 1) / (n + 1), text=f"Scorer & assist odds: {lbl} ({i + 1}/{n})")
    try:
        feed = odds.fetch(key, core, regions=tuple(regions), player_gws=pgws, progress=prog)
    except odds.OddsError as e:
        ss["odds_msg"] = ("err", str(e))
    else:
        if own:
            ss["_feed_own"] = feed
        else:
            odds.save_feed(feed)
        n_pl = sum(len(v) for v in feed["player_odds"].values())
        ss["odds_msg"] = ("ok", f"Fetched match odds for {len(feed['fixtures'])} fixtures"
                                + (f" and scorer/assist odds for {n_pl} players." if pgws else "."))
    ss.ver += 1
    st.rerun()


def cb_admin(k):
    pw = os.environ.get("ADMIN_PASSWORD", "")
    if pw and ss.get(k) == pw:
        ss["admin"] = True
        ss["odds_msg"] = ("ok", "Owner controls unlocked for this browser session.")
    else:
        ss["odds_msg"] = ("err", "Wrong password.")
    ss[k] = ""


def render_odds_web():
    """Website version: shared odds refreshed with the owner's key; friends can still use their own key."""
    oo = ov["odds"]
    msg = ss.pop("odds_msg", None)
    admin = bool(ss.get("admin"))
    own_key = (oo.get("own_key") or "").strip()
    with st.container(border=True):
        state, text = feed_text()
        src = "your own key" if ss.get("_feed_own") else "shared, refreshed twice a day"
        st.html(ui.feed_status(state, f"{text} · {src}" if FEED else "not available yet"))
        c = st.columns([1.2, 1, 1, 1.6], vertical_alignment="center", gap="small")
        with c[0].popover("Setup", use_container_width=True, key="pop_odds_setup"):
            k = f"oo_{ss.ver}_"
            st.toggle("Use auto odds in projections", value=bool(oo.get("use", True)), key=k + "use",
                      on_change=cb_odds_opt, args=("use", k + "use", True),
                      help="Odds or CS% you type yourself always win over fetched odds.")
            st.markdown("**Your own key** (optional): fetch fresh odds, including scorer and assist odds, with "
                        "your own free key from the-odds-api.com. It's kept only in your browser.")
            with st.form("own_key_form", border=False):
                ki = st.text_input("Your API key", type="password", value=own_key, placeholder="Paste your key")
                if st.form_submit_button("Save my key", key="btn_savekey"):
                    edit_ov(lambda o: o["odds"].__setitem__("own_key", ki.strip()))
                    st.rerun()
            if own_key:
                pg = st.segmented_control("Scorer & assist odds", [0, 1, 2], default=int(oo.get("player_gws", 1) or 0),
                                          format_func=lambda n: "Off" if n == 0 else f"Next {n} GW" + ("s" if n > 1 else ""),
                                          key=k + "pg", on_change=cb_odds_opt, args=("player_gws", k + "pg", 0))
                if st.button("Fetch with my key", type="primary", key="btn_fetch_own", use_container_width=True):
                    run_fetch(own_key, ("uk", "eu"), int(pg or 0), own=True)
            if odds.load_key() and not admin:
                st.divider()
                st.text_input("Owner password", type="password", key="adm_pw", on_change=cb_admin, args=("adm_pw",),
                              help="Only for the site owner: unlocks fetching the shared odds.")
        with c[1].popover("Details", use_container_width=True, disabled=not FEED, key="pop_odds_details"):
            odds_details_body()
        if admin:
            pgws = int(oo.get("player_gws", 1) or 0)
            if c[2].button("Fetch shared", type="primary", use_container_width=True, key="btn_fetch",
                           help="Fetch with the owner's key for everyone: match odds plus scorer/assist odds for the "
                                f"next {pgws} GW(s)."):
                run_fetch(odds.load_key(), ("uk", "eu"), pgws, own=False)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])


with t_fix:
    st.html('<div class="fp-hint">Drag a slider to set a team\'s <b>clean-sheet chance</b>. It also sets the other '
            'team\'s expected goals (CS% = e<sup>−xG</sup>), which moves every attacker and defender in the match. '
            'Fetch <b>auto odds</b> below, or tap <b>Odds</b> on a match to type clean-sheet prices yourself.</div>')
    render_odds_feed()
    c = st.columns([4, 1.2], vertical_alignment="bottom")
    gw = c[0].segmented_control("Gameweek", gws, default=gws[0], format_func=lambda g: f"GW{g}", key="fx_gw") or gws[0]
    f_gw = fx[fx.gw == gw].sort_values("kickoff")
    c[1].button("Reset this GW", use_container_width=True, on_click=cb_fix_reset, args=(list(f_gw.fid),), key="btn_reset_gw",
                disabled=not any(str(x) in ov["fixture"] for x in f_gw.fid))
    for r in f_gw.itertuples():
        with st.container(border=True):
            c = st.columns([2.3, 2.7, 2.7, 1.6], vertical_alignment="center", gap="medium")
            ko = (local_time(r.kickoff).strftime("%a %d %b %H:%M")
                  if r.kickoff else "")
            c[0].html(ui.match_label(f"m{r.fid}", TS[r.home], int(r.home), TS[r.away], int(r.away), ko,
                                     f"{r.lam_h:.2f} – {r.lam_a:.2f}"))
            o = ov["fixture"].get(str(r.fid), {})
            ff = FEED_FX.get(str(r.fid))
            for col_, side, team, lam_ag, base_lam, src in (
                    (c[1], "h", r.home, r.lam_a, r.lam_a_base, r.src_a),
                    (c[2], "a", r.away, r.lam_h, r.lam_h_base, r.src_h)):
                if src == "odds" and o.get(f"{side}_yes") is None and o.get(f"{side}_no") is None:
                    src = "feed"  # the odds came from the fetch, not from you
                cur = round(float(np.clip(100 * math.exp(-lam_ag), 1, 90)) * 2) / 2
                key = f"cs_{r.fid}_{side}_{cur}_{ss.ver}"
                col_.slider(f"{TS[team]} clean sheet", 1.0, 90.0, cur, 0.5, format="%.1f%%", key=key,
                            on_change=cb_cs, args=(r.fid, side, key, 100 * math.exp(-base_lam)))
                col_.html(f'<div class="fp-hint" style="margin:-14px 0 0">{ui.src_badge(src)} '
                          f'&nbsp;opponent xG {lam_ag:.2f}</div>')
            with c[3].popover("Odds", use_container_width=True, key=f"pop_fx_{r.fid}"):
                k = f"od_{r.fid}_{ss.ver}_"
                st.markdown(f"**{TNAME[r.home]} v {TNAME[r.away]}**")
                if ff:
                    x, o25 = ff["x12"], ff["overs"].get("2.5")
                    st.caption(f"Auto odds ({ff['books']} bookmakers, margin removed): {TS[r.home]} {100 * x[0]:.0f}% · "
                               f"draw {100 * x[1]:.0f}% · {TS[r.away]} {100 * x[2]:.0f}%"
                               + (f" · over 2.5 goals {100 * o25:.0f}%" if o25 else "")
                               + f" → xG {ff['lam_h']:.2f} – {ff['lam_a']:.2f}. Prices you type below win.")
                st.markdown("Clean sheet odds (decimal)")
                for side, team in (("h", r.home), ("a", r.away)):
                    a1, a2 = st.columns(2)
                    a1.number_input(f"{TS[team]}: Yes", 1.01, 100.0, num(o.get(f"{side}_yes")), 0.05, format="%.2f",
                                    key=k + f"{side}_yes",
                                    placeholder=f"auto {ff[f'{side}_yes']:.2f}" if ff else "e.g. 2.10")
                    a2.number_input(f"{TS[team]}: No", 1.01, 100.0, num(o.get(f"{side}_no")), 0.05, format="%.2f",
                                    key=k + f"{side}_no",
                                    placeholder=f"auto {ff[f'{side}_no']:.2f}" if ff else "optional")
                st.button("Save odds", key=k + "save", type="primary", use_container_width=True,
                          on_click=cb_fix_odds, args=(r.fid, k))
                st.button("Reset match", key=k + "reset", use_container_width=True,
                          on_click=cb_fix_reset, args=([r.fid],))

    st.html(ui.heading("calendar", "Fixture ticker"))
    tick = st.segmented_control("Show", ["Clean sheet %", "Expected goals for"], default="Clean sheet %", key="tick") \
        or "Clean sheet %"
    cells = {}
    for r in fx.itertuples():
        for team, val in ((r.home, (math.exp(-r.lam_a), r.lam_h)), (r.away, (math.exp(-r.lam_h), r.lam_a))):
            v = val[0] * 100 if tick == "Clean sheet %" else val[1]
            cells.setdefault(TS[team], {}).setdefault(f"GW{r.gw}", []).append(v)
    mat = pd.DataFrame({t: {g: (np.mean(v) if tick == "Clean sheet %" else sum(v)) for g, v in dd.items()}
                        for t, dd in cells.items()}).T.reindex(columns=[f"GW{g}" for g in gws])
    mat["Avg"] = mat.mean(axis=1)
    mat = mat.sort_values("Avg", ascending=False)
    lo, hi = (10, 50) if tick == "Clean sheet %" else (0.8, 2.4)
    st.dataframe(mat.style.map(lambda v: heat(v, lo, hi) if pd.notna(v) else "background-color: rgba(128,128,128,.2)")
                 .format("{:.0f}" if tick == "Clean sheet %" else "{:.2f}", na_rep="blank"),
                 use_container_width=True, height=738)


# --------------------------------------------------------------------------- players
def cb_mins_all(pid, key, mdef):
    v = ss[key]

    def f(o):
        po = o["player"].setdefault(str(pid), {})
        po["mins"] = {str(g): float(v) for g, d in mdef.items() if abs(v - d) >= 0.5}
    edit_ov(f)


def cb_mins_one(pid, g, key, d):
    v = ss[key]

    def f(o):
        mins = o["player"].setdefault(str(pid), {}).setdefault("mins", {})
        if v is None or abs(v - d) < 0.5:
            mins.pop(str(g), None)
        else:
            mins[str(g)] = float(v)
    edit_ov(f)


def cb_field(pid, field, key, dflt, tol):
    v = ss[key]

    def f(o):
        po = o["player"].setdefault(str(pid), {})
        if v is None or abs(v - dflt) < tol:
            po.pop(field, None)
        else:
            po[field] = float(v)
    edit_ov(f)


def cb_podds(pid, gw, k):
    gs, ast = num(ss.get(k + "gs")), num(ss.get(k + "as"))

    def f(o):
        go = o["player_odds"].setdefault(str(gw), {})
        val = {kk: vv for kk, vv in (("gs", gs), ("ast", ast)) if vv is not None}
        if val:
            go[str(pid)] = val
        else:
            go.pop(str(pid), None)
    edit_ov(f)


def cb_reset_player(pid):
    def f(o):
        o["player"].pop(str(pid), None)
        for g in o["player_odds"].values():
            g.pop(str(pid), None)
    edit_ov(f)
    ss.ver += 1


def cb_pick_from_squad():
    if ss.get("sq_pills") is not None:
        ss["ed_pick"] = ss["sq_pills"]


def render_player_editor(pid):
    r = P.loc[pid]
    po = ov["player"].get(str(pid), {})
    base = copy.deepcopy(ov)  # your edits for this player removed; fetched odds still count as the model
    base["player"].pop(str(pid), None)
    for g in base["player_odds"].values():
        g.pop(str(pid), None)
    RB = run_model(model_ov(base), S_JSON, ss.token, STAMP)
    yours, mod = xp.loc[pid], RB["xp"].loc[pid]
    edited = pid in edited_ids

    left, right = st.columns([1, 1.45], gap="large")
    with left:
        st.html(player_card_html(pid, f"ed{pid}"))
        m1, m2 = st.columns(2)
        dt = yours.sum() - mod.sum()
        m1.metric(f"xPts, next {len(gws)} GWs", f"{yours.sum():.1f}",
                  delta=f"{dt:+.1f} vs model" if abs(dt) >= 0.05 else None)
        d1 = yours.iloc[0] - mod.iloc[0]
        m2.metric(f"GW{gws[0]} xPts", f"{yours.iloc[0]:.1f}", delta=f"{d1:+.1f}" if abs(d1) >= 0.05 else None)
        dfc = pd.DataFrame({"GW": [f"GW{g}" for g in gws] * 2, "Who": ["Model"] * len(gws) + ["Yours"] * len(gws),
                            "xPts": list(mod.values) + list(yours.values)})
        st.altair_chart(alt.Chart(dfc).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
            x=alt.X("GW:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)), xOffset=alt.XOffset("Who:N", sort=["Model", "Yours"]),
            y=alt.Y("xPts:Q", title="xPts"),
            color=alt.Color("Who:N", scale=alt.Scale(domain=["Model", "Yours"], range=[PAL["mute"], PAL["acc"]]),
                            legend=alt.Legend(orient="top", title=None)),
            tooltip=["GW", "Who", alt.Tooltip("xPts:Q", format=".2f")]).properties(height=210),
            use_container_width=True)
        st.button("Reset this player to the model", on_click=cb_reset_player, args=(pid,), key="btn_reset_player",
                  use_container_width=True, disabled=not edited)

    with right:
        mdef = {g: float(D.at[pid, f"mins_{g}"]) for g in gws}
        mins_now = {g: num(po.get("mins", {}).get(str(g))) for g in gws}
        mins_now = {g: (mdef[g] if v is None else v) for g, v in mins_now.items()}
        allv = int(round(mins_now[gws[0]]))
        key = f"pm_all_{pid}_{allv}_{ss.ver}"
        st.slider("Expected minutes per match (sets every gameweek)", 0, 90, allv, 1, key=key,
                  on_change=cb_mins_all, args=(pid, key, mdef),
                  help=f"Model: {mdef[gws[0]]:.0f} in GW{gws[0]}. 90 = nailed starter, ~60 = often subbed, 0 = out.")
        with st.expander("Fine-tune minutes per gameweek", key="exp_mins"):
            cols = st.columns(len(gws))
            for col_, g in zip(cols, gws):
                cur = int(round(mins_now[g]))
                k = f"pm_{pid}_{g}_{cur}_{ss.ver}"
                col_.number_input(f"GW{g}", 0, 90, cur, 5, key=k, on_change=cb_mins_one, args=(pid, g, k, mdef[g]))
        for field, lab, mx, step, hlp in (
                ("xg90", "xG per 90 (vs an average opponent)", 1.5, 0.01,
                 "Goal threat per 90 minutes. Fixture difficulty is applied on top."),
                ("xa90", "xA per 90 (vs an average opponent)", 1.0, 0.01, "Assist threat per 90 minutes."),
                ("bonus90", "Bonus points per 90", 2.0, 0.05, "Average bonus. Fixture-to-fixture variation is kept.")):
            dflt = float(D.at[pid, field])
            cur = num(po.get(field))
            cur = round(round((dflt if cur is None else cur) / step) * step, 2)
            cur = min(cur, mx)
            key = f"pr_{field}_{pid}_{cur}_{ss.ver}"
            st.slider(lab, 0.0, mx, cur, step, key=key, on_change=cb_field, args=(pid, field, key, dflt, step / 2 + 1e-9),
                      help=f"{hlp} Model: {dflt:.2f}.")
        st.html(ui.label("target", "Bookmaker odds", "decimal"))
        oc = st.columns([1.1, 1, 1], vertical_alignment="bottom")
        ogw = oc[0].selectbox("Gameweek", gws, format_func=lambda g: f"GW{g}", key=f"po_gw_{pid}")
        go = ov["player_odds"].get(str(ogw), {}).get(str(pid), {})
        fgo = FEED_PO.get(str(ogw), {}).get(str(pid), {})
        k = f"po_{pid}_{ogw}_{ss.ver}_"
        oc[1].number_input("Anytime scorer", 1.01, 1000.0, num(go.get("gs")), 0.05, format="%.2f", key=k + "gs",
                           placeholder=f"auto {fgo['gs']:.2f}" if "gs" in fgo else "e.g. 3.50",
                           on_change=cb_podds, args=(pid, ogw, k))
        oc[2].number_input("To assist", 1.01, 1000.0, num(go.get("ast")), 0.05, format="%.2f", key=k + "as",
                           placeholder=f"auto {fgo['ast']:.2f}" if "ast" in fgo else "e.g. 4.00",
                           on_change=cb_podds, args=(pid, ogw, k))
        if fgo:
            st.caption("Auto odds from US bookmakers (median) are shown greyed out and already count in the model. "
                       "Type a price to replace them.")


def render_bulk_table():
    c = st.columns([2, 2, 2, 1])
    t_o = c[0].selectbox("Team", ["All"] + sorted(TS.values), key="ov_team")
    p_o = c[1].multiselect("Position", model.POS_LIST, key="ov_pos")
    q_o = c[2].text_input("Search", key="ov_q")
    only = c[3].checkbox("Only edited", key="ov_only")
    ids = P.index
    m = pd.Series(True, index=ids)
    if t_o != "All":
        m &= P.team_short == t_o
    if p_o:
        m &= P.pos.isin(p_o)
    if q_o:
        m &= P["name"].str.contains(q_o, case=False) | P.full_name.str.contains(q_o, case=False)
    if only:
        m &= ids.astype(str).isin(ov["player"].keys())
    if t_o == "All" and not q_o and not only:
        m &= D[f"mins_{gws[0]}"] >= 20
    ids = xp.loc[ids[m]].sum(axis=1).sort_values(ascending=False).index[:250]
    pov = ov["player"]
    df = pd.DataFrame({"Player": P.loc[ids, "name"], "Team": P.loc[ids, "team_short"], "Pos": P.loc[ids, "pos"]},
                      index=ids)
    mins_cols = {g: f"xMins GW{g}" for g in gws}
    for g, cname in mins_cols.items():
        df[cname] = pd.Series([num(pov.get(str(p), {}).get("mins", {}).get(str(g))) for p in ids], index=ids,
                              dtype=float).fillna(D.loc[ids, f"mins_{g}"])
    for k, cname in (("xg90", "xG/90"), ("xa90", "xA/90"), ("bonus90", "Bonus/90")):
        df[cname] = pd.Series([num(pov.get(str(p), {}).get(k)) for p in ids], index=ids, dtype=float).fillna(D.loc[ids, k])
    cfg = {c_: NUM(c_, min_value=0.0, max_value=95.0, step=1.0, format="%.0f") for c_ in mins_cols.values()}
    cfg |= {c_: NUM(c_, min_value=0.0, max_value=3.0, step=0.01, format="%.2f") for c_ in ("xG/90", "xA/90", "Bonus/90")}
    editable = list(mins_cols.values()) + ["xG/90", "xA/90", "Bonus/90"]
    with st.form("ov_form"):
        ed = st.data_editor(df, key=f"ov_ed_{t_o}_{'-'.join(p_o)}_{q_o}_{only}_{ss.ver}", hide_index=True,
                            use_container_width=True, height=480, column_config=cfg,
                            disabled=[c_ for c_ in df.columns if c_ not in editable])
        if st.form_submit_button("Save table", type="primary"):
            for pid, row in ed.iterrows():
                o = pov.get(str(pid), {})
                mins = o.get("mins", {})
                for g, cname in mins_cols.items():
                    v, dflt = num(row[cname]), float(D.at[pid, f"mins_{g}"])
                    if v is None or abs(v - dflt) < 0.5:
                        mins.pop(str(g), None)
                    else:
                        mins[str(g)] = v
                o["mins"] = mins
                for k, cname in (("xg90", "xG/90"), ("xa90", "xA/90"), ("bonus90", "Bonus/90")):
                    v, dflt = num(row[cname]), float(D.at[pid, k])
                    if v is None or abs(v - dflt) < 1e-6:
                        o.pop(k, None)
                    else:
                        o[k] = v
                pov[str(pid)] = o
            save_and_rerun(ov)


def render_bulk_odds():
    c = st.columns([2, 2, 2])
    gw = c[0].selectbox("Gameweek", gws, key="po_gw", format_func=lambda g: f"GW{g}")
    teams_in = sorted({TS[t] for t in pd.concat([fx[fx.gw == gw].home, fx[fx.gw == gw].away])})
    tsel = c[1].selectbox("Team", ["All"] + teams_in, key="po_team")
    minm = c[2].slider("Hide players under xMins", 0, 90, 30, 5, key="po_min")
    go = ov["player_odds"].setdefault(str(gw), {})
    d = slots[(slots.gw == gw) & (slots.match_no == 0)].set_index("pid").join(P[["name", "team_short", "pos"]])
    keep = (d.xmins >= minm) | d.index.astype(str).isin(go.keys())
    if tsel != "All":
        keep &= d.team_short == tsel
    d = d[keep]
    df = pd.DataFrame({
        "Player": d["name"], "Team": d.team_short, "Pos": d.pos,
        "Opp": [f"{TS[o]} ({'H' if h else 'a'})" for o, h in zip(d.opp, d.is_home)],
        "xMins": d.xmins, "Model xG": d.xg_model, "Model xA": d.xa_model,
        "Scorer odds": [num(go.get(str(p), {}).get("gs")) for p in d.index],
        "Assist odds": [num(go.get(str(p), {}).get("ast")) for p in d.index],
        "Auto scorer": [num(FEED_PO.get(str(gw), {}).get(str(p), {}).get("gs")) for p in d.index],
        "Auto assist": [num(FEED_PO.get(str(gw), {}).get(str(p), {}).get("ast")) for p in d.index],
        "xG used": d.xg, "xA used": d.xa,
    }, index=d.index)
    odds_cols = ["Scorer odds", "Assist odds", "Auto scorer", "Auto assist"]
    df[odds_cols] = df[odds_cols].astype(float)
    if not FEED_PO:
        df = df.drop(columns=["Auto scorer", "Auto assist"])
    df = df.sort_values(["Team", "Model xG"], ascending=[True, False])
    cfg = {c_: NUM(c_, min_value=1.01, max_value=1000.0, step=0.01, format="%.2f") for c_ in ("Scorer odds", "Assist odds")}
    cfg |= {c_: NUM(c_, format="%.2f") for c_ in ("Model xG", "Model xA", "xG used", "xA used", "Auto scorer", "Auto assist")}
    cfg |= {"xMins": NUM(format="%.0f")}
    with st.form(f"po_form_{gw}"):
        ed = st.data_editor(df, key=f"po_ed_{gw}_{tsel}_{minm}_{ss.ver}", hide_index=True, use_container_width=True,
                            height=480, disabled=[c_ for c_ in df.columns if c_ not in ("Scorer odds", "Assist odds")],
                            column_config=cfg)
        if st.form_submit_button("Save odds", type="primary"):
            for pid, row in ed.iterrows():
                o = {k: num(row[c_]) for c_, k in (("Scorer odds", "gs"), ("Assist odds", "ast")) if num(row[c_]) is not None}
                if o:
                    go[str(pid)] = o
                else:
                    go.pop(str(pid), None)
            save_and_rerun(ov)


with t_players:
    st.html('<div class="fp-hint">Pick a player and drag the sliders. The projection updates straight away, and '
            'the chart compares your numbers with the model\'s. Edits are saved automatically.</div>')
    order = list(xp.sum(axis=1).sort_values(ascending=False).index)
    if len(my_squad):
        st.pills("Your squad", my_squad, format_func=lambda p: P.at[p, "name"], key="sq_pills",
                 on_change=cb_pick_from_squad)
    pick = st.selectbox("Player (type to search)", order, format_func=label, key="ed_pick")
    render_player_editor(pick)
    st.write("")
    with st.expander("Edit many players at once (table)", key="exp_bulk"):
        render_bulk_table()
    with st.expander("Enter scorer / assist odds for many players at once", key="exp_bulkodds"):
        st.caption("Bookmakers void these bets if the player doesn't play, so odds are combined with the chance "
                   "of appearing. In a double gameweek they apply to the first match.")
        render_bulk_odds()


# --------------------------------------------------------------------------- teams
def cb_team(team, ka, kd):
    a, d = ss[ka], ss[kd]

    def f(o):
        if a == 0 and d == 0:
            o["team"].pop(str(team), None)
        else:
            o["team"][str(team)] = {"att": 1 + a / 100, "def": 1 + d / 100}
    edit_ov(f)


with t_teams:
    st.html('<div class="fp-hint">Ratings come from recent match xG and goals plus any clean-sheet odds you\'ve '
            'entered. Nudge a team up or down, for example after a new manager or a key injury. '
            'Every fixture and player for that team updates.</div>')
    left, right = st.columns([1, 1.5], gap="large")
    with left:
        team = st.selectbox("Team", sorted(TS.index, key=lambda t: TNAME[t]), format_func=lambda t: TNAME[t],
                            key="tm_pick")
        tm = ov["team"].get(str(team), {})
        att = int(round((float(tm.get("att", 1)) - 1) * 100))
        dfn = int(round((float(tm.get("def", 1)) - 1) * 100))
        k = f"{team}_{att}_{dfn}_{ss.ver}"
        st.slider("Attack", -50, 50, att, 5, format="%+d%%", key="tm_att_" + k, on_change=cb_team,
                  args=(team, "tm_att_" + k, "tm_def_" + k), help="+10% = scores 10% more expected goals.")
        st.slider("Defence", -50, 50, dfn, 5, format="%+d%%", key="tm_def_" + k, on_change=cb_team,
                  args=(team, "tm_att_" + k, "tm_def_" + k), help="+10% = concedes about 10% fewer expected goals.")
        rows = []
        for r in fx.sort_values("kickoff").itertuples():
            if team in (r.home, r.away):
                home = r.home == team
                xf, xa_ = (r.lam_h, r.lam_a) if home else (r.lam_a, r.lam_h)
                rows.append({"GW": f"GW{r.gw}", "Opp": f"{TS[r.away] if home else TS[r.home]} ({'H' if home else 'a'})",
                             "xG for": xf, "xG against": xa_, "CS %": 100 * math.exp(-xa_)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                     column_config={"xG for": NUM(format="%.2f"), "xG against": NUM(format="%.2f"),
                                    "CS %": NUM(format="%.0f%%")})
        if ov["team"] and st.button("Reset all team adjustments", use_container_width=True, key="btn_reset_teams"):
            edit_ov(lambda o: o.__setitem__("team", {}))
            ss.ver += 1
            st.rerun()
    with right:
        tdf = pd.DataFrame({
            "Team": TNAME, "Attack (xG/match)": R["base_att"], "Defence (xGA/match)": R["base_conc"],
            "Your adjustment": [
                ", ".join(s_ for s_ in (
                    f"att {(float(ov['team'].get(str(t), {}).get('att', 1)) - 1) * 100:+.0f}%"
                    if abs(float(ov['team'].get(str(t), {}).get('att', 1)) - 1) > 1e-9 else "",
                    f"def {(float(ov['team'].get(str(t), {}).get('def', 1)) - 1) * 100:+.0f}%"
                    if abs(float(ov['team'].get(str(t), {}).get('def', 1)) - 1) > 1e-9 else "") if s_)
                for t in TS.index],
        }, index=TS.index).sort_values("Attack (xG/match)", ascending=False)
        hi_a = float(tdf["Attack (xG/match)"].max()) * 1.05
        hi_d = float(tdf["Defence (xGA/match)"].max()) * 1.05
        st.dataframe(tdf, hide_index=True, use_container_width=True, height=738, column_config={
            "Attack (xG/match)": st.column_config.ProgressColumn(format="%.2f", min_value=0, max_value=hi_a),
            "Defence (xGA/match)": st.column_config.ProgressColumn(
                format="%.2f", min_value=0, max_value=hi_d, help="Lower = better defence"),
        })


# --------------------------------------------------------------------------- solver
def solver_plan_steps(res):
    """Solver output -> report steps (outs and ins paired by position)."""
    steps = []
    for g in res["plan"]:
        tr, ins = [], list(g["in"])
        for o in g["out"]:
            i = next((x for x in ins if P.at[x, "pos"] == P.at[o, "pos"]), ins[0] if ins else None)
            if i is not None:
                ins.remove(i)
                tr.append((o, i))
        steps.append({"gw": g["gw"], "squad": g["lineup"] + g["bench"], "xi": g["lineup"], "cap": g["captain"],
                      "vice": g["vice"], "bench": g["bench"], "tr": tr, "ft": g["ft"], "itb": g["itb"],
                      "hits": g["hits"], "chip": g["chip"]})
    return steps


def draft_plan_steps(ds):
    return [{"gw": g, "squad": s["squad"], "xi": s["xi"], "cap": s["cap"], "vice": s["vice"], "bench": s["bench"],
             "tr": s["tr"], "ft": s["ft"], "itb": s["bank"], "hits": s["hits"], "chip": None}
            for g, s in ds.items()]


@st.cache_data(max_entries=24, show_spinner="Building the plan report…")
def cached_report(plan_json, base_json, ov_json, s_json, token, stamp=None):
    core_, _, _ = load(token)
    R_ = run_model(ov_json, s_json, token, stamp)
    P_ = core_["players"].set_index("id")
    eo = report.field_eo(P_, R_["xp"], R_["slots"], R_["gws"])
    return report.analyse(json.loads(plan_json), P_, R_["xp"], R_["slots"], eo, json.loads(base_json),
                          report.team_tiers(R_["base_att"], R_["base_conc"]), core_["scoring"])


def render_plan_report(plan, key, base_squad):
    A = cached_report(json.dumps(plan, default=int, sort_keys=True),
                      json.dumps([int(p) for p in (base_squad or plan[0]["squad"])]), model_ov(ov), S_JSON, ss.token,
                      STAMP)
    nm = lambda p: P.at[p, "name"]
    at_risk = sum(r["state"] == "At risk" for r in A["robust"])
    st.html(ui.stat_strip([
        ("Template", f"{100 * A['template']:.0f}%", False),
        ("Swing vs field", f"±{A['swing_pg']:.1f} pts/GW", False),  # typical gap to the field's score
        ("Health", f"{A['health']:+.1f} pts/GW", True),
        ("Transfers add", f"{A['transfer_gain']:+.1f} pts", False),
        ("Robustness", f"{at_risk}/{len(A['robust'])} GWs at risk", False),
        ("Favourable fixtures", f"{100 * A['favourable']:.0f}%", False)]))
    st.caption("\"The field\" is the average FPL manager, estimated from overall ownership (start chance plus an "
               "estimated captaincy share). FPL doesn't publish live effective ownership before the deadline.")
    t = st.tabs(["Swing", "Health", "Transfers", "Robustness", "Availability", "Points DNA", "Fixtures"])

    def bet_rows(df):
        return pd.DataFrame({"Player": [nm(p) for p in df.index], "Team": [P.at[p, "team_short"] for p in df.index],
                             "You": [f"{int(r.gws)}/{len(plan)} GWs" + (f" (C {int(r.cap)})" if r.cap else "")
                                     if r.gws else "not owned" for r in df.itertuples()],
                             "Field EO": 100 * df["eo"], "Swing": df["swing"]})
    cfg = {"Field EO": NUM(format="%.0f%%"), "Swing": NUM(format="%+.1f pts")}
    with t[0]:
        st.html(f'<div class="fp-hint"><b>{100 * A["template"]:.0f}% template</b>: how much of your team (captain '
                f'counted twice) the average manager also has. <b>±{A["swing_pg"]:.1f} pts</b>: the typical gap '
                'between your gameweek score and the field\'s. Your biggest bets for and against the field:</div>')
        c1, c2 = st.columns(2, gap="large")
        with c1:
            st.html(ui.label(None, "Betting for", "you own more than the field", "acc"))
            st.dataframe(bet_rows(A["bets_for"]), hide_index=True, use_container_width=True, column_config=cfg)
        with c2:
            st.html(ui.label(None, "Betting against", "the field owns more than you", "neg"))
            st.dataframe(bet_rows(A["bets_against"]), hide_index=True, use_container_width=True, column_config=cfg)
        ts = A["team_swing"].head(12).copy()
        ts["Team"] = [TS[int(i)] for i in ts.index]
        ts["Side"] = np.where(ts["you"] >= ts["field"], "You own more", "Field owns more")
        st.html(ui.label("teams", "Swing by team", "which clubs drive the difference between you and the field"))
        st.altair_chart(alt.Chart(ts).mark_bar(cornerRadiusTopRight=3, cornerRadiusBottomRight=3).encode(
            y=alt.Y("Team:N", sort="-x", title=None), x=alt.X("share:Q", title="Share of swing", axis=alt.Axis(format="%")),
            color=alt.Color("Side:N", scale=alt.Scale(domain=["You own more", "Field owns more"], range=[PAL["acc"], PAL["neg"]]),
                            legend=alt.Legend(orient="top", title=None)),
            tooltip=["Team", alt.Tooltip("you:Q", title="You (players/GW)", format=".1f"),
                     alt.Tooltip("field:Q", title="Field (players/GW)", format=".1f"),
                     alt.Tooltip("share:Q", format=".0%")]).properties(height=alt.Step(30)),
            use_container_width=True)
    with t[1]:
        hp = pd.DataFrame({"GW": [f"GW{g}" for g in A["gws"]] * 2, "Who": ["You"] * len(plan) + ["Field"] * len(plan),
                           "xPts": A["you_pg"] + A["field_pg"]})
        st.html(f'<div class="fp-hint"><b>{A["health"]:+.1f} pts per gameweek</b> versus the average manager '
                '(hits included).</div>')
        st.altair_chart(alt.Chart(hp).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
            x=alt.X("GW:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)), xOffset="Who:N",
            y=alt.Y("xPts:Q", title="Expected points"),
            color=alt.Color("Who:N", scale=alt.Scale(domain=["You", "Field"], range=[PAL["acc"], PAL["mute"]]),
                            legend=alt.Legend(orient="top", title=None)),
            tooltip=["GW", "Who", alt.Tooltip("xPts:Q", format=".1f")]).properties(height=220), use_container_width=True)
        st.html(ui.label("search", "Weak spots", "regular starters a same-priced or cheaper player beats over the plan"))
        if A["weak"]:
            st.dataframe(pd.DataFrame([{"Starter": nm(w["pid"]), "£": w["price"], "Better option": nm(w["alt"]),
                                        "Its £": w["alt_price"], "Gain": w["gain"]} for w in A["weak"]]),
                         hide_index=True, use_container_width=True,
                         column_config={"£": NUM(format="%.1f"), "Its £": NUM(format="%.1f"), "Gain": NUM(format="+%.1f pts")})
        else:
            st.caption("No weak spots: every regular starter holds up against same-priced or cheaper players.")
    with t[2]:
        st.html(f'<div class="fp-hint">Your planned transfers add <b>{A["transfer_gain"]:+.1f} pts</b> over the plan '
                f'compared with making none{" (after " + str(4 * A["hits_total"]) + " pts of hits)" if A["hits_total"] else ""}.</div>')
        if A["moves"]:
            st.dataframe(pd.DataFrame([{"GW": f"GW{m['gw']}", "Out": nm(m["out"]), "In": nm(m["in"]), "Type": m["kind"],
                                        "Gain": m["gain"]} for m in A["moves"]]),
                         hide_index=True, use_container_width=True, column_config={"Gain": NUM(format="%+.1f pts")})
        else:
            st.caption("No transfers in this plan.")
    with t[3]:
        rb = pd.DataFrame(A["robust"])
        worst = rb.sort_values(["ft_left", "itb"]).iloc[0]
        st.html(ui.stat_strip([("Worst point", f"GW{int(worst.gw)}", False), ("Lowest bank", f"£{rb.itb.min():.1f}m", False),
                               ("Fewest free transfers left", str(int(rb.ft_left.min())), False)]))
        rb["GW"] = "GW" + rb.gw.astype(str)
        st.altair_chart(alt.Chart(rb).mark_bar(cornerRadius=4, height=26).encode(
            x=alt.X("GW:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)), y=alt.value(16),
            color=alt.Color("state:N", scale=alt.Scale(domain=["Flexible", "Tight", "At risk"],
                                                       range=[PAL["info"], PAL["warn"], PAL["neg"]]),
                            legend=alt.Legend(orient="top", title=None)),
            tooltip=["GW", alt.Tooltip("ft_left:Q", title="Free transfers left"), alt.Tooltip("itb:Q", title="Bank £m", format=".1f"),
                     "state"]).properties(height=70), use_container_width=True)
        st.caption("After each week's moves. At risk = no free transfer left and under £1.0m in the bank, so a late "
                   "injury would cost a hit or leave you stuck. Tight = one of the two.")
    with t[4]:
        av = pd.DataFrame(A["avail"])
        st.html(ui.stat_strip([("Chance a starter misses (avg)", f"{100 * av.p_any.mean():.0f}%", False),
                               ("Expected autosubs per GW", f"{av.exp_subs.mean():.2f}", False),
                               ("Expected pts lost", f"{av.lost.sum():.1f}", False)]))
        st.dataframe(pd.DataFrame({"GW": [f"GW{g}" for g in av.gw], "Chance a starter misses": 100 * av.p_any,
                                   "Expected autosubs": av.exp_subs, "Pts lost after bench cover": av.lost}),
                     hide_index=True, use_container_width=True,
                     column_config={"Chance a starter misses": NUM(format="%.0f%%"), "Expected autosubs": NUM(format="%.2f"),
                                    "Pts lost after bench cover": NUM(format="%.1f")})
    with t[5]:
        names = {"pts_goals": "Goals", "pts_assists": "Assists", "pts_cs": "Clean sheets", "pts_bonus": "Bonus",
                 "pts_saves": "Saves", "pts_dc": "Def. contribution", "pts_app": "Appearance"}
        cn = {"pts_goals": ("goals", "goals"), "pts_assists": ("assists", "assists"), "pts_cs": ("cs", "clean sheets"),
              "pts_bonus": ("bonus", "bonus pts"), "pts_saves": ("saves", "saves"), "pts_dc": ("dc", "DC returns"),
              "pts_app": ("apps", "appearances")}
        col = {p[0]: p[2] for p in PARTS}
        dd = pd.DataFrame([{"Part": names[k], "Pts": A["dna"][k], "c": col.get(k, PAL["mute"]),
                            "Count": f"~{A['dna_counts'][cn[k][0]]:.1f} {cn[k][1]}"} for k in names])
        tot = dd.Pts.sum()
        dd["Share"] = dd.Pts / tot if tot else 0
        neg = A["dna"]["pts_conceded"] + A["dna"]["pts_cards"]
        st.html(f'<div class="fp-hint">Where your <b>{tot + neg:.0f} expected points</b> come from (captain counted '
                f'twice; goals conceded and cards cost {neg:.1f}).</div>')
        st.altair_chart(alt.Chart(dd).mark_bar(height=34).encode(
            x=alt.X("sum(Share):Q", stack="normalize", axis=None), color=alt.Color(
                "Part:N", scale=alt.Scale(domain=list(dd.Part), range=list(dd.c)), legend=alt.Legend(orient="bottom", title=None, columns=7)),
            order=alt.Order("Pts:Q", sort="descending"),
            tooltip=["Part", alt.Tooltip("Pts:Q", format=".1f"), alt.Tooltip("Share:Q", format=".0%"), "Count"]).properties(height=90),
            use_container_width=True)
        st.dataframe(dd[["Part", "Pts", "Share", "Count"]].sort_values("Pts", ascending=False), hide_index=True,
                     use_container_width=True, column_config={"Pts": NUM(format="%.1f"), "Share": NUM(format="%.0f%%")}
                     | {"Share": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)})
    with t[6]:
        m = A["fixture_mat"]
        st.html(f'<div class="fp-hint"><b>{100 * A["favourable"]:.0f}% of your expected points</b> come from matches '
                'where your player\'s team is stronger than the opponent (teams split 7 / 6 / 7 by expected goal '
                'difference). Rows: your player\'s team, columns: the opponent.</div>')
        st.html(ui.fixture_matrix(m))


SOLVER_PRESETS = [  # name, description, risk, disruption %
    ("Balanced", "moderate disruption", 0.0, 50),
    ("Differentials", "stable outlook, chasing upside", 0.5, 25),
    ("Consistent", "stable outlook, steady picks", -0.5, 25),
    ("No surprises", "assume nothing changes", 0.0, 0),
    ("Roll more", "high disruption, keep transfers", 0.0, 75),
    ("Custom", "your own risk and disruption", None, None),
]


def solver_tuning(ddp):
    """Disruption % -> (weekly decay of later gameweeks, value of a banked free transfer at the end)."""
    d = ddp / 100
    return round(0.97 - 0.3 * d, 3), round(0.5 + 2.5 * d, 2)


def cb_preset():
    p = next((x for x in SOLVER_PRESETS if x[0] == ss.get("sv_preset")), None)
    if p and p[2] is not None:
        ss["sv_risk"], ss["sv_ddp"] = p[2], p[3]
    edit_ov(lambda o: o["solver"].update(preset=ss.get("sv_preset") or "Custom", risk=ss["sv_risk"], ddp=ss["sv_ddp"]))


def cb_custom():
    ss["sv_preset"] = "Custom"
    edit_ov(lambda o: o["solver"].update(preset="Custom", risk=ss["sv_risk"], ddp=ss["sv_ddp"]))


def points_sigma():
    """Standard deviation of each player's points per gameweek (goals, assists, clean sheets, bonus)."""
    sc = core["scoring"]
    pos = slots.pid.map(P["pos"])
    gp = pos.map(sc["goals_scored"]).astype(float)
    cp = pos.map(sc["clean_sheets"]).astype(float)
    pcs = slots.p60 * slots.cs_prob
    var = gp ** 2 * slots.xg + sc["assists"] ** 2 * slots.xa + cp ** 2 * pcs * (1 - pcs) + 2.0 * slots.pts_bonus
    return var.groupby([slots.pid, slots.gw]).sum().pow(0.5).unstack().reindex(index=P.index, columns=gws).fillna(0)


def suggest_chips(plan_gws):
    """Best week for each chip still available, with the extra expected points it would bring."""
    used = entry["chips_used"] if entry else []
    out = []
    best = {}
    for g in plan_gws:
        sq = DSTATE[g]["squad"] if DSTATE else my_squad
        xi, bench = optimizer.best_xi(sq, xp[g], P["pos"])
        left = data.chips_left(used, core.get("chips", []), g)
        own = sum(xp.at[p, g] for p in xi) + max(xp.at[p, g] for p in xi)
        if "3xc" in left:
            v = max(xp.at[p, g] for p in xi)
            if v > best.get("tc", (0, None))[0]:
                best["tc"] = (v, g)
        if "bboost" in left:
            v = sum(xp.at[p, g] for p in bench)
            if v > best.get("bb", (0, None))[0]:
                best["bb"] = (v, g)
        if "freehit" in left:
            sell_v = sum(DSTATE[g]["sell"].get(p, P.at[p, "price"]) for p in sq) if DSTATE else P.loc[sq, "price"].sum()
            budget = sell_v + (DSTATE[g]["bank"] if DSTATE else float(entry["bank"]))
            r = optimizer.solve(xp[[g]], P, squad=None, bank=float(budget), time_limit=8, bench_weight=0.0,
                                bench_gk_weight=0.0, ft_value=0.0)
            if r["plan"]:
                v = r["plan"][0]["xpts"] - own
                if v > best.get("fh", (0, None))[0]:
                    best["fh"] = (v, g)
    for k, name in (("tc", "Triple Captain"), ("bb", "Bench Boost"), ("fh", "Free Hit")):
        if k in best:
            out.append({"key": k, "chip": name, "gw": best[k][1], "gain": float(best[k][0])})
    out.append({"key": "wc", "chip": "Wildcard", "gw": None, "gain": 0.0,
                "note": "Wildcard: try a week in the box and compare plan totals"})
    return out


def cb_apply_chips(sug, plan_gws):
    for s in sug:
        if s["gw"] in plan_gws:
            ss[f"chip_{s['key']}"] = s["gw"]


def render_rules(so):
    rules = so.get("rules", [])
    tn = TNAME.to_dict()
    st.html('<div class="fp-hint">Rules every plan must follow. <b>Must</b> rules can\'t be broken; <b>Prefer</b> '
            'rules add the points you set to the plan whenever they hold, so the solver weighs them against '
            'expected points.</div>')
    for i, r in enumerate(rules):
        c = st.columns([6, 1], vertical_alignment="center")
        c[0].html(f'<div class="fp-label">{ui.icon("check")}<span>{html.escape(optimizer.rule_text(r, tn))}</span></div>')
        if c[1].button("Remove", key=f"rule_rm_{i}_{ss.ver}", use_container_width=True):
            edit_ov(lambda o: o["solver"]["rules"].pop(i))
            ss.ver += 1
            st.rerun()
    with st.form("rule_form", border=True):
        c = st.columns([1.4, 1.1, 0.8, 1.2, 1.4])
        kind = c[0].selectbox("Rule", ["must", "prefer", "nobuy"],
                              format_func={"must": "Must have", "prefer": "Prefer to have", "nobuy": "Must not buy"}.get)
        op = c[1].selectbox("How many", ["at least", "at most"], help="Ignored for 'Must not buy'")
        n = c[2].number_input("N", 0, 15, 2)
        pos = c[3].selectbox("Position", ["Any", "GKP", "DEF", "MID", "FWD"])
        team = c[4].selectbox("Club", [None] + sorted(TS.index, key=lambda t: TNAME[t]),
                              format_func=lambda t: "Any club" if t is None else TNAME[t])
        c = st.columns([1.2, 1.2, 1.2, 1.2, 1.4])
        maxp = c[0].number_input("Max price (£m, 0 = any)", 0.0, 15.0, 0.0, 0.5)
        pens = c[1].checkbox("On penalties", help="First-choice penalty taker in FPL's data")
        g1 = c[2].selectbox("From", gws, format_func=lambda g: f"GW{g}")
        g2 = c[3].selectbox("To", gws, index=len(gws) - 1, format_func=lambda g: f"GW{g}")
        bonus = c[4].number_input("Worth (pts per GW, Prefer)", 0.0, 10.0, 2.0, 0.5)
        if st.form_submit_button("Add rule", key="btn_addrule"):
            r = {"kind": kind, "op": op, "n": int(n), "pos": pos, "team": int(team) if team else None,
                 "max_price": float(maxp) or None, "pens": bool(pens), "gw_from": int(min(g1, g2)),
                 "gw_to": int(max(g1, g2)), "bonus": float(bonus)}
            edit_ov(lambda o: o["solver"].setdefault("rules", []).append(r))
            ss.ver += 1
            st.rerun()


def render_solver():
    so = ov["solver"]
    if entry_err:
        st.warning(f"Couldn't load team {tid}: {entry_err}")
    mode = st.segmented_control("Start from", ["My FPL team", "New squad from scratch"],
                                default="My FPL team" if entry else "New squad from scratch",
                                key=f"mode_{tid}_{entry is not None}") or "My FPL team"
    scratch = mode != "My FPL team"
    squad, sell, ft = [], {}, 1
    if not scratch and not entry:
        st.info("Add your FPL team ID with **Team** at the top to plan from your squad.")
        return

    c = st.columns(4)
    if scratch:
        bank = c[0].number_input("Budget (£m)", 50.0, 120.0, 100.0, 0.5)
    else:
        bank = c[0].number_input("In the bank (£m)", 0.0, 100.0, float(entry["bank"]), 0.1)
        ft = c[1].number_input("Free transfers", 0, 5, int(entry["ft"]),
                               help="Calculated from your transfer history. Check it against the FPL site.")
    n_plan = c[2].slider("Plan over (gameweeks)", 1, len(gws), len(gws), key="n_plan")
    plan_gws = gws[:n_plan]

    st.html(ui.label("sliders", "Objective", "pick a preset or tune risk and disruption yourself"))
    ss.setdefault("sv_risk", float(so.get("risk", 0.0)))
    ss.setdefault("sv_ddp", int(so.get("ddp", 50)))
    ss.setdefault("sv_preset", so.get("preset", "Balanced"))
    st.pills("Preset", [p[0] for p in SOLVER_PRESETS], key="sv_preset", on_change=cb_preset,
             format_func=lambda n: next(f"{p[0]} · {p[1]}" for p in SOLVER_PRESETS if p[0] == n),
             label_visibility="collapsed")
    c = st.columns(2, gap="large")
    risk = c[0].select_slider("Risk preference", options=[-1.0, -0.5, 0.0, 0.5, 1.0], key="sv_risk",
                              format_func=lambda v: {-1.0: "Cautious", -0.5: "Careful", 0.0: "Balanced",
                                                     0.5: "Bold", 1.0: "Aggressive"}[v], on_change=cb_custom,
                              help="Cautious prefers steady, reliable points. Aggressive prefers players with more "
                                   "upside (and more variance), which tend to be differentials.")
    ddp = c[1].slider("Disruption probability", 0, 100, key="sv_ddp", step=5, format="%d%%", on_change=cb_custom,
                      help="How likely injuries, rotation and price changes will upset plans for later weeks. "
                           "Higher = later weeks count less and a banked free transfer is worth more.")
    decay, ft_value = solver_tuning(ddp)
    c[1].caption(f"Later weeks count {', '.join(f'{100 * decay ** i:.0f}%' for i in range(1, min(4, n_plan)))}"
                 f"{'…' if n_plan > 4 else ''} · a banked free transfer at the end is worth {ft_value:.1f} pts")

    st.markdown("**Chips**")
    c = st.columns(4)
    chips = {}
    for col_, (k, name) in zip(c, (("wc", "Wildcard"), ("fh", "Free Hit"), ("bb", "Bench Boost"),
                                   ("tc", "Triple Captain"))):
        chips[k] = col_.selectbox(name, [None] + plan_gws, format_func=lambda g: "not used" if g is None else f"GW{g}",
                                  key=f"chip_{k}")
    if scratch:
        chips["wc"] = None
    if not scratch and len(my_squad) == 15:
        c = st.columns([1.4, 4], vertical_alignment="center")
        if c[0].button("Suggest chip weeks", key="btn_chips", use_container_width=True,
                       help="Checks every gameweek of the plan for Bench Boost, Triple Captain and Free Hit."):
            with st.spinner("Checking each gameweek for chips (Free Hit needs a quick solve per week)…"):
                ss["chip_sugg"] = suggest_chips(plan_gws)
        sug = ss.get("chip_sugg")
        if sug:
            c[1].html('<div class="fp-hint">' + " · ".join(
                f"<b>{html.escape(s['chip'])}</b> GW{s['gw']} (+{s['gain']:.1f} pts)" for s in sug if s["gw"])
                      + (" · " + " · ".join(html.escape(s["note"]) for s in sug if s.get("note")) if any(
                          s.get("note") for s in sug) else "") + "</div>")
            if c[0].button("Use these weeks", key="btn_chips_apply", use_container_width=True,
                           on_click=cb_apply_chips, args=(sug, plan_gws)):
                pass
    allow_hits = st.toggle("Allow −4 hits", bool(so.get("allow_hits", True)))
    with st.expander(f"Rules ({len(so.get('rules', []))})", key="exp_rules"):
        render_rules(so)

    if not scratch:
        with st.expander("Squad and selling prices (edit if you've already made transfers this week)", key="exp_squad"):
            opts = sorted(P.index, key=lambda p: (model.POS_LIST.index(P.at[p, "pos"]), P.at[p, "name"]))
            sq_key = f"sq_{tid}_{core['next_gw']}_{ss.ver}"

            def cb_squad():
                # Saved only when you change it yourself, and only for this deadline.
                sel = list(ss[sq_key])
                if set(sel) == set(fpl_ids):
                    edit_ov(lambda o: [o["solver"].pop(k, None) for k in SQ_KEYS])
                else:
                    edit_ov(lambda o: o["solver"].update(squad=sel, squad_for=tid, squad_gw=core["next_gw"]))

            squad = st.multiselect(
                f"Squad (15). The FPL API only shows transfers after the deadline, so add pending ones here "
                f"(used until the GW{core['next_gw']} deadline).",
                opts, default=my_squad, format_func=label, key=sq_key, on_change=cb_squad)
            if _saved_sq and st.button("Reset squad to FPL"):
                edit_ov(lambda o: [o["solver"].pop(k, None) for k in SQ_KEYS])
                ss.ver += 1
                st.rerun()
            est = {x["pid"]: x for x in entry["squad"]}
            sell_ov = so.get("sell", {})
            sdf = pd.DataFrame({
                "Player": [P.at[p, "name"] for p in squad], "Pos": [P.at[p, "pos"] for p in squad],
                "Price": [P.at[p, "price"] for p in squad],
                "Bought (est.)": [est[p]["buy_price"] if p in est else P.at[p, "price"] for p in squad],
                "Sell": [float(sell_ov.get(str(p), est[p]["sell_price"] if p in est else P.at[p, "price"]))
                         for p in squad],
            }, index=squad)
            with st.form("sell_form"):
                sed = st.data_editor(sdf, key=f"sell_{ss.ver}", hide_index=True, use_container_width=True,
                                     disabled=["Player", "Pos", "Price", "Bought (est.)"],
                                     column_config={c_: NUM(c_, format="£%.1f", step=0.1)
                                                    for c_ in ("Price", "Bought (est.)", "Sell")})
                if st.form_submit_button("Save selling prices"):
                    for p, row in sed.iterrows():
                        dflt = est[p]["sell_price"] if p in est else P.at[p, "price"]
                        if abs(row["Sell"] - dflt) > 1e-9:
                            sell_ov[str(p)] = float(row["Sell"])
                        else:
                            sell_ov.pop(str(p), None)
                    so["sell"] = sell_ov
                    save_and_rerun(ov)
            sell = dict(zip(sdf.index, sdf["Sell"]))

    with st.expander("More options", key="exp_more"):
        c = st.columns(4)
        bench_w = c[0].slider("Bench weight", 0.0, 0.5, float(so.get("bench_w", 0.15)), 0.01,
                              help="How much bench points count (they only score if a starter misses out).")
        max_tr = c[2].slider("Max transfers per GW (0 = no limit)", 0, 15, int(so.get("max_tr", 0)))
        time_limit = c[3].slider("Solver time limit (s)", 5, 300, int(so.get("time_limit", 60)), 5)
        c = st.columns(2)
        all_opts = xp.sum(axis=1).sort_values(ascending=False).index
        locks = c[0].multiselect("Always keep / buy", all_opts,
                                 default=[p for p in so.get("locks", []) if p in P.index], format_func=label)
        bans = c[1].multiselect("Never buy", all_opts, default=[p for p in so.get("bans", []) if p in P.index],
                                format_func=label)
        wk = [(int(g), "lock", p) for g, v in so.get("lock_gw", {}).items() for p in v] + \
             [(int(g), "ban", p) for g, v in so.get("ban_gw", {}).items() for p in v]
        wk = [x for x in sorted(wk) if x[0] in gws and x[2] in P.index]
        if wk:
            st.html('<div class="fp-hint">Per-gameweek picks from the pitch: ' + " · ".join(
                f"GW{g} {'lock' if k == 'lock' else 'ban'} <b>{html.escape(P.at[p, 'name'])}</b>" for g, k, p in wk)
                    + "</div>")
            if st.button("Clear per-gameweek locks and bans", key="btn_clear_wk"):
                edit_ov(lambda o: [o["solver"].pop(x, None) for x in ("lock_gw", "ban_gw")])
                st.rerun()

    if st.button("Find the best plan", type="primary", use_container_width=True, key="btn_solve"):
        edit_ov(lambda o: o["solver"].update(bench_w=bench_w, allow_hits=allow_hits, risk=float(risk), ddp=int(ddp),
                                             max_tr=max_tr, time_limit=time_limit, locks=locks, bans=bans))
        err = None
        if not scratch:
            counts = P.loc[squad, "pos"].value_counts().to_dict()
            if len(squad) != 15 or any(counts.get(k, 0) != v for k, v in optimizer.POS_COUNT.items()):
                err = "Your squad needs exactly 15 players: 2 GKP, 5 DEF, 5 MID, 3 FWD."
            elif P.loc[squad, "team"].value_counts().max() > 3:
                err = "Your squad has more than 3 players from one club."
        if err:
            st.error(err)
        else:
            with st.spinner("Solving…"):
                res = optimizer.solve(xp[plan_gws], P, squad=None if scratch else squad, sell_prices=sell, bank=bank,
                                      ft=ft, decay=decay, bench_weight=bench_w, allow_hits=allow_hits,
                                      max_transfers=max_tr or None, ft_value=ft_value, locks=locks, bans=bans,
                                      chips=chips, time_limit=time_limit,
                                      lock_gw={g: v for g, v in so.get("lock_gw", {}).items() if int(g) in plan_gws},
                                      ban_gw={g: v for g, v in so.get("ban_gw", {}).items() if int(g) in plan_gws},
                                      risk=float(risk), sigma=points_sigma()[plan_gws] if risk else None,
                                      rules=so.get("rules", []))
            ss.plan = res
            ss.plan_xp = xp[plan_gws].copy()
            if res["plan"]:
                ss["lu_src"] = "Solver plan"

    res = ss.get("plan")
    if res:
        if not res["plan"]:
            st.error(f"No valid plan found (solver status: {res['status']}). Try loosening locks, bans or limits.")
            return
        nm = lambda p: P.at[p, "name"]
        steps = [{**g, "out": [nm(p) for p in g["out"]], "in": [nm(p) for p in g["in"]], "captain": nm(g["captain"])}
                 for g in res["plan"]]
        st.html(f'<div class="fp-total">Plan total: <b>{sum(g["xpts"] for g in res["plan"]):.1f} xPts</b> over '
                f'{len(steps)} gameweeks · open <b>Lineup</b> to see each week on the pitch</div>')
        st.html(ui.plan_cards(steps))
        st.html(ui.heading("projections", "Plan report"))
        render_plan_report(solver_plan_steps(res), "solver", my_squad if not res["plan"][0].get("chip") == "New squad" else None)


with t_solve:
    render_solver()


# --------------------------------------------------------------------------- lineup (rendered last so it sees a fresh plan)
def pitch_card(p, gw, X, cap=None, vice=None, new=()):
    r = P.loc[p]
    d = slots[(slots.pid == p) & (slots.gw == gw)]
    ch = r.chance
    return {"name": r["name"], "full": r.full_name, "team": r.team_short, "team_id": int(r.team), "pos": r.pos,
            "opp": opp(r.team, gw), "xpts": float(X.at[p, gw]), "xmins": float(d.xmins.sum()),
            "captain": p == cap, "vice": p == vice, "new": p in new, "status": r.status,
            "chance": None if pd.isna(ch) else int(ch), "news": r.news}


def editor_event(ev, gw, ds):
    """Apply one action from the interactive pitch (captain, lock, transfer, substitution, minutes...)."""
    err = []
    if ev.get("t") == "mins":
        pid, v = int(ev["pid"]), float(ev["v"])

        def f(o):
            mins = o["player"].setdefault(str(pid), {}).setdefault("mins", {})
            if abs(v - float(D.at[pid, f"mins_{gw}"])) < 0.5:
                mins.pop(str(gw), None)
            else:
                mins[str(gw)] = v
        edit_ov(f)
        return None

    def f(o):
        err.append(draft.apply(o, ev, tid, gws[0], gws, ds, P["pos"], P["price"], P["team"]))
    try:
        edit_ov(f)
    except Exception as e:  # noqa: BLE001 - never let one bad action break the page
        print("pitch editor error:", repr(e), ev, flush=True)
        return "Couldn't apply that change. Try again, or reset this gameweek."
    return err[0] if err else None


def render_team_editor(gw, ds, o):
    s = ds[gw]
    sol = o["solver"]
    locks = set(sol.get("lock_gw", {}).get(str(gw), []))
    bans = set(sol.get("ban_gw", {}).get(str(gw), []))
    new = set(s["squad"]) - set(my_squad)
    card = lambda p: {**pitch_card(p, gw, xp, s["cap"], s["vice"], new), "pid": int(p),
                      "lock": p in locks, "ban": p in bans}
    rows = [[card(p) for p in sorted([q for q in s["xi"] if P.at[q, "pos"] == ps], key=lambda q: -xp.at[q, gw])]
            for ps in model.POS_LIST]
    nm = lambda p: P.at[p, "name"]
    header = {"gw": gw, "ft": s["ft"], "itb": s["bank"], "xpts": s["xpts"], "hits": s["hits"],
              "out": [nm(o) for o, _ in s["tr"]], "in": [nm(i) for _, i in s["tr"]]}
    mult = {p: 1 for p in s["xi"]} | {s["cap"]: 2}
    sims = sim.simulate(slots, P["pos"], core["scoring"], mult, gw) - 4 * s["hits"]
    parts = pitch.render(rows, [card(p) for p in s["bench"]], header, sims, pal=PAL, parts=True)

    k = gws.index(gw)
    tot = xp[gws[k:]].sum(axis=1)
    cands = {ps: [int(p) for p in tot[P["pos"] == ps].sort_values(ascending=False).index[:n]]
             for ps, n in (("GKP", 30), ("DEF", 90), ("MID", 110), ("FWD", 50))}
    ids = set(s["squad"]) | {p for v in cands.values() for p in v}
    mins_gw = slots[slots.gw == gw].groupby("pid").xmins.sum()
    players = {str(int(p)): {"n": P.at[p, "name"], "f": P.at[p, "full_name"], "t": P.at[p, "team_short"],
                             "tid": int(P.at[p, "team"]), "p": P.at[p, "pos"], "c": float(P.at[p, "price"]),
                             "s": float(s["sell"][p]) if p in s["squad"] and p in s["sell"] else
                             (float(P.at[p, "price"]) if p in s["squad"] else None),
                             "x": [round(float(xp.at[p, g]), 3) for g in gws], "m": float(mins_gw.get(p, 0.0))}
               for p in ids}
    data = {"gw": gw, "gws": gws, "k": k, "bank": float(s["bank"]), "squad": [int(p) for p in s["squad"]],
            "xi": [int(p) for p in s["xi"]], "cap": int(s["cap"]), "vice": int(s["vice"]),
            "lock": [int(p) for p in locks], "ban": [int(p) for p in bans],
            "new_here": [int(i) for _, i in s["tr"]], "clubs": {str(int(t)): int(n) for t, n in s["clubs"].items()},
            "players": players, "cands": cands}
    PITCH_EDITOR(css=parts["css"], body=parts["body"], height=parts["height"], data=data, pal=PAL,
                 key="pitch_editor", default=None)  # actions are applied at the top of render_lineup
    if ss.get("pe_err"):
        st.toast(ss.pop("pe_err"))

    G = draft.gw_data(o.get("draft"), tid, gws[0])
    changed = [g for g in gws if str(g) in G]
    c = st.columns([4.4, 1.3, 1.3, 1.3], vertical_alignment="center")
    c[0].html('<div class="fp-hint">Click a player for captain, lock / ban and transfers (with the points '
              'difference for every week). Drag a player onto another, or use <b>SUB</b>, to make a substitution. '
              'Lock / ban are used by the Solver for that gameweek.</div>')
    if c[1].button("Share", type="primary", use_container_width=True, key="btn_share",
                   help="A picture of this gameweek's team and your planned transfers, and a link that opens it"):
        xi_, bench_ = [int(p) for p in s["xi"]], [int(p) for p in s["bench"]]
        trs = [[int(g), int(a), int(b)] for g in gws for a, b in ds[g]["tr"]]
        plan = {"n": entry["team_name"] if entry else "", "g": int(gw), "xi": xi_, "b": bench_,
                "c": int(s["cap"]), "vc": int(s["vice"]), "x": {str(p): round(float(xp.at[p, gw]), 1) for p in xi_ + bench_},
                "t": round(float(s["xpts"]), 1), "h": int(s["hits"]), "tr": trs, "in": [int(p) for p in new]}
        share_dialog(share.decode(share.encode(plan), set(int(p) for p in P.index)),
                     share_info(core, xi_ + bench_ + [p for t in trs for p in t[1:]], gw))
    if c[2].button(f"Reset GW{gw}", use_container_width=True, disabled=str(gw) not in G, key="btn_reset_draftgw"):
        editor_event({"t": "reset_gw", "gw": gw}, gw, ds)
        rerun_fragment()
    if c[3].button("Reset all", use_container_width=True, disabled=not changed, key="btn_reset_draft"):
        editor_event({"t": "reset_all", "gw": gw}, gw, ds)
        rerun_fragment()
    lines = []
    for g in gws:
        sg = ds[g]
        if sg["tr"]:
            moves = ", ".join(f"{nm(o)} → {nm(i)}" for o, i in sg["tr"])
            hit = f" · <span style='color:var(--fp-neg)'>−{4 * sg['hits']}</span>" if sg["hits"] else ""
            lines.append(f"<b>GW{g}</b> {html.escape(moves)}{hit}")
    if lines:
        st.html('<div class="fp-hint">Planned transfers: ' + " &nbsp;·&nbsp; ".join(lines) + "</div>")
    if st.toggle("Plan report for this team: swing, health, robustness, points DNA, fixtures", key="tg_report",
                 help="Calculated only while switched on, so the pitch stays fast"):
        render_plan_report(draft_plan_steps(ds), "team", my_squad)


@st.fragment
def render_lineup():
    """Its own fragment: actions on the pitch rerun only this tab, not the whole page."""
    # Apply a pitch action first, so this run already draws the result (one server pass per action).
    ev = ss.get("pitch_editor")
    if isinstance(ev, dict) and ev.get("n") and ev.get("n") != ss.get("pe_n"):
        ss["pe_n"] = ev["n"]
        err = editor_event(ev, int(ev.get("gw", gws[0])), compute_dstate(store.load()))
        if err:
            ss["pe_err"] = err
        if ev.get("t") == "mins":
            st.rerun()  # minutes change the projections: the whole page has to update
    o = store.load()
    ds = compute_dstate(o)
    plan = ss.get("plan")
    has_plan = bool(plan and plan.get("plan"))
    srcs = (["My team"] if ds else []) + (["Solver plan"] if has_plan else [])
    if not srcs:
        if entry_err:
            st.warning(f"Couldn't load team {tid}: {entry_err}")
        st.info("Add your FPL team ID with **Team** at the top, or run the Solver, to see a line-up on the pitch.")
        return
    if ss.get("lu_src") not in srcs:
        ss["lu_src"] = srcs[0]
    c = st.columns([2, 5])
    src = c[0].segmented_control("Show", srcs, key="lu_src") or srcs[0]
    if src == "My team":
        if _saved_sq and set(_saved_sq) != set(fpl_ids):
            outs = ", ".join(P.at[p, "name"] for p in fpl_ids if p not in _saved_sq)
            ins = ", ".join(P.at[p, "name"] for p in _saved_sq if p not in fpl_ids)
            nc = st.columns([5, 1.4], vertical_alignment="center")
            nc[0].html(f'<div class="fp-hint">Starting from the squad you edited in <b>Solver</b>, not your FPL team: '
                      f'{html.escape(outs)} → {html.escape(ins)}</div>')
            if nc[1].button("Use FPL squad", key="btn_lu_fpl_squad", use_container_width=True):
                edit_ov(lambda o: [o["solver"].pop(k, None) for k in SQ_KEYS])
                ss.ver += 1
                st.rerun(scope="app")
        gw = c[1].segmented_control("Gameweek", gws, default=gws[0], format_func=lambda g: f"GW{g}",
                                    key="lu_gw_team") or gws[0]
        render_team_editor(gw, ds, o)
        return
    steps = {g["gw"]: g for g in plan["plan"]} if src == "Solver plan" else None
    X = ss.plan_xp if steps else xp
    gopts = list(steps) if steps else gws
    gw = c[1].segmented_control("Gameweek", gopts, default=gopts[0], format_func=lambda g: f"GW{g}",
                                key=f"lu_gw_{src}") or gopts[0]
    nm = lambda p: P.at[p, "name"]

    hits, header = 0, {"gw": gw}
    if steps:
        g = steps[gw]
        xi, bench, cap, vice = g["lineup"], g["bench"], g["captain"], g["vice"]
        chip, new, hits = g["chip"], set(g["in"]), g["hits"]
        header.update(ft=g["ft"], itb=g["itb"], chip=chip, out=[nm(p) for p in g["out"]],
                      hits=hits, show_no_transfers=True, **{"in": [nm(p) for p in g["in"]]})
    else:
        xi, bench = optimizer.best_xi(my_squad, X[gw], P["pos"])
        ranked = sorted(xi, key=lambda p: -X.at[p, gw])
        cap, vice, chip, new = ranked[0], ranked[1], None, set()
        header.update(ft=entry["ft"] if (entry and gw == gws[0]) else None,
                      itb=float(entry["bank"]) if entry else None)
    tc, bb = chip == "Triple Captain", chip == "Bench Boost"
    header["bb"] = bb
    card = lambda p: pitch_card(p, gw, X, cap, vice, new)
    rows = [[card(p) for p in sorted([q for q in xi if P.at[q, "pos"] == ps], key=lambda q: -X.at[q, gw])]
            for ps in model.POS_LIST]
    mult = {p: 1 for p in xi} | {cap: 3 if tc else 2}
    if bb:
        mult |= {p: 1 for p in bench}
    header["xpts"] = sum(X.at[p, gw] * m for p, m in mult.items()) - 4 * hits
    sims = sim.simulate(slots, P["pos"], core["scoring"], mult, gw) - 4 * hits
    doc, height = pitch.render(rows, [card(p) for p in bench], header, sims, pal=PAL)
    components.html(doc, height=height, scrolling=False)
    if not steps:
        st.caption("Best XI and captain picked automatically from your squad each gameweek (no transfers). "
                   "Run the Solver to see a plan with transfers.")


with t_lineup:
    render_lineup()


# --------------------------------------------------------------------------- leagues (rival analysis)
@st.cache_data(ttl=600, show_spinner=False)
def load_league(league_id, page, token):
    return data.league_standings(league_id, page)


def load_league_teams(entry_ids):
    """Rivals' teams, kept in this browser session for 30 minutes (with a progress bar on the first load)."""
    cache = ss.setdefault("lg_teams", {})
    key = (entry_ids, ss.token, core["current_gw"])  # a new gameweek means new picks
    hit = cache.get(key)
    if hit and time.time() - hit[2] < (120 if hit[1] else 1800):  # some teams missing: try again soon
        return hit[0], hit[1]
    bar = st.progress(0.0, text=f"Loading {len(entry_ids)} teams from FPL…")
    teams, errs = data.load_rivals(list(entry_ids), core, workers=8,
                                   progress=lambda i, n: bar.progress(i / n, text=f"Loading teams from FPL… {i}/{n}"))
    bar.empty()
    cache[key] = (teams, errs, time.time())
    return teams, errs


@st.cache_data(max_entries=8, show_spinner=False)
def league_analysis(ov_json, s_json, token, rows_json, teams_json, squad_t, me, mode, plan_json="{}", stamp=None):
    core_, _, _ = load(token)
    R_ = run_model(ov_json, s_json, token, stamp)
    teams = {int(k): v for k, v in json.loads(teams_json).items()}
    plan = {int(g): v for g, v in json.loads(plan_json).items()}
    teams[me] = {**teams.get(me, {}), "squad": list(squad_t)}  # your squad after this week's planned transfers
    return rivals.analyse(teams, json.loads(rows_json), me, R_["xp"], core_["players"].set_index("id")["pos"],
                          R_["slots"], core_["scoring"], mode, my_plan=plan)


def mult_label(m, owned=False):
    return {2: "Captain", 3: "Triple C", 1: "Starting"}.get(m, "Bench" if owned else "—")


# --------------------------------------------------------------------------- live mini-league
def live_now():
    """The current gameweek's live state, or None before the season's first deadline (or when FPL doesn't answer)."""
    if not core["current_gw"]:
        return None
    try:
        return live.load(core)
    except Exception as e:  # noqa: BLE001
        print("live:", e, flush=True)
        return None


def live_every(s):
    """Seconds between automatic updates: every minute around matches, rarely between match days, never once final."""
    if s["final"]:
        return None
    now = datetime.now(timezone.utc)
    soon = any(g["state"] == "to_play" and g["kickoff"]
               and datetime.fromisoformat(g["kickoff"].replace("Z", "+00:00")) - now < timedelta(minutes=30)
               for g in s["games"])
    return 60 if s["in_play"] or soon else 600


def render_live_league(rows, teams, lid, whole):
    first = live_now()
    if not first:
        st.info("FPL's live data isn't available right now. Try again in a few minutes.")
        return
    every = live_every(first)
    names = {r["entry"]: r for r in rows}
    POS = P["pos"].to_dict()
    who = lambda p: P.at[p, "name"] if p in P.index else "?"  # noqa: E731
    count = lambda ps: ", ".join(who(p) for p in ps) if len(ps) <= 3 else f"{len(ps)} players"  # noqa: E731

    @st.fragment(run_every=every)
    def board():
        """Its own fragment: during matches only this part updates by itself."""
        s = live_now() or first
        if live_every(s) != every or (every and time.time() - (STAMP or 0) > 1860):
            st.rerun(scope="app")  # matches started or ended, or the player data is due for a reload
        L = live.league(teams, tid, s, POS)
        tb, sc, gw, pl = L["table"], L["scores"], s["gw"], s["players"]
        if tid not in tb.index:
            st.info("Your team has no picks for this gameweek yet.")
            return

        note = {"to_play": lambda g: local_time(g["kickoff"]).strftime("%a %H:%M") if g["kickoff"] else "TBC",
                "playing": lambda g: f"{g['minutes']}'", "done": lambda g: "FT"}
        order = {"playing": 0, "to_play": 1, "done": 2}
        st.html(ui.games([
            (f"{TS[g['home']]} " + ("v" if g["state"] == "to_play" else f"{g['hg'] or 0}–{g['ag'] or 0}")
             + f" {TS[g['away']]}", note[g["state"]](g), g["state"] == "playing")
            for g in sorted(s["games"], key=lambda g: order[g["state"]])]))

        me, mine = tb.loc[tid], sc[tid]
        others = tb.drop(index=tid)
        moved = int(me["rank_before"] - me["rank"])
        stats = [("Your live rank" if whole else "Your place here",
                  f"#{me['rank']}" + (f" ▲{moved}" if moved > 0 else f" ▼{-moved}" if moved < 0 else ""), True),
                 (f"Your GW{gw}", f"{mine['net']}" + (f" (−{mine['hits']} hit)" if mine["hits"] else ""), False)]
        if len(others):
            stats.append(("Rivals' average", f"{others['gw'].mean():.1f}", False))
            lead = int(others["total"].max())
            stats.append(("Lead over the next" if me["total"] >= lead else "Gap to the top",
                          f"{int(me['total']) - lead:+d}", False))
        if mine["playing"] or mine["to_play"]:
            stats.append(("Still to come", f"{len(mine['playing']) + len(mine['to_play'])} players", False))
        stats.append(("Points on your bench", f"{mine['bench_pts']}", False))
        st.html(ui.stat_strip(stats))

        upd = datetime.now(VTZ).strftime("%H:%M")
        sub = "final" if s["final"] else f"updated {upd}" + (" · updates every minute" if every == 60 else "")
        st.html(ui.heading("table", f"GW{gw} {'result' if s['final'] else 'live table'}",
                           f"{sub} · click a team to see its players"))

        def cap_txt(r):
            c = r["captain"]
            if c is None:
                return "—"
            x = pl.get(c, live.NOBODY)
            swap = " (vice)" if c != r["picked_captain"] else ""
            return f"{who(c)}{swap} " + ("to play" if x["state"] == "to_play" else str(x["pts"] * r["mult"].get(c, 0)))

        recs = []
        for e, t in tb.iterrows():
            r, d = sc[e], int(t["rank_before"] - t["rank"])
            recs.append({"entry": e, "Rank": f"{int(t['rank'])} " + (f"▲{d}" if d > 0 else f"▼{-d}" if d < 0 else "·"),
                         "Team": names[e]["team"], f"GW{gw}": int(t["gw"]), "Total": int(t["total"]),  # points fit on a phone
                         "Gap": int(t["total"] - me["total"]), "Manager": names[e]["manager"], "Captain": cap_txt(r),
                         "Playing now": count(r["playing"]) or "—", "To play": count(r["to_play"]) or "—",
                         "Chip": rivals.CHIP_ICON.get(r["chip"], "—"), "Hit": -r["hits"] if r["hits"] else np.nan,
                         "Auto-subs": ", ".join(f"{who(a)} → {who(b)}" for a, b in r["subs"]) or "—",
                         "On bench": r["bench_pts"]})
        df = pd.DataFrame(recs).set_index("entry")
        if s["final"] or s["phase"] == "done":
            df = df.drop(columns=["Playing now", "To play"])
        lo_g, hi_g = df[f"GW{gw}"].min(), df[f"GW{gw}"].max()
        sty = (df.style
               .apply(lambda r: [f"background-color: rgba({PAL['acc_rgb']},.15); font-weight: 700" if r.name == tid
                                 else "" for _ in r], axis=1)
               .map(lambda v: heat(v, lo_g, hi_g), subset=[f"GW{gw}"])
               .format({"Gap": "{:+d}", "Hit": "{:.0f}"}, na_rep="—"))
        picked = st.dataframe(
            sty, hide_index=True, use_container_width=True, height=min(38 + 35 * len(df), 740), placeholder="—",
            key=f"lg_live_{lid}_{ss.get('lg_live_n', 0)}", on_select="rerun", selection_mode="single-cell",
            column_config={
                "Rank": st.column_config.Column(help=("Live league rank" if whole else "Place among the managers shown")
                                                + ", and places moved since the gameweek began"),
                f"GW{gw}": st.column_config.Column(help="Points this gameweek after hits, bonus included"),
                "Total": st.column_config.Column(help="Season total including this gameweek so far"),
                "Gap": st.column_config.Column(help="Their total minus yours"),
                "Captain": st.column_config.Column(help="The captain's points, already doubled (or tripled)"),
                "Auto-subs": st.column_config.Column(help="Starters who can't play any more, replaced by FPL's rules"),
                "On bench": st.column_config.Column(help="Points left on the bench"),
            })
        if not s["final"]:
            st.html('<div class="fp-hint">Bonus points are provisional until FPL confirms them, and count here from '
                    f'minute {live.BONUS_FROM}. Automatic substitutions and the vice-captain come in as soon as a '
                    "player's match is over without him playing.</div>")
        st.html(ui.chip_legend())

        def close():
            ss["lg_live_n"] = ss.get("lg_live_n", 0) + 1  # a new table key clears the clicked cell

        cells = picked.selection.cells if picked else []
        if cells and cells[0][0] < len(df):
            e = df.index[cells[0][0]]
            r, t = sc[e], tb.loc[e]

            @st.dialog(f"{names[e]['team']} · {names[e]['manager']}", width="medium", on_dismiss=close)
            def live_team():
                st.html(ui.stat_strip([
                    ("Live rank" if whole else "Place here", f"#{int(t['rank'])}", False),
                    ("Total", f"{int(t['total']):,}", False), (f"GW{gw}", str(int(t["gw"])), True),
                    ("Hits", f"−{r['hits']}" if r["hits"] else "—", False),
                    ("Chip", rivals.CHIP_NAME.get(r["chip"], "—"), False),
                    ("On bench", str(r["bench_pts"]), False)]))
                came_in = {b for _, b in r["subs"]}

                def card(p):
                    q, x = P.loc[p], pl.get(p, live.NOBODY)
                    val = x["pts"] * r["mult"].get(p, 1)
                    return {"name": q["name"], "full": q.full_name, "team": q.team_short, "team_id": int(q.team),
                            "pos": q.pos, "opp": fixture_label(core, q.team, gw) or "no match", "xpts": val,
                            "txt": "–" if x["state"] == "to_play" else str(val), "xmins": x["mins"],
                            "captain": p == r["captain"], "vice": p == r["vice"] and p != r["captain"],
                            "new": p in came_in}
                rows_p = [[card(p) for p in r["xi"] if POS.get(p) == ps] for ps in model.POS_LIST]
                doc, height = pitch.render(rows_p, [card(p) for p in r["bench"] if p in P.index],
                                           {"gw": gw, "title": f"GW{gw}", "xpts": r["net"], "pts_txt": str(r["net"]),
                                            "pts_label": "Points", "chip": rivals.CHIP_NAME.get(r["chip"]),
                                            "bb": r["chip"] == "bboost"}, None, pal=PAL)
                components.html(doc, height=height, scrolling=False)
                if r["subs"]:
                    st.caption("Automatic substitutions: " + ", ".join(f"{who(a)} → {who(b)}" for a, b in r["subs"]))

            live_team()

        if L["n_rivals"]:
            st.html(ui.heading("target", "What moved you", "against the average rival"))
            st.html('<div class="fp-hint"><b>Swing</b> = (your multiplier − League EO) × points. League EO is the share '
                    'of rivals with the player in their team, with captains counted twice.</div>')
            sw = L["swing"].join(P[["name", "team_short"]], how="inner")
            sw["who"] = [mult_label(m, p in mine["bench"]) for p, m in sw["you"].items()]

            def table(d):
                st.dataframe(pd.DataFrame({"Player": d["name"], "Team": d["team_short"], "Pts": d["pts"], "You": d["who"],
                                           "League EO": d["eo"], "Swing": d["swing"]}),
                             hide_index=True, use_container_width=True, column_config={
                                 "League EO": NUM(format="%.0f%%"), "Swing": NUM(format="%+.1f")})
            c1, c2 = st.columns(2, gap="large")
            with c1:
                st.html(ui.label("gem", "Helped you"))
                table(sw[sw.swing > 0.05].sort_values("swing", ascending=False).head(8))
            with c2:
                st.html(ui.label("alert", "Hurt you"))
                table(sw[sw.swing < -0.05].sort_values("swing").head(8))

    board()


def render_leagues():
    if not tid:
        st.info("Add your FPL team ID with **Team** at the top to see your leagues.")
        return
    if len(my_squad) != 15:
        st.warning(f"Couldn't load your squad{': ' + entry_err if entry_err else ''}.")
        return
    try:
        lgs = data.entry_leagues(tid)
    except Exception as e:  # noqa: BLE001
        st.warning(f"Couldn't load your leagues: {e}")
        return
    if not lgs:
        st.info("You aren't in any classic leagues yet.")
        return
    byid = {lg["id"]: lg for lg in lgs}
    lo = ov["leagues"]
    # Your row follows your plan on the Lineup pitch: its transfers, line-up, captain and hits, week by week.
    plan_me = {str(g): {"squad": [int(p) for p in DSTATE[g]["squad"]], "xi": [int(p) for p in DSTATE[g]["xi"]],
                        "bench": [int(p) for p in DSTATE[g]["bench"]], "cap": int(DSTATE[g]["cap"]),
                        "vice": int(DSTATE[g]["vice"]), "hits": int(DSTATE[g]["hits"])}
               for g in gws} if DSTATE else {}
    my_now = plan_me[str(gws[0])]["squad"] if plan_me else [int(p) for p in my_squad]
    moves = [f"GW{g} " + ", ".join(f"{P.at[o, 'name']} → {P.at[i, 'name']}" for o, i in DSTATE[g]["tr"])
             for g in gws if DSTATE and DSTATE[g]["tr"]]
    hint = st.container()  # filled once it's known which view is shown
    lv = live_now()
    views = ([f"GW{lv['gw']} {'result' if lv['final'] else 'live'}"] if lv else []) + [f"GW{gws[0]} projections"]
    c = st.columns([3, 2.3, 2.3, 1.2], vertical_alignment="bottom")
    ids = list(byid)
    last = lo.get("last")
    lid = c[0].selectbox(
        "League", ids, index=ids.index(last) if last in ids else None, placeholder="Choose a league", key="lg_pick",
        format_func=lambda i: byid[i]["name"] + ("" if byid[i]["private"] else " · public")
                              + (f" · you're #{byid[i]['rank']:,}" if byid[i]["rank"] else ""))
    view = c[1].segmented_control(
        "Show", views, default=views[0] if lv and not lv["final"] else views[-1], required=True,
        key=f"lg_show_{views[0]}", help="Live: everyone's points right now, with bonus, automatic substitutions and "
                                        "captain changes worked out. Projections: next gameweek.")
    live_view = bool(lv) and view == views[0]
    if live_view:
        hint.html('<div class="fp-hint">Everyone\'s points this gameweek, worked out from the matches as they happen: '
                  'bonus, captains, chips, hits and automatic substitutions included.</div>')
    else:
        hint.html('<div class="fp-hint">Compare your team with everyone in a league. FPL only shows other managers\' teams '
                'as they were at the <b>last deadline</b>, so transfers they make this week aren\'t included yet. '
                'Your own row follows your plan on the <b>Lineup</b> pitch: transfers, line-up, captain and hits'
                + (" (" + html.escape(" · ".join(moves)) + ")" if moves else "") + '.</div>')
    modes = ["Best XI", "As last picked"]
    mode_lbl = lo.get("mode", "Best XI") if live_view else c[2].segmented_control(
        "Rivals' line-up next GW", modes, default=lo.get("mode", "Best XI"), key="lg_mode",
        help="Best XI: the model picks each rival's best line-up and captain from their squad. As last picked: "
             "the XI and captain they used last gameweek.") or "Best XI"
    if c[3].button("Refresh", use_container_width=True, help="Reload standings and teams from FPL", key="btn_lg_refresh"):
        if not WEB:  # on the shared site, cached FPL files refresh on their own timers
            data.clear_cache()
        load_league.clear()
        ss.pop("lg_teams", None)
        league_analysis.clear()
        st.rerun()
    if lid is not None and (lid != last or mode_lbl != lo.get("mode", "Best XI")):
        edit_ov(lambda o: o["leagues"].update(last=lid, mode=mode_lbl))
    if lid is None:
        return

    lg = byid[lid]
    my_rank = lg["rank"] or 1
    page = 1
    if my_rank > 50:
        view = st.segmented_control("Managers", ["Around me", "Top 50"], default="Around me", key=f"lg_view_{lid}",
                                    help="Big leagues are shown 50 managers at a time.") or "Around me"
        page = (my_rank - 1) // 50 + 1 if view == "Around me" else 1
    try:
        stg = load_league(lid, page, ss.token)
    except Exception as e:  # noqa: BLE001
        st.error(f"Couldn't load the league: {e}")
        return
    rows = [dict(r) for r in stg["rows"]]
    whole = page == 1 and not stg["has_next"]  # the full league is loaded, so projected ranks are real ranks
    if tid not in {r["entry"] for r in rows}:
        e = data.get(f"entry/{tid}/", ttl=300)
        rows.append({"entry": tid, "team": e.get("name", ""),
                     "manager": f"{e.get('player_first_name', '')} {e.get('player_last_name', '')}".strip(),
                     "rank": my_rank, "last_rank": lg.get("last_rank") or my_rank,
                     "gw_points": e.get("summary_event_points") or 0, "total": e.get("summary_overall_points") or 0})
    entry_ids = tuple(sorted(r["entry"] for r in rows))
    teams, errs = load_league_teams(entry_ids)
    if live_view:
        if errs:
            st.caption(f"Couldn't load {len(errs)} of the teams (new or deleted entries); they're left out.")
        render_live_league(rows, teams, lid, whole)
        return
    mode = "last" if mode_lbl == "As last picked" else "best"
    with st.spinner("Simulating the next gameweek…"):
        A = league_analysis(model_ov(ov), S_JSON, ss.token, json.dumps(rows, sort_keys=True),
                            json.dumps(teams, sort_keys=True), tuple(my_now), tid, mode,
                            json.dumps(plan_me, sort_keys=True), STAMP)
    tb, gw = A["table"], A["gw"]
    rows = sorted([r for r in rows if r["entry"] in tb.index], key=lambda r: r["rank"])
    rmap = {r["entry"]: r for r in rows}
    me = rmap[tid]
    others = [r for r in rows if r["entry"] != tid]

    # ---- summary
    stats = [("Your rank", f"#{me['rank']:,}", False)]
    if others:
        if me["rank"] == rows[0]["rank"]:
            stats.append(("Lead over 2nd" if page == 1 else f"Lead over #{others[0]['rank']:,}",
                          f"{me['total'] - others[0]['total']:+d}", False))
        else:
            stats.append(("Gap to 1st" if page == 1 else f"Gap to #{rows[0]['rank']:,}",
                          f"{me['total'] - rows[0]['total']:+d}", False))
        above = [r for r in others if r["rank"] < me["rank"]]
        if above:
            stats.append(("Gap to next above", f"{me['total'] - above[-1]['total']:+d}", False))
    stats.append((f"Your GW{gw} xPts", f"{tb.at[tid, 'xpts_next']:.1f}", True))
    if others:
        stats.append(("Rivals' average", f"{tb.drop(index=tid).xpts_next.mean():.1f}", False))
    if whole:
        stats.append((f"Proj. rank after GW{gw}", f"{tb.at[tid, 'proj_rank']:.1f}", False))
        stats.append((f"Top after GW{gw}", f"{100 * tb.at[tid, 'p_lead']:.0f}%", False))
    st.html(ui.stat_strip(stats))
    if errs:
        st.caption(f"Couldn't load {len(errs)} of the teams (new or deleted entries); they're left out.")

    # ---- standings with projections
    st.html(ui.heading("table", "Standings", f"with GW{gw} projections · click a team to see its line-up"))
    cur = core["current_gw"]
    recs = []
    for r in rows:
        e, t = r["entry"], teams.get(r["entry"], {})
        lr = r.get("last_rank") or r["rank"]
        is_me = e == tid
        recs.append({
            "entry": e,
            "Rank": f"{r['rank']} {'▲' if r['rank'] < lr else '▼' if r['rank'] > lr else '·'}",
            "Team": r["team"], "Manager": r["manager"],
            f"GW{cur}": r["gw_points"], "Total": r["total"], "Gap": r["total"] - me["total"],
            f"xPts GW{gw}": tb.at[e, "xpts_next"], f"xPts {len(gws)} GWs": tb.at[e, "xpts_h"],
            "Beats you": np.nan if is_me else 100 * tb.at[e, "p_beat_me"],
            "Proj. rank": tb.at[e, "proj_rank"] if whole else np.nan,
            "Top GW": 100 * tb.at[e, "p_top_gw"],
            "Captain": P.at[tb.at[e, "captain"], "name"],
            "Chips left": " ".join(rivals.CHIP_ICON[x] for x in t.get("chips_left", [])) or "—",
            "FT": entry["ft"] if is_me else t.get("ft"),
            "Bank": entry["bank"] if is_me else t.get("bank"),
            "Value": t.get("value"),
            "In common": np.nan if is_me else tb.at[e, "in_common"],
        })
    df = pd.DataFrame(recs).set_index("entry")
    xcol, hcol = f"xPts GW{gw}", f"xPts {len(gws)} GWs"
    lo_x, hi_x = df[xcol].min(), df[xcol].max()
    lo_h, hi_h = df[hcol].min(), df[hcol].max()
    sty = (df.style
           .apply(lambda r: [f"background-color: rgba({PAL['acc_rgb']},.15); font-weight: 700" if r.name == tid else ""
                             for _ in r], axis=1)
           .map(lambda v: heat(v, lo_x, hi_x), subset=[xcol])
           .map(lambda v: heat(v, lo_h, hi_h), subset=[hcol])
           .format({xcol: "{:.1f}", hcol: "{:.1f}", "Beats you": "{:.0f}%", "Proj. rank": "{:.1f}", "Top GW": "{:.0f}%",
                    "Gap": "{:+d}", "Bank": "£{:.1f}m", "Value": "£{:.1f}m", "FT": "{:.0f}", "In common": "{:.0f}"},
                   na_rep="—"))
    picked = st.dataframe(
        sty, hide_index=True, use_container_width=True, height=min(38 + 35 * len(df), 740), placeholder="—",
        key=f"lg_tbl_{lid}_{ss.get('lg_tbl_n', 0)}", on_select="rerun", selection_mode="single-cell", column_config={
        "Beats you": st.column_config.Column(help=f"Chance this manager outscores you in GW{gw} (simulated)"),
        "Proj. rank": st.column_config.Column(help=f"Average league rank after GW{gw} in the simulation"),
        "Top GW": st.column_config.Column(help=f"Chance of the highest GW{gw} score in this group"),
        "In common": st.column_config.Column(help="Players in both your squad and theirs"),
        "Captain": st.column_config.Column(help="The captain used in the projection"),
        "FT": st.column_config.Column(help="Free transfers, estimated from their transfer history"),
        hcol: st.column_config.Column(help="Sum over the planning horizon. Rivals: their current squad, no transfers. "
                                           "You: your plan on the Lineup pitch, after hits."),
    })
    st.html(ui.chip_legend())

    def team_pitch(e, compact=False):
        """A manager's projected line-up for next gameweek, on a pitch (compact: without the points spread)."""
        t, mine = teams.get(e, {}), e == tid
        xi, bench, cap, vice = A["lineups"][e]
        new = {i for _, i in DSTATE[gw]["tr"]} if mine and DSTATE and gw in DSTATE else set()
        card = lambda p: pitch_card(p, gw, xp, cap, vice, new)  # noqa: E731
        rows_p = [[card(p) for p in sorted([q for q in xi if P.at[q, "pos"] == ps], key=lambda q: -xp.at[q, gw])]
                  for ps in model.POS_LIST]
        bank = (DSTATE[gw]["bank"] if DSTATE and gw in DSTATE else entry["bank"]) if mine else t.get("bank")
        header = {"gw": gw, "title": f"{rmap[e]['team']} · GW{gw}", "ft": entry["ft"] if mine else t.get("ft"),
                  "itb": bank, "xpts": tb.at[e, "xpts_next"]}
        sims = None if compact else sim.simulate(slots, P["pos"], core["scoring"], rivals.mult_of(xi, cap), gw)
        doc, height = pitch.render(rows_p, [card(p) for p in bench], header, sims, pal=PAL)
        components.html(doc, height=height, scrolling=False)
        st.caption("Your plan from the Lineup pitch." if mine else f"Squad as of their GW{cur} deadline. Line-up: "
                   + ("the model's best XI and captain." if mode == "best" else "as they picked it last gameweek."))

    def cb_close_team():
        ss["lg_tbl_n"] = ss.get("lg_tbl_n", 0) + 1  # a new table key clears the clicked cell

    cells = picked.selection.cells if picked else []
    if cells:
        e = df.index[cells[0][0]]
        r = rmap[e]

        @st.dialog(f"{r['team']} · {r['manager']}", width="medium", on_dismiss=cb_close_team)
        def team_view():
            t = teams.get(e, {})
            st.html(ui.stat_strip([
                ("Rank", f"#{r['rank']:,}", False), ("Total", f"{r['total']:,}", False),
                (f"GW{cur}", f"{r['gw_points']}", False), (f"GW{gw} xPts", f"{tb.at[e, 'xpts_next']:.1f}", True),
                ("Beats you" if e != tid else "Top GW",
                 f"{100 * (tb.at[e, 'p_beat_me'] if e != tid else tb.at[e, 'p_top_gw']):.0f}%", False),
                ("Chips left", " ".join(rivals.CHIP_ICON[x] for x in t.get("chips_left", [])) or "—", False)]))
            team_pitch(e, compact=True)

        team_view()

    # ---- ownership, threats and differentials
    st.html(ui.heading("target", f"Who can hurt you in GW{gw}"))
    st.html('<div class="fp-hint"><b>League EO</b> = share of your rivals starting a player, plus captaincy (a '
            'captain counts twice). <b>Swing</b> = (your multiplier − league EO) × xPts: the points you\'re '
            'expected to gain (+) or lose (−) against the average rival because of that player.</div>')
    eo = A["eo"].join(P[["name", "team_short", "pos", "price"]])
    eo["You"] = [mult_label(m, o) for m, o in zip(eo["you"], eo["you_own"])]

    def eo_table(d, height=None):
        out = pd.DataFrame({"Player": d["name"], "Team": d["team_short"], "Pos": d["pos"], "xPts": d["xpts"],
                            "League EO": d["eo"], "Owned": d["owned"], "You": d["You"], "Swing": d["swing"]})
        st.dataframe(out, hide_index=True, use_container_width=True, height=height or "auto", column_config={
            "xPts": NUM(format="%.1f"), "League EO": NUM(format="%.0f%%"), "Owned": NUM(format="%.0f%%"),
            "Swing": NUM(format="%+.1f")})
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.html(ui.label("alert", "Threats", "popular with rivals, missing or benched in your team"))
        eo_table(eo[eo.swing < -0.05].sort_values("swing").head(8))
    with c2:
        st.html(ui.label("gem", "Your edges", "players that set you apart"))
        eo_table(eo[eo.swing > 0.05].sort_values("swing", ascending=False).head(8))
    with st.expander(f"All {len(eo)} players owned in this league", key="exp_eo"):
        eo_table(eo.sort_values(["eo", "xpts"], ascending=False), height=480)

    # ---- head to head
    if not others:
        return
    st.html(ui.heading("versus", "Head to head"))
    oids = [r["entry"] for r in others]
    above = [r["entry"] for r in others if r["rank"] < me["rank"]]
    dflt = above[-1] if above else oids[0]
    rv = st.selectbox("Rival", oids, index=oids.index(dflt), key=f"lg_rv_{lid}",
                      format_func=lambda e: f"#{rmap[e]['rank']} {rmap[e]['team']} · {rmap[e]['manager']}")
    my_lu, rv_lu = A["lineups"][tid], A["lineups"][rv]
    mm, rm = rivals.mult_of(my_lu[0], my_lu[2]), rivals.mult_of(rv_lu[0], rv_lu[2])
    xg = xp[gw]
    gap = me["total"] - rmap[rv]["total"]
    exp_gap = gap + tb.at[tid, "xpts_next"] - tb.at[rv, "xpts_next"]
    st.html(ui.stat_strip([
        (f"You · GW{gw} xPts", f"{tb.at[tid, 'xpts_next']:.1f}", True),
        (f"{rmap[rv]['team'][:18]} · xPts", f"{tb.at[rv, 'xpts_next']:.1f}", False),
        ("You win the GW", f"{100 * A['beat'].get(rv, 0.5):.0f}%", False),
        ("Gap now", f"{gap:+d}", False),
        (f"Expected gap after GW{gw}", f"{exp_gap:+.1f}", False),
        (f"Next {len(gws)} GWs xPts diff", f"{tb.at[tid, 'xpts_h'] - tb.at[rv, 'xpts_h']:+.1f}", False)]))

    def h2h_table(ids, title, tone):
        if not ids:
            st.html(ui.label(None, title, "nobody", tone))
            return
        d = pd.DataFrame({"Player": [P.at[p, "name"] for p in ids], "Pos": [P.at[p, "pos"] for p in ids],
                          "xPts": [xg[p] for p in ids],
                          "You": [mult_label(mm.get(p, 0), p in my_now) for p in ids],
                          "Them": [mult_label(rm.get(p, 0), p in teams.get(rv, {}).get("squad", [])) for p in ids],
                          "Net": [(mm.get(p, 0) - rm.get(p, 0)) * xg[p] for p in ids]}).sort_values("xPts", ascending=False)
        st.html(ui.label(None, title, f"net {d['Net'].sum():+.1f}", tone))
        st.dataframe(d, hide_index=True, use_container_width=True, column_config={
            "xPts": NUM(format="%.1f"), "Net": NUM(format="%+.1f")})
    union = set(mm) | set(rm)
    only_me = [p for p in union if mm.get(p, 0) and not rm.get(p, 0)]
    only_them = [p for p in union if rm.get(p, 0) and not mm.get(p, 0)]
    both = [p for p in union if mm.get(p, 0) and rm.get(p, 0)]
    c1, c2, c3 = st.columns(3, gap="medium")
    with c1:
        h2h_table(only_me, "Only you", "acc")
    with c2:
        h2h_table(both, "Both", "mute")
    with c3:
        h2h_table(only_them, "Only them", "neg")

    season = {e: {g: tot for g, tot, _ in teams.get(e, {}).get("season", [])} for e in (tid, rv)}
    common_gws = sorted(set(season[tid]) & set(season[rv]))
    if common_gws:
        gd = pd.DataFrame({"GW": common_gws, "Your lead": [season[tid][g] - season[rv][g] for g in common_gws]})
        st.html(ui.label("projections", f"Points race vs {rmap[rv]['team']}", "your lead after each gameweek"))
        st.altair_chart(alt.Chart(gd).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
            x=alt.X("GW:O", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("Your lead:Q", title="Points"),
            color=alt.condition("datum['Your lead'] >= 0", alt.value(PAL["acc"]), alt.value(PAL["neg"])),
            tooltip=["GW", "Your lead"]).properties(height=200), use_container_width=True)

    if st.toggle(f"Show {rmap[rv]['team']} on the pitch", key=f"lg_pitch_{lid}_{rv}"):
        team_pitch(rv)


if t_leagues.open:
    with t_leagues:
        render_leagues()

# --------------------------------------------------------------------------- help
with t_help:
    st.markdown(r"""
### Quick start
1. Enter your **team ID** (or change it with **Team** at the top). Your squad shows up in **Lineup**.
2. In **Fixtures**, press **Fetch odds** to pull bookmaker prices automatically (free key from
   the-odds-api.com), drag the clean-sheet sliders, or tap **Odds** to type prices yourself.
3. In **Players**, adjust minutes, xG, xA and bonus with sliders, or enter scorer and assist odds.
4. Press **Find the best plan** in **Solver**, then look at each week in **Lineup**.
5. In **Leagues**, pick one of your leagues to see every rival's projected points, chips, threats and a
   head-to-head view. During a gameweek it shows the live table: points and ranks right now, updated every minute.
6. **Model** at the top holds the model settings. Switch the theme with **Auto / Dark / Light** at the top
   (the page reloads; your edits are kept).

Everything you change is saved in `data/overrides.json` and kept between sessions.

### How the projections are built
- **Team strength.** A Poisson model rates each club's attack and defence from recent matches (70% xG and 30%
  goals by default, with older games counting less) plus any clean-sheet odds you've entered.
- **Clean sheets.** `P(CS) = e^(−opponent xG)`. Odds with both Yes and No prices remove the bookmaker margin exactly.
- **Auto odds.** Match-result (1X2) and over/under prices from the regions you pick are made margin-free, the
  median is taken across bookmakers, and a Poisson fit finds the home and away xG that reproduce them. That
  gives both clean-sheet chances. Scorer and assist odds come from US bookmakers (the only ones The Odds API
  has for football player props). Fetched odds fill in wherever you haven't typed your own, and they also feed
  the team ratings used for later gameweeks. They're saved in `data/odds_feed.json`.
- **Minutes.** Start probability, minutes per start, chance of 60+ and sub appearances come from recent gameweeks,
  scaled by the FPL injury flag. Your xMins replaces this.
- **Goals and assists.** Top-down: each team's expected goals in a match (from the ratings, odds or your CS%)
  are shared among its players by their xG per 90 (shrunk toward the position average) times expected minutes,
  minus ~3% own goals. Assists are shared the same way, scaled by FPL's assists per goal this season.
  Shares also reflect what each position really gets, from the past four seasons: forwards earn about 2.4 FPL
  assists per xA (rebounds and penalties won count), others about 1.3, and defenders score 0.83 goals per xG.
  Anytime-scorer odds become `xG = −ln(1 − p) × P(plays)`, scaled to the team's goal line. Assist odds get the
  same treatment plus an uplift, because FPL counts more assists than bookmakers.
- **Backtest (GW6–16, model run as of each week).** Correlation with actual points 0.55 vs 0.47–0.50 for form or
  season average; the 20 top-rated players each week averaged 4.9 actual points vs 3.8–4.1.
- **Everything else.**
  - Defensive contribution: chance of reaching the CBIT/CBIRT threshold.
  - Saves: Poisson, 1 point per 3.
  - Goals conceded: −1 per 2.
  - Cards: from the player's history.
  - Bonus: a regression on goals, assists, clean sheets, saves and defensive contributions, plus a per-player
    factor.

  Scoring rules are read live from the FPL API.
- **Leagues.** FPL shows other managers' teams as they were at the last deadline. Each rival's next-GW line-up
  is either the model's best XI and captain from that squad, or exactly what they picked last week. One joint
  simulation runs every line-up together (a player you share scores the same for both of you). That gives the
  chance each rival beats you, the projected league rank and the chance of the top score. League EO = share of
  rivals starting a player + share captaining him. Swing = (your multiplier − league EO) × xPts.
- **Plan report.** "The field" is the average manager, estimated from overall ownership (start chance plus a
  captaincy share). Template % = how much of your XI (captain twice) the field also has. Swing = the typical gap
  between your score and the field's, simulated jointly. Weak spots = regular starters a same-priced or cheaper
  player beats over the plan.
- **Solver tuning.** Risk adds 0.35 x risk x the player's points spread to his value (Aggressive likes upside,
  Cautious likes steady). Disruption d sets the weekly weight 0.97 − 0.3d and a banked free transfer's value
  0.5 + 2.5d.
- **Solver.** A mixed-integer program chooses transfers, line-ups, captain and bench. It follows squad rules,
  budget at your selling prices, rolling free transfers (up to 5) and −4 hits, and uses the chips in the weeks you choose.
""")

# --------------------------------------------------------------------------- footer
st.html(ui.footer())
if WEB:  # mirror this visitor's edits to their own browser storage
    BROWSER_STORE(lskey=LS_KEY, read=False, save=json.dumps(store.load(), sort_keys=True), key="pw_save", default=None)