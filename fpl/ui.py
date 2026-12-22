"""Theme (Midnight & Mint, dark and light), the app's own icons, and small HTML building blocks."""
from __future__ import annotations

import base64
import html

from . import icons
from .pitch import shirt_svg as _shirt_svg

# Both themes share one palette idea: a soft blue-slate base and a mint accent.
PALETTES = {
    "dark": {
        "bg": "#121822", "panel": "#1A2230", "panel2": "#202A3A", "line": "#2A3546", "text": "#E6EBF2",
        "mute": "#93A0B4", "acc": "#7FF0C4", "acc_ink": "#0B2A1F", "acc_rgb": "127,240,196",
        "neg": "#FF7A85", "neg_rgb": "255,122,133", "warn": "#FFC86B", "info": "#8CCBFF", "violet": "#B9A4FF",
        "hdr1": "#162330", "hdr2": "#1A2230", "shadow": "rgba(0,0,0,.35)",
        "grass1": "#2E7A50", "grass2": "#2A714A", "bench": "#1D2634",
    },
    "light": {
        "bg": "#F4F7FA", "panel": "#FFFFFF", "panel2": "#EEF2F7", "line": "#D9E1EA", "text": "#172033",
        "mute": "#5B6B82", "acc": "#0E8A6A", "acc_ink": "#FFFFFF", "acc_rgb": "14,138,106",
        "neg": "#C9374A", "neg_rgb": "201,55,74", "warn": "#B7791F", "info": "#1D5FD1", "violet": "#6E4FD8",
        "hdr1": "#FFFFFF", "hdr2": "#EAF5F0", "shadow": "rgba(23,32,51,.08)",
        "grass1": "#3C955D", "grass2": "#378A56", "bench": "#EEF2F7",
    },
}


def palette(theme_type: str | None) -> dict:
    return PALETTES["light" if theme_type == "light" else "dark"]


def shirt_svg(uid: str, team: str, team_id: int, is_gk: bool) -> str:
    """Shirt as an <img> data URI: st.html strips inline <svg>, but keeps images."""
    svg = _shirt_svg(uid, team, team_id, is_gk).encode("utf-8")
    return f'<img class="fp-shirt" alt="" src="data:image/svg+xml;base64,{base64.b64encode(svg).decode()}">'


def icon(name: str, cls: str = "") -> str:
    return f'<span class="ic ic-{name} {cls}"></span>'


def heading(name: str, text: str, sub: str = "") -> str:
    s = f'<span class="sub">{html.escape(sub)}</span>' if sub else ""
    return f'<div class="fp-h">{icon(name)}<span>{html.escape(text)}</span>{s}</div>'


def label(name: str | None, text: str, note: str = "", tone: str = "") -> str:
    """Small bold label with an icon or a coloured dot (tone: acc, neg, mute)."""
    lead = icon(name) if name else f'<span class="fp-dot {tone}"></span>'
    n = f'<span class="note">{html.escape(note)}</span>' if note else ""
    return f'<div class="fp-label">{lead}<b>{html.escape(text)}</b>{n}</div>'


# Streamlit widgets get their icons through CSS: tabs by position, the rest by widget key prefix.
TAB_ICONS = ["lineup", "projections", "fixtures", "players", "teams", "solver", "leagues", "help"]
REPORT_TAB_ICONS = ["wildcard", "projections", "swap", "shield", "players", "star", "calendar"]
KEYED_ICONS = [
    # (key prefix, part of the widget, icon)
    ("btn_refresh", "button", "refresh"), ("btn_lg_refresh", "button", "refresh"),
    ("btn_fetch", "button", "download"), ("pop_odds_setup", "button", "sliders"),
    ("pop_odds_details", "button", "list"), ("pop_fx_", "button", "ticket"), ("btn_reset", "button", "undo"),
    ("btn_solve", "button", "spark"), ("btn_savekey", "button", "key"), ("btn_clear", "button", "undo"),
    ("btn_rmkey", "button", "key"),
    ("pm_all_", "label", "clock"), ("pr_xg90", "label", "ball"), ("pr_xa90", "label", "assist"),
    ("pr_bonus90", "label", "star"), ("tm_att", "label", "attack"), ("tm_def", "label", "shield"),
    ("chip_wc", "label", "wildcard"), ("chip_fh", "label", "freehit"), ("chip_bb", "label", "benchboost"),
    ("chip_tc", "label", "triplecaptain"),
    ("exp_bulk", "summary", "table"), ("exp_bulkodds", "summary", "ticket"), ("exp_mins", "summary", "clock"),
    ("exp_eo", "summary", "list"), ("exp_squad", "summary", "lineup"), ("exp_more", "summary", "sliders"),
    ("exp_fixnums", "summary", "table"), ("exp_report", "summary", "projections"), ("exp_rules", "summary", "list"),
    ("btn_chips", "button", "spark"), ("btn_addrule", "button", "check"),
    ("pop_team", "button", "idcard"), ("pop_model", "button", "sliders"), ("btn_welcome", "button", "lineup"),
]
_PART = {"button": "button p", "label": '[data-testid="stWidgetLabel"] p', "summary": "summary p"}


