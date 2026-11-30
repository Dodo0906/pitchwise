"""Share a plan: a link that opens it on the site, and a picture of it.

The picture is an SVG card (1080 x 1350, a phone-friendly portrait) that the browser turns into a PNG. The link
carries the plan itself, compressed into the `plan` query parameter, so nothing is stored on a server. Links come
from anywhere, so `decode` treats them as untrusted: it only keeps known player ids and plain numbers.
"""
from __future__ import annotations

import base64
import html
import json
import zlib

from . import icons, pitch, ui

W, H = 1080, 1350
MAX_LINK = 3000        # characters of the plan parameter we accept
MAX_JSON = 20000       # bytes a link may unpack to
FONT = "'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"


# --------------------------------------------------------------------------- link

def encode(plan: dict) -> str:
    raw = json.dumps(plan, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode("ascii").rstrip("=")


def decode(s: str, known: set[int]) -> dict | None:
    """The plan from a link, cleaned, or None if it isn't a valid one."""
    try:
        if not s or len(s) > MAX_LINK:
            return None
        packed = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        d = zlib.decompressobj()
        raw = d.decompress(packed, MAX_JSON)
        if d.unconsumed_tail:
            return None
        d = json.loads(raw.decode("utf-8"))
        if not isinstance(d, dict):
            return None

        def is_int(v):
            return isinstance(v, int) and not isinstance(v, bool)

        def num(v, lo, hi):
            return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi

        def ids(v, n):
            out = []
            for p in v if isinstance(v, list) else []:
                if is_int(p) and p in known and p not in out:
                    out.append(p)
            return out[:n]

        xi, bench = ids(d.get("xi"), 11), ids(d.get("b"), 4)
        if not xi:
            return None
        xp = {}
        for k, v in (d.get("x") or {}).items() if isinstance(d.get("x"), dict) else []:
            if str(k).isdigit() and int(k) in known and num(v, -20, 80):
                xp[int(k)] = float(v)
        tr = []
        for t in d.get("tr") if isinstance(d.get("tr"), list) else []:
            if (isinstance(t, list) and len(t) == 3 and all(is_int(z) for z in t) and 1 <= t[0] <= 38
                    and t[1] in known and t[2] in known):
                tr.append(t)
        return {
            "n": str(d.get("n") or "")[:40],
            "g": d["g"] if is_int(d.get("g")) and 1 <= d["g"] <= 38 else None,
            "xi": xi, "b": bench,
            "c": d.get("c") if d.get("c") in xi else None,
            "vc": d.get("vc") if d.get("vc") in xi else None,
            "x": xp,
            "t": float(d["t"]) if num(d.get("t"), -50, 400) else None,
            "h": d["h"] if is_int(d.get("h")) and 0 <= d["h"] <= 15 else 0,
            "tr": tr[:20],
            "in": ids(d.get("in"), 15),
        }
    except Exception:  # noqa: BLE001 - a broken or hostile link is simply not a plan
        return None


# --------------------------------------------------------------------------- share window (runs in the browser)

def widget_html(svg: str, query: str, filename: str, text: str, pal: dict, can_send: bool = True) -> str:
    """Preview of the picture plus buttons. The browser draws the SVG onto a canvas to make the PNG.

    query: the part after '?' of the link (the site's own address is added in the browser). can_send: show the
    link buttons (a friend opening a shared plan only gets the download)."""
    d = json.dumps({"svg": svg, "q": query, "file": filename, "text": text, "send": can_send}).replace("</", "<\\/")
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
:root{{--bg:{pal["panel"]};--line:{pal["line"]};--text:{pal["text"]};--mute:{pal["mute"]};--acc:{pal["acc"]};
--ink:{pal["acc_ink"]}}}
*{{box-sizing:border-box}} [hidden]{{display:none!important}}
body{{margin:0;font-family:{FONT};color:var(--text);background:transparent}}
.wrap{{display:flex;flex-direction:column;align-items:center;gap:12px}}
img{{width:100%;max-width:400px;border-radius:14px;border:1px solid var(--line);display:block}}
.row{{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;width:100%}}
button{{font:600 14px {FONT};padding:9px 14px;border-radius:10px;border:1px solid var(--line);background:var(--bg);
color:var(--text);cursor:pointer;display:inline-flex;align-items:center;gap:7px}}
button:hover{{border-color:var(--acc)}} button.main{{background:var(--acc);color:var(--ink);border-color:var(--acc)}}
input{{width:100%;max-width:400px;font:13px {FONT};padding:8px 10px;border-radius:9px;border:1px solid var(--line);
background:var(--bg);color:var(--mute)}}
.msg{{font-size:13px;color:var(--acc);min-height:18px}}
</style></head><body><div class="wrap">
<img id="prev" alt="Your plan as a picture">
<div class="row">
  <button id="share" class="main" hidden>Share…</button>
  <button id="dl">Download image</button>
  <button id="copy" hidden>Copy link</button>
  <button id="wa" hidden>WhatsApp</button>
</div>
<input id="link" readonly hidden>
<div class="msg" id="msg"></div>
</div><script>
const D = {d};
const $ = id => document.getElementById(id);
const svgUrl = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(D.svg);
$("prev").src = svgUrl;
let origin = "";
try {{ origin = window.parent.location.origin; }} catch (e) {{ origin = location.origin; }}
const link = origin + "/?" + D.q;
const say = t => {{ $("msg").textContent = t; setTimeout(() => {{ if ($("msg").textContent === t) $("msg").textContent = ""; }}, 3500); }};

async function png() {{
  const img = new Image();
  img.src = svgUrl;
  await img.decode();
  const c = document.createElement("canvas");
  c.width = {W}; c.height = {H};
  c.getContext("2d").drawImage(img, 0, 0, {W}, {H});
  return await new Promise(r => c.toBlob(r, "image/png"));
}}
async function download() {{
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await png());
  a.download = D.file;
  document.body.appendChild(a); a.click(); a.remove();
  say("Image saved");
}}
$("dl").onclick = () => download().catch(e => say("Couldn't make the image: " + e));

