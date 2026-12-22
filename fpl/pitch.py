"""HTML/SVG pitch view: starting XI on a pitch with team-coloured shirts, bench and a points distribution."""
from __future__ import annotations

import html

import numpy as np

from . import icons

# body, sleeves, stripe colour (or None), collar/trim
KITS = {
    "ARS": ("#db0007", "#ffffff", None, "#ffffff"),
    "AVL": ("#7a003c", "#95bfe5", None, "#95bfe5"),
    "BOU": ("#d71920", "#d71920", "#111111", "#111111"),
    "BRE": ("#e30613", "#e30613", "#ffffff", "#111111"),
    "BHA": ("#0057b8", "#0057b8", "#ffffff", "#ffffff"),
    "CHE": ("#034694", "#034694", None, "#ffffff"),
    "COV": ("#5ab4e5", "#5ab4e5", None, "#ffffff"),
    "CRY": ("#1b458f", "#1b458f", "#c4122e", "#c4122e"),
    "EVE": ("#003399", "#003399", None, "#ffffff"),
    "FUL": ("#f4f4f4", "#f4f4f4", None, "#111111"),
    "HUL": ("#f5a12d", "#f5a12d", "#111111", "#111111"),
    "IPS": ("#1e5bc6", "#ffffff", None, "#ffffff"),
    "LEE": ("#f4f4f4", "#f4f4f4", None, "#1d428a"),
    "LIV": ("#c8102e", "#c8102e", None, "#f6eb61"),
    "MCI": ("#6cabdd", "#6cabdd", None, "#1c2c5b"),
    "MUN": ("#da291c", "#da291c", None, "#111111"),
    "NEW": ("#111111", "#111111", "#f4f4f4", "#f4f4f4"),
    "NFO": ("#dd0000", "#dd0000", None, "#ffffff"),
    "TOT": ("#f4f4f4", "#f4f4f4", None, "#132257"),
    "SUN": ("#eb172b", "#eb172b", "#f4f4f4", "#111111"),
}
DEFAULT_KIT = ("#8a8f98", "#8a8f98", None, "#222222")
GK_KITS = ["#c6f000", "#ff9f1c", "#8f5cf6", "#00c2a8", "#ffd60a", "#ff5fa2"]

BODY = "M38 5 L28 9 L8 22 L17 42 L27 37 L27 93 Q50 97 73 93 L73 37 L83 42 L92 22 L72 9 L62 5 Q50 15 38 5 Z"
L_SLEEVE = "M28 9 L8 22 L17 42 L27 37 Z"
R_SLEEVE = "M72 9 L92 22 L83 42 L73 37 Z"