def css(pal: dict) -> str:
    p = pal
    ic_vars = "".join(f"--ic-{n}:url('{icons.data_uri(n)}');" for n in icons.PATHS)
    ic_classes = "".join(f".ic-{n}{{-webkit-mask-image:var(--ic-{n});mask-image:var(--ic-{n})}}" for n in icons.PATHS)
    before = ('content:"";display:inline-block;width:1.08em;height:1.08em;margin-right:.45em;vertical-align:-.18em;'
              'background-color:currentColor;-webkit-mask:center/contain no-repeat;mask:center/contain no-repeat;')
    top = '.stTabs [role="tablist"]:not(.stTabs .stTabs [role="tablist"])'  # main tabs only
    widget_rules = "".join(
        f'{top} > [data-testid="stTab"]:nth-child({i + 1}) p::before{{{before}'
        f'-webkit-mask-image:var(--ic-{n});mask-image:var(--ic-{n})}}' for i, n in enumerate(TAB_ICONS))
    widget_rules += "".join(
        f'.stTabs .stTabs [role="tablist"] > [data-testid="stTab"]:nth-child({i + 1}) p::before{{{before}'
        f'-webkit-mask-image:var(--ic-{n});mask-image:var(--ic-{n})}}' for i, n in enumerate(REPORT_TAB_ICONS))
    widget_rules += "".join(
        f'[class*="st-key-{k}"] {_PART[part]}::before{{{before}-webkit-mask-image:var(--ic-{n});mask-image:var(--ic-{n})}}'
        for k, part, n in KEYED_ICONS)
    return f"""<style>
:root {{ --fp-bg:{p['bg']}; --fp-card:{p['panel']}; --fp-card2:{p['panel2']}; --fp-line:{p['line']};
  --fp-text:{p['text']}; --fp-mute:{p['mute']}; --fp-acc:{p['acc']}; --fp-acc-ink:{p['acc_ink']};
  --fp-acc-soft:rgba({p['acc_rgb']},.14); --fp-acc-rgb:{p['acc_rgb']}; --fp-neg:{p['neg']}; --fp-neg-soft:rgba({p['neg_rgb']},.14);
  --fp-warn:{p['warn']}; --fp-shadow:{p['shadow']}; {ic_vars} }}
.ic {{ display:inline-block; width:1.1em; height:1.1em; vertical-align:-.2em; flex:none; background-color:currentColor;
  -webkit-mask:center/contain no-repeat; mask:center/contain no-repeat; }}
{ic_classes}
{widget_rules}
.block-container {{ padding-top: 4rem; padding-bottom: 2rem; max-width: 1360px; }}
[data-testid="stHeader"] {{ height: 3.4rem; }}
h1, h2, h3, h4 {{ letter-spacing: .2px; }}
.stTabs [role="tablist"] {{ gap: 2px; border-bottom: 1px solid var(--fp-line); }}
.stTabs [data-testid="stTab"] {{ padding: 0 12px; border-radius: 10px 10px 0 0; }}
.stTabs [data-testid="stTab"] p {{ font-weight: 600; }}
.stTabs [data-testid="stTab"][aria-selected="true"] {{ background: var(--fp-card); }}
[data-testid="stMetric"] {{ background: var(--fp-card); border: 1px solid var(--fp-line); border-radius: 12px; padding: 10px 14px; }}
[data-testid="stMetricValue"] {{ font-size: 1.55rem; }}
div[data-testid="stExpander"] details {{ border-radius: 12px; border-color: var(--fp-line); background: var(--fp-card); }}
.stButton > button, .stFormSubmitButton > button {{ border-radius: 10px; font-weight: 600; }}
button[kind="primary"], button[kind="primaryFormSubmit"] {{ color: var(--fp-acc-ink) !important; }}
button[kind="primary"] p, button[kind="primaryFormSubmit"] p {{ color: var(--fp-acc-ink) !important; }}

.fp-header {{ display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap;
  background: linear-gradient(120deg, {p['hdr1']} 0%, {p['hdr2']} 100%); border:1px solid var(--fp-line);
  border-radius:16px; padding:14px 20px; margin-bottom: 6px; box-shadow: 0 2px 10px var(--fp-shadow); }}
.fp-brand {{ display:flex; align-items:center; gap:12px; }}
.fp-logo {{ width:42px; height:42px; border-radius:12px; display:grid; place-items:center; background: var(--fp-acc);
  color: var(--fp-acc-ink); box-shadow: 0 4px 14px rgba({p['acc_rgb']},.28); }}
.fp-logo .ic {{ width:26px; height:26px; }}
.fp-title {{ font-size:20px; font-weight:800; line-height:1.1; color: var(--fp-text); }}
.fp-sub {{ font-size:12.5px; color:var(--fp-mute); margin-top:2px; }}
.fp-stats {{ display:flex; gap:10px; flex-wrap:wrap; }}
.fp-stat {{ background: var(--fp-card2); border:1px solid var(--fp-line); border-radius:12px; padding:7px 14px; min-width:96px; }}
.fp-stat .v {{ font-size:18px; font-weight:750; color: var(--fp-text); }}
.fp-stat .v.acc {{ color: var(--fp-acc); }}
.fp-stat .k {{ font-size:10.5px; color:var(--fp-mute); text-transform:uppercase; letter-spacing:.6px; }}

.fp-sec {{ display:flex; align-items:center; gap:8px; font-size:17px; font-weight:750; margin:4px 0 6px; color: var(--fp-text); }}
.fp-sec .ic {{ color: var(--fp-acc); width:20px; height:20px; }}
.fp-h {{ display:flex; align-items:center; gap:9px; font-size:19px; font-weight:750; margin:18px 0 8px; color: var(--fp-text); }}
.fp-h .ic {{ color: var(--fp-acc); width:21px; height:21px; }}
.fp-h .sub {{ font-size:13px; font-weight:500; color: var(--fp-mute); }}
.fp-label {{ display:flex; align-items:center; gap:7px; font-size:14.5px; margin: 2px 0 6px; color: var(--fp-text); flex-wrap:wrap; }}
.fp-label .ic {{ color: var(--fp-acc); }}
.fp-label .note {{ color: var(--fp-mute); font-size: 13px; }}
.fp-dot {{ width:10px; height:10px; border-radius:50%; background: var(--fp-mute); display:inline-block; }}
.fp-dot.acc {{ background: var(--fp-acc); }} .fp-dot.neg {{ background: var(--fp-neg); }}
.fp-dot.mute {{ background: transparent; border: 2px solid var(--fp-mute); }}
.fp-games {{ display:flex; flex-wrap:wrap; gap:8px; margin:2px 0 12px; }}
.fp-game {{ border:1px solid var(--fp-line); background:var(--fp-card); border-radius:10px; padding:5px 11px; text-align:center;
  min-width:92px; line-height:1.35; }}
.fp-game b {{ display:block; font-size:13.5px; color:var(--fp-text); white-space:nowrap; }}
.fp-game span {{ font-size:11px; color:var(--fp-mute); }}
.fp-game.on {{ border-color:var(--fp-acc); background:var(--fp-acc-soft); }} .fp-game.on span {{ color:var(--fp-acc); font-weight:700; }}
@media (max-width:640px) {{ .fp-games {{ flex-wrap:nowrap; overflow-x:auto; padding-bottom:6px; }} .fp-game {{ flex:none; }} }}
.fp-hint {{ color: var(--fp-mute); font-size: 13.5px; margin: 2px 0 10px; }}
.fp-hint b {{ color: var(--fp-text); }}
.fp-legend {{ display:flex; gap:14px; flex-wrap:wrap; font-size:12.5px; color: var(--fp-mute); margin: 2px 0 8px; }}
.fp-legend span {{ display:inline-flex; align-items:center; gap:5px; }}
.fp-legend .ic {{ color: var(--fp-text); }}

.fp-match {{ display:flex; align-items:center; gap:10px; }}
.fp-match .fp-shirt {{ width:30px; height:30px; filter: drop-shadow(0 2px 3px var(--fp-shadow)); }}
.fp-match .t {{ font-weight:750; font-size:15px; color: var(--fp-text); }}
.fp-match .t .v {{ color: var(--fp-mute); font-weight:500; }}
.fp-match .ko {{ font-size:11.5px; color:var(--fp-mute); }}
.fp-src {{ display:inline-block; font-size:10.5px; font-weight:700; padding:1px 7px; border-radius:999px; margin-left:4px;
  text-transform:uppercase; letter-spacing:.4px; }}
.fp-src.model {{ background: var(--fp-card2); color: var(--fp-mute); border: 1px solid var(--fp-line); }}
.fp-src.odds {{ background: var(--fp-acc-soft); color: var(--fp-acc); }}
.fp-src.manual {{ background: rgba(255,200,107,.16); color: var(--fp-warn); }}
.fp-feed {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; font-size:14px; color: var(--fp-text); }}
.fp-feed .t {{ color:var(--fp-mute); font-size:13px; }}
.fp-feed .dot {{ width:9px; height:9px; border-radius:50%; background: var(--fp-mute); }}
.fp-feed .dot.ok {{ background: var(--fp-acc); box-shadow:0 0 8px rgba({p['acc_rgb']},.6); }}
.fp-feed .dot.old {{ background: var(--fp-warn); }}

.fp-player {{ display:flex; gap:14px; align-items:center; background:var(--fp-card); border:1px solid var(--fp-line);
  border-radius:14px; padding:12px 16px; }}
.fp-player .fp-shirt {{ width:64px; height:64px; filter: drop-shadow(0 4px 6px var(--fp-shadow)); }}
.fp-player .n {{ font-size:19px; font-weight:800; color: var(--fp-text); }}
.fp-player .m {{ font-size:12.5px; color:var(--fp-mute); margin-top:2px; }}
.fp-player .news {{ font-size:12px; color: var(--fp-warn); margin-top:4px; display:flex; gap:5px; align-items:center; }}
.fp-fx {{ display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }}
.fp-fx span {{ font-size:11px; font-weight:700; padding:3px 7px; border-radius:6px; color: var(--fp-text); }}

.fp-plan {{ display:grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap:12px; }}
.fp-gw {{ background:var(--fp-card); border:1px solid var(--fp-line); border-radius:14px; padding:12px 14px; }}
.fp-gw .h {{ display:flex; justify-content:space-between; align-items:baseline; }}
.fp-gw .g {{ font-weight:800; font-size:16px; color: var(--fp-text); }}
.fp-gw .x {{ font-weight:800; color:var(--fp-acc); font-size:18px; }}
.fp-gw .chip {{ font-size:10.5px; font-weight:800; padding:2px 8px; border-radius:999px; background: var(--fp-acc-soft);
  color: var(--fp-acc); margin-left:6px; }}
.fp-gw .tr {{ margin-top:8px; font-size:13px; line-height:1.5; color: var(--fp-text); }}
.fp-gw .o {{ color: var(--fp-neg); }} .fp-gw .i {{ color: var(--fp-acc); }} .fp-gw .none {{ color:var(--fp-mute); }}
.fp-gw .f {{ margin-top:8px; font-size:11.5px; color:var(--fp-mute); display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
.fp-gw .cap {{ display:inline-flex; align-items:center; gap:4px; }}
.fp-gw .hit {{ color: var(--fp-neg); font-weight:700; }}
.fp-total {{ font-size:15px; margin: 4px 0 12px; color: var(--fp-text); }} .fp-total b {{ color: var(--fp-acc); font-size: 20px; }}
.fp-welcome {{ text-align: center; margin: 7vh 0 18px; color: var(--fp-text); }}
.fp-logo.big {{ width: 76px; height: 76px; border-radius: 22px; margin: 0 auto 16px; }}
.fp-logo.big .ic {{ width: 46px; height: 46px; }}
.fp-welcome .t {{ font-size: 42px; font-weight: 800; letter-spacing: .3px; line-height: 1.1; }}
.fp-welcome .s {{ color: var(--fp-mute); font-size: 16px; margin-top: 6px; }}
.fp-welcome .feats {{ display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; margin: 22px 0 26px; }}
.fp-welcome .feats > span {{ display: inline-flex; align-items: center; gap: 7px; padding: 7px 13px; border-radius: 999px;
  background: var(--fp-card); border: 1px solid var(--fp-line); font-size: 13.5px; }}
.fp-welcome .feats .ic {{ color: var(--fp-acc); }}
.fp-welcome .ask {{ font-size: 17px; font-weight: 700; }}
.fp-mat {{ border-collapse: separate; border-spacing: 8px; margin: 4px 0 10px; color: var(--fp-text); }}
.fp-mat th {{ font-weight: 600; font-size: 13.5px; color: var(--fp-mute); text-align: left; padding: 0 12px 0 0; }}
.fp-mat td {{ padding: 0; text-align: center; border-radius: 10px; }}
.fp-mat td span {{ display: inline-block; min-width: 64px; padding: 11px 10px; border-radius: 8px; font-weight: 750; font-size: 15px; }}
.fp-mat td.fav {{ box-shadow: 0 0 0 2px var(--fp-acc) inset; }}
.fp-mat td.fav span {{ margin: 3px; }}
.fp-mat .tot {{ background: var(--fp-card2); border: 1px solid var(--fp-line); }}
.fp-mat .tot.all {{ background: var(--fp-acc); color: var(--fp-acc-ink); }}
.fp-foot {{ margin: 40px 0 6px; padding: 16px 4px 0; border-top: 1px solid var(--fp-line); display:flex;
  justify-content:space-between; align-items:center; gap:10px 24px; flex-wrap:wrap; color: var(--fp-mute); font-size: 13px; }}
.fp-foot .brand {{ display:flex; align-items:center; gap:8px; color: var(--fp-text); }}
.fp-foot .sep {{ color: var(--fp-mute); }}
.fp-foot .note {{ font-size: 12px; }}
.fp-mini {{ width:24px; height:24px; border-radius:7px; display:inline-grid; place-items:center; background: var(--fp-acc);
  color: var(--fp-acc-ink); }}
.fp-mini .ic {{ width:16px; height:16px; }}
</style>"""