if (D.send) {{
  $("link").value = link; $("link").hidden = false; $("copy").hidden = false; $("wa").hidden = false;
  $("copy").onclick = async () => {{
    try {{ await navigator.clipboard.writeText(link); }}
    catch (e) {{ $("link").select(); document.execCommand("copy"); }}
    say("Link copied");
  }};
  $("wa").onclick = () => window.open("https://wa.me/?text=" + encodeURIComponent(D.text + " " + link), "_blank");
  // The phone's share sheet (picture + link together) works only where the page is allowed to use it.
  const allowed = !(document.featurePolicy && document.featurePolicy.allowsFeature
                    && !document.featurePolicy.allowsFeature("web-share"));
  if (navigator.share && navigator.canShare && allowed) {{
    $("share").hidden = false;
    $("share").onclick = async () => {{
      try {{
        const file = new File([await png()], D.file, {{type: "image/png"}});
        const data = {{files: [file], text: D.text + " " + link}};
        if (navigator.canShare(data)) await navigator.share(data);
        else await navigator.share({{text: D.text, url: link}});
      }} catch (e) {{
        if (e && e.name === "AbortError") return;
        $("share").hidden = true;
        say("Sharing isn't available here: use Download image and Copy link.");
      }}
    }};
  }}
}}
</script></body></html>"""


# --------------------------------------------------------------------------- picture

def _w(text: str, size: float, bold: bool = True) -> float:
    """Rough text width (no font metrics available when the SVG is drawn)."""
    return len(text) * size * (0.6 if bold else 0.54)


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _t(x, y, text, size, fill, weight=700, anchor="start", extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
            f'text-anchor="{anchor}" {extra}>{html.escape(str(text))}</text>')


def _player(uid, cx, cy, p, size, cap, vice, new, pal, bench=False):
    """Shirt, badges, points and name for one player, centred on (cx, cy)."""
    s = size
    shirt = pitch.shirt_svg(uid, p["team"], p["team_id"], p["pos"] == "GKP").replace(
        'class="shirt-svg"', f'x="{cx - s / 2:.1f}" y="{cy - s * 0.66:.1f}" width="{s}" height="{s}"')
    out = [f'<g filter="url(#shadow)">{shirt}</g>']
    bx, by = cx - s * 0.42, cy - s * 0.6
    if cap or vice:
        fill = "#ffd60a" if cap else "#eef1f5"
        out.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{s * 0.16:.1f}" fill="{fill}" stroke="#111" '
                   f'stroke-width="3"/>')
        out.append(_t(bx, by + s * 0.075, "C" if cap else "V", round(s * 0.2), "#111", 800, "middle"))
    if new:
        nx = cx + s * 0.26
        out.append(f'<rect x="{nx:.1f}" y="{by - s * 0.1:.1f}" width="{s * 0.36:.1f}" height="{s * 0.2:.1f}" '
                   f'rx="{s * 0.06:.1f}" fill="{pal["acc"]}"/>')
        out.append(_t(nx + s * 0.18, by + s * 0.05, "IN", round(s * 0.14), pal["acc_ink"], 800, "middle"))
    xs = round(s * 0.32)
    xcol, stroke = (pal["text"], "") if bench else (
        "#fff", 'stroke="rgba(0,0,0,.7)" stroke-width="6" paint-order="stroke" stroke-linejoin="round"')
    out.append(_t(cx + s * 0.38, cy + s * 0.27, f'{p["xp"]:.1f}', xs, xcol, 800, "start", stroke))
    name = _cut(p["name"], 12)
    fs = round(s * (0.24 if not bench else 0.27))
    pw = _w(name, fs) + fs * 1.1
    ny = cy + s * 0.42
    out.append(f'<rect x="{cx - pw / 2:.1f}" y="{ny:.1f}" width="{pw:.1f}" height="{fs * 1.55:.1f}" rx="{fs * 0.35:.1f}" '
               f'fill="{"#d5dbe4" if bench else "#f7f8fa"}"/>')
    out.append(_t(cx, ny + fs * 1.1, name, fs, "#111", 700, "middle"))
    if p.get("opp") and not bench:
        out.append(_t(cx, ny + fs * 1.55 + fs * 1.05, _cut(p["opp"], 16), round(fs * 0.82), "rgba(255,255,255,.88)",
                      600, "middle", 'stroke="rgba(0,0,0,.35)" stroke-width="3" paint-order="stroke"'))
    return "".join(out)


def card_svg(plan: dict, info: dict, link_host: str = "pitchwise.streamlit.app") -> str:
    """plan: as from `decode` (or built the same way). info: pid -> {name, team, team_id, pos, opp}."""
    pal = ui.PALETTES["dark"]
    gw = plan.get("g")
    known = lambda ps: [p for p in ps if p in info]  # noqa: E731
    xi, bench = known(plan["xi"]), known(plan["b"])
    pp = {p: {**info[p], "xp": plan["x"].get(p, 0.0)} for p in xi + bench}
    total = plan.get("t")
    if total is None:
        total = sum(pp[p]["xp"] for p in xi) + (pp[plan["c"]]["xp"] if plan.get("c") in pp else 0) - 4 * plan["h"]
    new = set(plan.get("in", []))
    gw_tr = [t for t in plan["tr"] if t[0] == gw]

    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
         f'font-family="{FONT}">',
         '<defs>'
         f'<radialGradient id="glow" cx="0.85" cy="0.02" r="0.7"><stop offset="0" stop-color="{pal["acc"]}" '
         f'stop-opacity=".16"/><stop offset="1" stop-color="{pal["acc"]}" stop-opacity="0"/></radialGradient>'
         '<filter id="shadow" x="-30%" y="-30%" width="160%" height="160%"><feDropShadow dx="0" dy="6" '
         'stdDeviation="6" flood-color="#000" flood-opacity=".38"/></filter>'
         '<clipPath id="pitch"><rect x="56" y="262" width="968" height="720" rx="26"/></clipPath>'
         '</defs>',
         f'<rect width="{W}" height="{H}" fill="{pal["bg"]}"/><rect width="{W}" height="{H}" fill="url(#glow)"/>']

    # Header: logo, name, gameweek and expected points.
    o.append(f'<g transform="translate(56,50)">{icons.logo_svg(pal["acc"], pal["acc_ink"], 60)}</g>')
    o.append(_t(132, 92, "Pitchwise", 32, pal["text"], 800))
    tag = f"GW{gw} PLAN" if gw else "PLAN"
    tw = _w(tag, 22) + 40
    o.append(f'<rect x="{1024 - tw:.1f}" y="54" width="{tw:.1f}" height="48" rx="24" fill="rgba({pal["acc_rgb"]},.14)" '
             f'stroke="{pal["acc"]}" stroke-width="2"/>')
    o.append(_t(1024 - tw / 2, 86, tag, 22, pal["acc"], 800, "middle", 'letter-spacing="1.5"'))
    o.append(_t(56, 192, _cut(plan.get("n") or "My team", 18), 56, pal["text"], 800))
    sub = [f"GW{gw}" if gw else "", f"{len(gw_tr)} transfer{'s' if len(gw_tr) != 1 else ''}" if gw_tr else "no transfers"]
    if plan["h"]:
        sub.append(f"−{4 * plan['h']} hit")
    o.append(_t(56, 236, " · ".join(x for x in sub if x), 26, pal["mute"], 600))
    o.append(_t(1024, 196, f"{total:.1f}", 76, pal["acc"], 800, "end"))
    o.append(_t(1024, 236, "EXPECTED PTS", 20, pal["mute"], 700, "end", 'letter-spacing="2"'))

    # Pitch: stripes, lines, then the line-up row by row (keeper at the top, as in the app).
    o.append('<g clip-path="url(#pitch)">')
    for i in range(12):
        o.append(f'<rect x="56" y="{262 + i * 60}" width="968" height="60" '
                 f'fill="{pitch.PAL_DEFAULT["grass1"] if i % 2 == 0 else pitch.PAL_DEFAULT["grass2"]}"/>')
    line = 'fill="none" stroke="rgba(255,255,255,.38)" stroke-width="3"'
    o.append(f'<rect x="74" y="280" width="932" height="684" rx="6" {line}/>'
             f'<rect x="317" y="280" width="446" height="150" {line}/><rect x="443" y="280" width="194" height="56" {line}/>'
             f'<path d="M466 430 A86 86 0 0 0 614 430" {line}/><circle cx="540" cy="964" r="110" {line}/>')
    o.append('</g>')
    rows = [[p for p in xi if pp[p]["pos"] == ps] for ps in ("GKP", "DEF", "MID", "FWD")]
    for r, (row, cy) in enumerate(zip(rows, (350, 526, 702, 878))):  # 176 apart: labels clear the row below
        row = sorted(row, key=lambda p: -pp[p]["xp"])
        for i, p in enumerate(row):
            cx = 56 + 968 * (i + 0.5) / len(row)
            o.append(_player(f"r{r}{i}", cx, cy, pp[p], 96, p == plan.get("c"), p == plan.get("vc"), p in new, pal))

    # Bench.
    o.append(f'<rect x="56" y="1002" width="968" height="164" rx="22" fill="{pal["panel"]}" stroke="{pal["line"]}" '
             f'stroke-width="2"/>')
    o.append(_t(84, 1036, "BENCH", 18, pal["mute"], 800, "start", 'letter-spacing="2"'))
    for i, p in enumerate(bench):
        cx = 56 + 968 * (i + 0.5) / 4 - 14  # a little left of centre: the points sit to the right
        o.append(_player(f"b{i}", cx, 1092, pp[p], 70, False, False, p in new, pal, bench=True))

    # Transfers in the plan (this week first), up to four.
    o.append(f'<rect x="56" y="1184" width="968" height="118" rx="22" fill="{pal["panel"]}" stroke="{pal["line"]}" '
             f'stroke-width="2"/>')
    o.append(_t(84, 1218, "TRANSFERS", 18, pal["mute"], 800, "start", 'letter-spacing="2"'))
    trs = sorted(plan["tr"], key=lambda t: (t[0] != gw, t[0]))
    if not trs:
        o.append(_t(84, 1262, "No transfers planned", 26, pal["mute"], 600))
    for k, (g, out_p, in_p) in enumerate(trs[:4]):  # two columns, two rows
        x, y = 84 + (k % 2) * 470, 1256 + (k // 2) * 32
        nm_o = _cut(info.get(out_p, {}).get("name", "?"), 12)
        nm_i = _cut(info.get(in_p, {}).get("name", "?"), 12)
        o.append(f'<text x="{x}" y="{y}" font-size="24" font-weight="700">'
                 f'<tspan fill="{pal["mute"]}">GW{g}  </tspan><tspan fill="{pal["neg"]}">{html.escape(nm_o)}</tspan>'
                 f'<tspan fill="{pal["mute"]}"> → </tspan><tspan fill="{pal["acc"]}">{html.escape(nm_i)}</tspan></text>')
    if len(trs) > 4:
        o.append(_t(996, 1218, f"+{len(trs) - 4} more", 20, pal["mute"], 700, "end"))

    o.append(_t(540, 1334, f"Planned on {link_host}", 22, pal["mute"], 600, "middle"))
    o.append("</svg>")
    return "".join(o)