def shirt_svg(uid: str, team: str, team_id: int, is_gk: bool) -> str:
    body, sleeve, stripe, trim = KITS.get(team, DEFAULT_KIT)  # goalkeepers wear their club's shirt too
    stripes = ""
    if stripe:
        stripes = "".join(f'<rect x="{c - 4}" y="0" width="8" height="100" fill="{stripe}"/>' for c in (33, 50, 67))
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" class="shirt-svg" aria-hidden="true">
<defs><clipPath id="c{uid}"><path d="{BODY}"/></clipPath>
<linearGradient id="g{uid}" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#fff" stop-opacity=".30"/><stop offset=".5" stop-color="#fff" stop-opacity="0"/>
<stop offset="1" stop-color="#000" stop-opacity=".32"/></linearGradient></defs>
<path d="{BODY}" fill="{body}"/>
<g clip-path="url(#c{uid})">{stripes}<path d="{L_SLEEVE}" fill="{sleeve}"/><path d="{R_SLEEVE}" fill="{sleeve}"/>
<path d="M27 37 L27 93" stroke="rgba(0,0,0,.18)" stroke-width="1.2"/><path d="M73 37 L73 93" stroke="rgba(0,0,0,.18)" stroke-width="1.2"/></g>
<path d="{BODY}" fill="url(#g{uid})"/>
<path d="{BODY}" fill="none" stroke="rgba(0,0,0,.55)" stroke-width="1.8" stroke-linejoin="round"/>
<path d="M39 6 Q50 17 61 6" fill="none" stroke="{trim}" stroke-width="3.4" stroke-linecap="round"/>
</svg>"""


def _card(p: dict, uid: str, bench: bool = False) -> str:
    badges = ""
    if p.get("captain"):
        badges += '<span class="badge cap">C</span>'
    elif p.get("vice"):
        badges += '<span class="badge vice">V</span>'
    if p.get("new"):
        badges += '<span class="badge new">IN</span>'
    flag = ""
    status = p.get("status") or "a"
    if status != "a":
        ch = p.get("chance")  # int or None
        out = status in ("i", "s", "u", "n")
        txt = f"{ch}%" if ch is not None else ("0%" if out else "?")
        cls = "red" if (ch is not None and ch <= 25) or (ch is None and out) else "amber"
        flag = f'<span class="flag {cls}" title="{html.escape(p.get("news", ""))}">{txt}</span>'
    if p.get("lock"):
        flag += f'<span class="lk lock" title="Locked in this gameweek">{icons.svg("lock", "#0B2A1F", 12, 2.4)}</span>'
    if p.get("ban"):
        flag += f'<span class="lk ban" title="Banned in this gameweek">{icons.svg("ban", "#ffffff", 12, 2.4)}</span>'
    xp = html.escape(p["txt"]) if p.get("txt") is not None else f'{p["xpts"]:.1f}'  # txt: real points (live league)
    mins = f'<div class="mins">{p["xmins"]:.0f}′</div>' if p.get("xmins") is not None else ""
    pid = f' data-pid="{p["pid"]}"' if p.get("pid") is not None else ""
    return f"""<div class="pl{' bench' if bench else ''}"{pid}>
  <div class="shirt">{shirt_svg(uid, p['team'], p['team_id'], p['pos'] == 'GKP')}{badges}{flag}
    <div class="xp">{xp}</div></div>
  <div class="nm" title="{html.escape(p['full'])}">{html.escape(p['name'])}</div>
  <div class="opp">{html.escape(p['opp'])}</div>{mins}