def header(title_sub: str, stats: list[tuple[str, str, bool]]) -> str:
    cells = "".join(
        f'<div class="fp-stat"><div class="v{" acc" if acc else ""}">{html.escape(v)}</div>'
        f'<div class="k">{html.escape(k)}</div></div>' for k, v, acc in stats)
    return (f'<div class="fp-header"><div class="fp-brand"><div class="fp-logo">{icon("pitch")}</div><div>'
            f'<div class="fp-title">Pitchwise</div><div class="fp-sub">{html.escape(title_sub)}</div></div></div>'
            f'<div class="fp-stats">{cells}</div></div>')


def welcome() -> str:
    feats = [("lineup", "Plan transfers on the pitch"), ("ticket", "Odds-driven projections you can edit"),
             ("solver", "Solver with chips and rules"), ("leagues", "Mini-league rival analysis")]
    chips = "".join(f"<span>{icon(n)}{html.escape(t)}</span>" for n, t in feats)
    return (f'<div class="fp-welcome"><div class="fp-logo big">{icon("pitch")}</div>'
            '<div class="t">Pitchwise</div><div class="s">The FPL planner with nothing behind a paywall</div>'
            f'<div class="feats">{chips}</div><div class="ask">Enter your FPL team ID to start</div></div>')


def footer() -> str:
    return ('<div class="fp-foot"><div class="brand"><span class="fp-mini">' + icon("pitch") + '</span>'
            '<b>Pitchwise</b><span class="sep">·</span><span>Made by <b>Doruk Çelik</b></span></div>'
            '<div class="note">Not affiliated with the Premier League or Fantasy Premier League. '
            'Data from the public FPL API; odds from The Odds API.</div></div>')


