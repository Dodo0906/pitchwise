"""The app's own vector icons (24x24 line icons, drawn for this app) and its logo.

Icons are used as CSS masks, so they take the colour of the text around them and follow the theme.
"""
from __future__ import annotations

import base64

# Inner SVG markup for each icon (stroke-based; the stroke colour is set when the SVG is built).
PATHS = {
    "pitch": '<rect x="2.5" y="5" width="19" height="14" rx="2.2"/><path d="M12 5v14"/><circle cx="12" cy="12" r="2.6"/>'
             '<path d="M2.5 9h3v6h-3M21.5 9h-3v6h3"/>',
    # tabs
    "lineup": '<path d="M8.5 3.5 4 6 2.5 10.5l3.2 1.6L7.2 10.6V20.5h9.6V10.6l1.5 1.5 3.2-1.6L20 6l-4.5-2.5'
              'c-.6 1.6-1.9 2.5-3.5 2.5s-2.9-.9-3.5-2.5Z"/>',
    "projections": '<path d="M3.5 19.5h17"/><path d="m4.5 15 5-5 3.5 3.5 6.5-7"/><path d="M15 6.5h4.5V11"/>',
    "fixtures": '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>'
                '<path d="M7.5 14h2M11 14h2M14.5 14h2M7.5 17h2M11 17h2"/>',
    "players": '<circle cx="9" cy="8" r="3.5"/><path d="M3 20c.4-3.4 2.9-5.8 6-5.8 1.2 0 2.3.3 3.2.9"/>'
               '<path d="m15 20.5.5-2.7 4.8-4.8a1.6 1.6 0 0 1 2.2 2.2l-4.8 4.8-2.7.5Z"/>',
    "teams": '<path d="M12 3.2 19.5 6v5.6c0 4.4-3.1 7.9-7.5 9.2-4.4-1.3-7.5-4.8-7.5-9.2V6L12 3.2Z"/>'
             '<path d="M9 15v-3M12 15V9M15 15v-4.5"/>',
    "solver": '<circle cx="6" cy="18" r="2.3"/><circle cx="18" cy="6" r="2.3"/>'
              '<path d="M8.3 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.7"/>',
    "leagues": '<path d="M8 4h8v5.5a4 4 0 0 1-8 0V4Z"/><path d="M8 6H5.5a2.8 2.8 0 0 0 2.8 3.7M16 6h2.5a2.8 2.8 0 0 1-2.8 3.7"/>'
               '<path d="M12 13.5V17M8.5 20.5h7M9.5 17h5v3.5h-5z"/>',
    "help": '<circle cx="12" cy="12" r="8.8"/><path d="M9.6 9.4a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1.1.9-1.1 1.6v.3"/>'
            '<path d="M12 16.8v.1"/>',
    # sidebar and settings
    "idcard": '<rect x="3" y="5" width="18" height="14" rx="2.5"/><circle cx="9" cy="10.8" r="2.1"/>'
              '<path d="M5.8 16c.6-1.4 1.8-2.1 3.2-2.1s2.6.7 3.2 2.1M14.5 10h4M14.5 13.2h3"/>',
    "sliders": '<path d="M4 6.5h8.5M16.5 6.5H20M4 12h3M11 12h9M4 17.5h10.5M18.5 17.5H20"/>'
               '<circle cx="14.5" cy="6.5" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="16.5" cy="17.5" r="2"/>',
    "refresh": '<path d="M19.5 10.5A7.8 7.8 0 0 0 5.6 6.6L4 8.2M4 4v4.2h4.2"/>'
               '<path d="M4.5 13.5a7.8 7.8 0 0 0 13.9 3.9l1.6-1.6M20 20v-4.2h-4.2"/>',
    "download": '<path d="M12 3.5v11.5M7.5 10.5 12 15l4.5-4.5M4 16.5v2.5a1.5 1.5 0 0 0 1.5 1.5h13a1.5 1.5 0 0 0 1.5-1.5v-2.5"/>',
    "list": '<path d="M9.5 6.5H20M9.5 12H20M9.5 17.5H20M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01"/>',
    "ticket": '<path d="M3.5 7.5h17v3a1.8 1.8 0 0 0 0 3.6v3h-17v-3a1.8 1.8 0 0 0 0-3.6v-3Z"/>'
              '<path d="M15 7.5v2M15 12v.1M15 14.5v2"/>',
    "undo": '<path d="M9 14.5 4 9.5l5-5"/><path d="M4 9.5h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    "spark": '<path d="M11 3.5 12.9 9l5.6 1.9-5.6 1.9L11 18.5l-1.9-5.7-5.6-1.9L9.1 9 11 3.5Z"/>'
             '<path d="M18.5 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7.7-1.8Z"/>',
    "key": '<circle cx="8" cy="15.5" r="4"/><path d="m10.8 12.7 8.7-8.7M16.5 7l2.5 2.5M14 9.5l2 2"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 5 5"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "table": '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M3.5 9.5h17M3.5 14.5h17M9.5 4.5v15"/>',
    "pencil": '<path d="m4 20 1-4.5L15.8 4.7a2.1 2.1 0 0 1 3 3L8 18.5 4 20Z"/><path d="m14 6.5 3 3"/>',
    # player inputs
    "clock": '<circle cx="12" cy="12" r="8.8"/><path d="M12 7v5.2l3.3 2"/>',
    "ball": '<circle cx="12" cy="12" r="8.8"/><path d="m12 8.3 3.4 2.4-1.3 4h-4.2l-1.3-4L12 8.3Z"/>'
            '<path d="M12 8.3V3.3M15.4 10.7l4.6-1.6M14.1 14.7l2.9 4M9.9 14.7l-2.9 4M8.6 10.7 4 9.1"/>',
    "assist": '<circle cx="6" cy="17.5" r="2.4"/><path d="M8.2 16 18 8.5"/><path d="M13.5 8h4.8v4.8"/>',
    "star": '<path d="m12 3.6 2.5 5.2 5.7.8-4.1 4 1 5.7L12 16.6l-5.1 2.7 1-5.7-4.1-4 5.7-.8L12 3.6Z"/>',
    "target": '<circle cx="12" cy="12" r="8.8"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.3"/>',
    "attack": '<path d="M13.5 3 5.5 13.5h6L10.5 21 18.5 10.5h-6L13.5 3Z"/>',
    "shield": '<path d="M12 3.2 19.5 6v5.6c0 4.4-3.1 7.9-7.5 9.2-4.4-1.3-7.5-4.8-7.5-9.2V6L12 3.2Z"/>',
    # leagues
    "alert": '<path d="M12 4 2.8 19.5h18.4L12 4Z"/><path d="M12 10v4.3M12 17v.1"/>',
    "gem": '<path d="M6.5 4.5h11L21 9.5 12 20 3 9.5l3.5-5Z"/><path d="M3 9.5h18M9.5 4.5 8.2 9.5 12 20l3.8-10.5-1.3-5"/>',
    "versus": '<path d="m4 4 10 10M20 4 10 14"/><path d="m7.5 13.5 3 3M16.5 13.5l-3 3M6 18l3-3M18 18l-3-3"/>'
              '<path d="M4 4h3M4 4v3M20 4h-3M20 4v3"/>',
    "info": '<circle cx="12" cy="12" r="8.8"/><path d="M12 11v5.3M12 7.8v.1"/>',
    # chips
    "wildcard": '<path d="M3 7.5h3.5c4.6 0 6.4 9 11 9H21M3 16.5h3.5c1.6 0 2.8-1.2 3.8-2.8M13.7 10.3c1-1.6 2.2-2.8 3.8-2.8H21"/>'
                '<path d="M18.5 5 21 7.5 18.5 10M18.5 14 21 16.5 18.5 19"/>',
    "freehit": '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 9"/><path d="M4.5 4.5V9H9"/><path d="M12 8.5V12l2.5 1.5"/>',
    "benchboost": '<path d="M3.5 12.5h17M5 12.5V9.5h14v3M6 12.5v6M18 12.5v6M3.5 16h17"/><path d="M12 7V3.5M10 5.5l2-2 2 2"/>',
    "triplecaptain": '<path d="M4 18.5h16"/><path d="M4.8 15.5 3.5 7.5l4.8 3.6L12 5.5l3.7 5.6 4.8-3.6-1.3 8H4.8Z"/>',
    "captain": '<circle cx="12" cy="12" r="8.8"/><path d="M14.8 9.2a4 4 0 1 0 0 5.6"/>',
    "lock": '<rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
    "ban": '<circle cx="12" cy="12" r="8.8"/><path d="m5.8 5.8 12.4 12.4"/>',
    "swap": '<path d="M7 4 3.5 7.5 7 11M3.5 7.5h13M17 13l3.5 3.5L17 20M20.5 16.5h-13"/>',
    "globe": '<circle cx="12" cy="12" r="8.8"/><path d="M3.2 12h17.6M12 3.2c2.4 2.4 3.6 5.3 3.6 8.8s-1.2 6.4-3.6 8.8'
             'c-2.4-2.4-3.6-5.3-3.6-8.8s1.2-6.4 3.6-8.8Z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2.8v2M12 19.2v2M2.8 12h2M19.2 12h2M5.5 5.5l1.4 1.4'
           'M17.1 17.1l1.4 1.4M5.5 18.5l1.4-1.4M17.1 6.9l1.4-1.4"/>',
    "moon": '<path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10Z"/>',
    "auto": '<rect x="3" y="4.5" width="18" height="12.5" rx="2"/><path d="M8.5 20.5h7M12 17v3.5"/>'
            '<path d="M12 7.5a3.3 3.3 0 0 0 0 6.6Z" fill="currentColor"/>',
}

CHIP_ICONS = {"wildcard": "wildcard", "freehit": "freehit", "bboost": "benchboost", "3xc": "triplecaptain"}


def svg(name: str, color: str = "#000", size: int = 24, stroke: float = 1.9) -> str:
    inner = PATHS[name].replace("currentColor", color)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{inner}</svg>')


def data_uri(name: str, color: str = "#000") -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg(name, color).encode()).decode()


def logo_svg(acc: str, ink: str, size: int = 40) -> str:
    """Rounded tile with a pitch outline and a ball: the app's logo."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 40 40">'
            f'<rect width="40" height="40" rx="11" fill="{acc}"/>'
            f'<g fill="none" stroke="{ink}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            f'<rect x="7.5" y="9" width="25" height="22" rx="3"/><path d="M20 9v22"/>'
            f'<path d="M7.5 15.5h4v9h-4M32.5 15.5h-4v9h4"/></g>'
            f'<circle cx="20" cy="20" r="4.2" fill="{ink}"/>'
            f'<circle cx="20" cy="20" r="1.7" fill="{acc}"/></svg>')


def logo_uri(acc: str, ink: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(logo_svg(acc, ink).encode()).decode()