</div>"""


def _dist_svg(sims: np.ndarray) -> str:
    if sims is None or len(sims) == 0:
        return ""
    lo, hi = 0.0, max(120.0, float(np.percentile(sims, 99.7)) + 5)
    bins = np.arange(lo, hi + 2, 2.0)
    h, edges = np.histogram(sims, bins=bins, density=True)
    k = np.array([1, 4, 6, 4, 1], float)
    h = np.convolve(h, k / k.sum(), mode="same")
    xs = (edges[:-1] + edges[1:]) / 2
    W, H, pad = 640.0, 150.0, 22.0
    sx = lambda v: pad + (v - lo) / (hi - lo) * (W - 2 * pad)
    sy = lambda d: H - 24 - d / max(h.max(), 1e-9) * (H - 40)
    pts = " ".join(f"{sx(x):.1f},{sy(d):.1f}" for x, d in zip(xs, h))
    area = f"M{sx(xs[0]):.1f},{H - 24} L{pts} L{sx(xs[-1]):.1f},{H - 24} Z"
    mean = float(sims.mean())
    p10, p90 = np.percentile(sims, [10, 90])
    ticks = "".join(
        f'<line x1="{sx(t):.1f}" x2="{sx(t):.1f}" y1="{H - 24}" y2="{H - 19}" class="tk"/>'
        f'<text x="{sx(t):.1f}" y="{H - 6}" class="tl">{t}</text>' for t in range(0, int(hi) + 1, 20))
    band = (f'<rect x="{sx(p10):.1f}" y="10" width="{sx(p90) - sx(p10):.1f}" height="{H - 34}" class="band"/>')
    return f"""<svg viewBox="0 0 {W:.0f} {H:.0f}" class="dist">
{band}<path d="{area}" class="area"/><polyline points="{pts}" class="curve"/>
<line x1="{sx(mean):.1f}" x2="{sx(mean):.1f}" y1="8" y2="{H - 24}" class="mean"/>
<text x="{sx(mean) + 5:.1f}" y="20" class="ml">mean {mean:.1f}</text>
<line x1="{pad}" x2="{W - pad}" y1="{H - 24}" y2="{H - 24}" class="axis"/>{ticks}</svg>"""


PAL_DEFAULT = {"panel": "#1A2230", "line": "#2A3546", "text": "#E6EBF2", "mute": "#93A0B4", "acc": "#7FF0C4",
               "acc_rgb": "127,240,196", "neg": "#FF7A85", "grass1": "#2E7A50", "grass2": "#2A714A", "bench": "#1D2634"}


def render(xi_rows: list[list[dict]], bench: list[dict], header: dict, sims: np.ndarray | None,
           pal: dict | None = None, parts: bool = False):
    """xi_rows: [GKP list, DEF list, MID list, FWD list]. pal: theme colours.
    Returns (html, height), or with parts=True {"css", "body", "height"} for the interactive editor."""
    p = {**PAL_DEFAULT, **(pal or {})}
    rows_html = "".join(
        '<div class="row">' + "".join(_card(p, f"x{i}{j}") for j, p in enumerate(r)) + "</div>"
        for i, r in enumerate(xi_rows))
    bench_html = "".join(
        f'<div class="bslot"><div class="bno">{"GK" if i == 0 and p["pos"] == "GKP" else i}</div>'
        f'{_card(p, f"b{i}", bench=True)}</div>' for i, p in enumerate(bench))
    chip = f'<span class="chip">{html.escape(header["chip"])}</span>' if header.get("chip") else ""
    title = html.escape(header.get("title") or f"GW{header['gw']}")
    tr = ""
    if header.get("out") or header.get("in"):
        outs = ", ".join(html.escape(n) for n in header.get("out", []))
        ins = ", ".join(html.escape(n) for n in header.get("in", []))
        hit = f' <span class="hit">−{header["hits"] * 4}</span>' if header.get("hits") else ""
        tr = f'<div class="tr"><span class="o">▼ {outs}</span><span class="arrow">→</span><span class="i">▲ {ins}</span>{hit}</div>'
    elif header.get("show_no_transfers"):
        tr = '<div class="tr muted">No transfers</div>'
    stats = ""
    if sims is not None and len(sims):
        cells = [("Mean", f"{sims.mean():.1f}"), ("Median", f"{np.median(sims):.0f}"),
                 ("80% range", f"{np.percentile(sims, 10):.0f}–{np.percentile(sims, 90):.0f}")]
        cells += [(f"{t}+ pts", f"{(sims >= t).mean() * 100:.0f}%") for t in (40, 60, 80)]
        stats = "".join(f'<div class="st"><div class="sv">{v}</div><div class="sk">{k}</div></div>' for k, v in cells)

    meta = []
    if header.get("ft") is not None:
        meta.append(f'<div class="m"><div class="mv">{header["ft"]}</div><div class="mk">Free transfers</div></div>')
    if header.get("itb") is not None:
        meta.append(f'<div class="m"><div class="mv">£{header["itb"]:.1f}m</div><div class="mk">In the bank</div></div>')
    pts = header.get("pts_txt") or f"{header['xpts']:.1f}"
    meta.append(f'<div class="m"><div class="mv accent">{pts}</div>'
                f'<div class="mk">{html.escape(header.get("pts_label", "Expected pts"))}</div></div>')

    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
:root{{--panel:{p['panel']};--ink:{p['text']};--mute:{p['mute']};--line:rgba(255,255,255,.55);--acc:{p['acc']};--neg:{p['neg']};--edge:{p['line']};--bench:{p['bench']}}}
*{{box-sizing:border-box}}body{{margin:0;background:transparent;font-family:"Source Sans Pro","Source Sans 3","Segoe UI",system-ui,sans-serif;color:var(--ink)}}
.wrap{{max-width:980px;margin:0 auto;border-radius:16px;overflow:hidden;background:var(--panel);border:1px solid var(--edge)}}
.top{{display:flex;align-items:center;justify-content:space-between;padding:12px 18px;gap:12px;flex-wrap:wrap}}
.gw{{font-size:22px;font-weight:700;letter-spacing:.5px}} .chip{{margin-left:10px;font-size:12px;font-weight:700;padding:3px 9px;border-radius:999px;background:rgba({p['acc_rgb']},.14);color:var(--acc);border:1px solid rgba({p['acc_rgb']},.4);vertical-align:middle}}
.meta{{display:flex;gap:22px}} .m{{text-align:right}} .mv{{font-size:20px;font-weight:700}} .mv.accent{{color:var(--acc)}} .mk{{font-size:11px;color:var(--mute);text-transform:uppercase;letter-spacing:.6px}}
.pitch{{position:relative;padding:18px 8px 26px;overflow:hidden;
 background:repeating-linear-gradient(180deg,{p['grass1']} 0 64px,{p['grass2']} 64px 128px)}}
.mark{{position:absolute;border:2px solid var(--line);pointer-events:none}}
.box{{top:-2px;left:50%;transform:translateX(-50%);width:46%;height:118px;border-top:none}}
.six{{top:-2px;left:50%;transform:translateX(-50%);width:20%;height:46px;border-top:none}}
.arc{{top:74px;left:50%;transform:translateX(-50%);width:120px;height:90px;border-radius:50%;border-top-color:transparent;border-left-color:transparent;border-right-color:transparent;clip-path:inset(42px 0 0 0)}}
.circle{{bottom:-80px;left:50%;transform:translateX(-50%);width:160px;height:160px;border-radius:50%}}
.half{{bottom:0;left:0;right:0;height:0;border-width:2px 0 0 0}}
.side{{top:0;bottom:0;left:8px;right:8px;border-bottom:none;border-top:none}}
.row{{position:relative;display:flex;justify-content:space-evenly;align-items:flex-start;min-height:146px;padding:4px 0}}
.pl{{width:108px;display:flex;flex-direction:column;align-items:center;text-align:center}}
.shirt{{position:relative;width:74px;height:74px;filter:drop-shadow(0 6px 6px rgba(0,0,0,.35))}}
.shirt-svg{{width:74px;height:74px;display:block}}
.xp{{position:absolute;right:-18px;bottom:-4px;font-size:21px;font-weight:800;color:#fff;text-shadow:0 2px 4px rgba(0,0,0,.8),0 0 1px #000}}
.badge{{position:absolute;top:-2px;left:-6px;width:20px;height:20px;border-radius:50%;font-size:11px;font-weight:800;display:grid;place-items:center;border:2px solid #fff}}
.badge.cap{{background:#ffd60a;color:#111;border-color:#111}} .badge.vice{{background:#eef1f5;color:#111;border-color:#111}}
.badge.new{{left:auto;right:-6px;top:-4px;width:auto;padding:0 5px;border-radius:6px;background:#7FF0C4;color:#0B2A1F;border:none;height:16px;font-size:10px}}
.flag{{position:absolute;top:22px;right:-10px;font-size:10px;font-weight:800;padding:1px 4px;border-radius:5px;color:#111}}
.lk{{position:absolute;left:-8px;bottom:4px;width:19px;height:19px;border-radius:50%;display:grid;place-items:center;border:2px solid #fff}}
.lk.lock{{background:#7FF0C4}} .lk.ban{{background:#e5484d}} .lk.lock + .lk.ban{{bottom:26px}}
.flag.amber{{background:#ffc53d}} .flag.red{{background:#ff5a5f;color:#fff}}
.nm{{margin-top:6px;max-width:106px;padding:3px 7px;border-radius:5px;background:#f7f8fa;color:#111;font-size:12.5px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.opp{{margin-top:3px;font-size:11px;font-weight:600;color:#eaf6ee;text-shadow:0 1px 2px rgba(0,0,0,.6)}}
.mins{{font-size:10px;color:#d4eadb;opacity:.85}}
.benchwrap{{background:var(--bench);padding:10px 8px 14px;border-top:1px solid var(--edge)}}
.blabel{{font-size:11px;text-transform:uppercase;letter-spacing:.8px;color:var(--mute);padding:0 10px 4px}}
.brow{{display:flex;justify-content:space-evenly}} .bslot{{position:relative}}
.bno{{position:absolute;top:0;left:2px;font-size:10px;font-weight:700;color:var(--mute)}}
.pl.bench .xp{{color:var(--ink);text-shadow:none}} .pl.bench .shirt{{opacity:.9}} .pl.bench .nm{{background:#d5dbe4}} .pl.bench .opp{{color:var(--mute);text-shadow:none}} .pl.bench .mins{{color:var(--mute)}}
.tr{{display:flex;gap:10px;align-items:center;justify-content:center;flex-wrap:wrap;padding:10px 14px;font-size:13px;border-top:1px solid var(--edge);color:var(--ink)}}
.tr .o{{color:var(--neg)}} .tr .i{{color:var(--acc)}} .tr .arrow{{color:var(--mute)}} .tr .hit{{color:var(--neg);font-weight:700}} .tr.muted{{color:var(--mute)}}
.distwrap{{display:flex;gap:16px;align-items:center;padding:8px 16px 14px;border-top:1px solid var(--edge);flex-wrap:wrap}}
.dist{{flex:1 1 380px;max-height:170px;min-width:280px}}
.area{{fill:rgba({p['acc_rgb']},.18)}} .curve{{fill:none;stroke:var(--acc);stroke-width:2.2}}
.band{{fill:rgba(128,128,128,.07)}} .mean{{stroke:var(--ink);stroke-dasharray:4 4;opacity:.7}} .ml{{fill:var(--ink);font-size:12px;opacity:.85}}
.axis{{stroke:var(--edge)}} .tk{{stroke:var(--edge)}} .tl{{fill:var(--mute);font-size:11px;text-anchor:middle}}
.stats{{display:grid;grid-template-columns:repeat(3,minmax(84px,1fr));gap:10px 18px}}
.st .sv{{font-size:17px;font-weight:700}} .st .sk{{font-size:11px;color:var(--mute);text-transform:uppercase;letter-spacing:.5px}}
.dtitle{{font-size:11px;color:var(--mute);text-transform:uppercase;letter-spacing:.8px;padding:10px 16px 0}}
@media (max-width:640px){{.pl{{width:76px}}.shirt,.shirt-svg{{width:56px;height:56px}}.xp{{font-size:17px;right:-14px}}.nm{{font-size:11px;max-width:76px;padding:2px 4px}}.row{{min-height:124px}}.meta{{gap:12px}}}}
</style></head><body><div class="wrap">
<div class="top"><div class="gw">{title}{chip}</div><div class="meta">{''.join(meta)}</div></div>
<div class="pitch"><div class="mark side"></div><div class="mark box"></div><div class="mark six"></div><div class="mark arc"></div>
<div class="mark half"></div><div class="mark circle"></div>{rows_html}</div>
<div class="benchwrap"><div class="blabel">Bench{' · counts (Bench Boost)' if header.get('bb') else ''}</div><div class="brow">{bench_html}</div></div>
{tr}
{'<div class="dtitle">Simulated points (line-up + captain)</div><div class="distwrap">' + _dist_svg(sims) + '<div class="stats">' + stats + '</div></div>' if stats else ''}
</div></body></html>"""
    height = 92 + 4 * 154 + 44 + 178 + (46 if tr else 0) + (205 if stats else 0)
    if parts:
        css = doc.split("<style>", 1)[1].split("</style>", 1)[0]
        body = doc.split("<body>", 1)[1].rsplit("</body>", 1)[0]
        return {"css": css, "body": body, "height": height}
    return doc, height