def section(name: str, text: str) -> str:
    return f'<div class="fp-sec">{icon(name)}<span>{html.escape(text)}</span></div>'


def stat_strip(stats: list[tuple[str, str, bool]]) -> str:
    cells = "".join(
        f'<div class="fp-stat"><div class="v{" acc" if acc else ""}">{html.escape(v)}</div>'
        f'<div class="k">{html.escape(k)}</div></div>' for k, v, acc in stats)
    return f'<div class="fp-stats" style="margin:4px 0 10px">{cells}</div>'


def games(items: list[tuple[str, str, bool]]) -> str:
    """The gameweek's matches: (score line, minute / full time / kick-off, being played now?)."""
    return '<div class="fp-games">' + "".join(
        f'<div class="fp-game{" on" if on else ""}"><b>{html.escape(line)}</b><span>{html.escape(note)}</span></div>'
        for line, note, on in items) + "</div>"


def match_label(uid: str, home: str, home_id: int, away: str, away_id: int, kickoff: str, xg: str) -> str:
    return (f'<div class="fp-match">{shirt_svg(uid + "h", home, home_id, False)}'
            f'<div><div class="t">{home} <span class="v">v</span> {away}</div>'
            f'<div class="ko">{html.escape(kickoff)} · xG {xg}</div></div>'
            f'{shirt_svg(uid + "a", away, away_id, False)}</div>')


def src_badge(src: str) -> str:
    text = {"model": "model", "odds": "your odds", "feed": "auto odds", "manual": "your %"}.get(src, src)
    cls = "odds" if src == "feed" else src
    return f'<span class="fp-src {cls}">{text}</span>'


def feed_status(state: str, text: str) -> str:
    """state: ok (fresh), old (over a day), none."""
    return (f'<div class="fp-feed"><span class="dot {state}"></span><b>Auto odds</b>'
            f'<span class="t">{html.escape(text)}</span></div>')


def fixture_matrix(m) -> str:
    """Your team's strength (rows) vs the opponent's (columns); favourable cells outlined."""
    tiers = list(m.index)
    hi = float(m.values.max()) or 1.0
    fav = {("Strong", "Medium"), ("Strong", "Weak"), ("Medium", "Weak")}

    def cell(v, cls=""):
        a = 0.08 + 0.62 * min(1.0, v / hi)
        return (f'<td class="{cls}"><span style="background:rgba(var(--fp-acc-rgb),{a:.2f})">'
                f'{"–" if v < 0.5 else f"{v:.0f}"}</span></td>')
    head = "<tr><th>You ↓ vs →</th>" + "".join(f"<th>{t}</th>" for t in tiers) + "<th>Total</th></tr>"
    body = ""
    for r in tiers:
        body += f"<tr><th>{r}</th>" + "".join(cell(float(m.at[r, c]), "fav" if (r, c) in fav else "") for c in tiers)
        body += f'<td><span class="tot">{float(m.loc[r].sum()):.0f}</span></td></tr>'
    body += "<tr><th>Total</th>" + "".join(f'<td><span class="tot">{float(m[c].sum()):.0f}</span></td>' for c in tiers)
    body += f'<td><span class="tot all">{float(m.values.sum()):.0f}</span></td></tr>'
    return f'<table class="fp-mat">{head}{body}</table>'


def chip_legend() -> str:
    items = [("wildcard", "WC Wildcard"), ("freehit", "FH Free Hit"), ("benchboost", "BB Bench Boost"),
             ("triplecaptain", "TC Triple Captain")]
    return '<div class="fp-legend">' + "".join(f"<span>{icon(n)}{html.escape(t)}</span>" for n, t in items) + "</div>"


def player_card(uid: str, name: str, full: str, team: str, team_id: int, pos: str, price: float,
                own: float, news: str, fixtures: list[tuple[str, float]]) -> str:
    def fx_style(good):  # good: 0 (hard) .. 1 (easy), blended between the theme's red and mint
        a = round(100 * max(0.0, min(1.0, good)))
        return (f"background:color-mix(in srgb, color-mix(in srgb, var(--fp-acc) {a}%, var(--fp-neg)) 26%, "
                f"transparent)")
    fx = "".join(f'<span style="{fx_style(cs)}">{html.escape(lbl)}</span>' for lbl, cs in fixtures)
    nw = f'<div class="news">{icon("alert")}{html.escape(news)}</div>' if news else ""
    return (f'<div class="fp-player">{shirt_svg(uid, team, team_id, pos == "GKP")}<div style="flex:1">'
            f'<div class="n">{html.escape(name)}</div>'
            f'<div class="m">{html.escape(full)} · {team} · {pos} · £{price:.1f}m · {own:.1f}% owned</div>{nw}'
            f'<div class="fp-fx">{fx}</div></div></div>')


def plan_cards(steps: list[dict]) -> str:
    cards = []
    for g in steps:
        chip = f'<span class="chip">{html.escape(g["chip"])}</span>' if g.get("chip") else ""
        if g["out"] or g["in"]:
            tr = (f'<div class="o">▼ {html.escape(", ".join(g["out"]))}</div>'
                  f'<div class="i">▲ {html.escape(", ".join(g["in"]))}</div>')
        else:
            tr = '<div class="none">No transfers · roll the free transfer</div>'
        hit = f'<span class="hit">−{4 * g["hits"]} hit</span>' if g["hits"] else ""
        cards.append(
            f'<div class="fp-gw"><div class="h"><div><span class="g">GW{g["gw"]}</span>{chip}</div>'
            f'<div class="x">{g["xpts"]:.1f}</div></div><div class="tr">{tr}</div>'
            f'<div class="f"><span>FT {g["ft"]}</span><span>Bank £{g["itb"]:.1f}m</span>'
            f'<span class="cap">{icon("captain")}{html.escape(g["captain"])}</span>{hit}</div></div>')
    return f'<div class="fp-plan">{"".join(cards)}</div>'


def theme_switch(pal: dict) -> str:
    """Auto / Dark / Light switch. Saves the choice where Streamlit keeps it and reloads the page."""
    btn = "".join(
        f'<button data-v="{v}" title="{t}">{icons.svg(n, "currentColor", 16)}<span>{t}</span></button>'
        for v, n, t in (("System", "auto", "Auto"), ("Dark", "moon", "Dark"), ("Light", "sun", "Light")))
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
body{{margin:0;font-family:"Source Sans Pro","Source Sans 3",system-ui,sans-serif;background:transparent}}
.sw{{display:flex;gap:4px;padding:3px;border:1px solid {pal['line']};border-radius:11px;background:{pal['panel']}}}
button{{flex:1;display:flex;align-items:center;justify-content:center;gap:6px;height:32px;border:0;border-radius:8px;
background:transparent;color:{pal['mute']};font-size:13.5px;font-weight:600;cursor:pointer;font-family:inherit}}
button:hover{{color:{pal['text']}}}
button.on{{background:rgba({pal['acc_rgb']},.16);color:{pal['acc']}}}
svg{{flex:none}}
</style></head><body><div class="sw">{btn}</div><script>
const P = window.parent, k = 'stActiveTheme-' + P.location.pathname + '-v2';
let cur = 'System'; try {{ cur = JSON.parse(P.localStorage.getItem(k)) || 'System'; }} catch (e) {{}}
document.querySelectorAll('button').forEach(b => {{
  if (b.dataset.v === cur) b.classList.add('on');
  b.onclick = () => {{ if (b.dataset.v === cur) return; P.localStorage.setItem(k, JSON.stringify(b.dataset.v)); P.location.reload(); }};
}});
</script></body></html>"""
