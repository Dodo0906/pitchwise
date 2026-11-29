"""Build fpl/priors.csv: each player's xG and xA per 90 from past seasons, keyed by FPL's stable player code.

Source: the public vaastav/Fantasy-Premier-League dataset (download data/<season>/gws/merged_gw.csv and
players_raw.csv into data/history/<season>/). Run from the project folder:

    python tools/build_priors.py 2024-25 2025-26

Seasons listed later count more (the last one fully, each earlier one half as much as the next).
"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
seasons = sys.argv[1:] or ["2024-25", "2025-26"]
rows = []
for i, s in enumerate(seasons):
    w = 0.5 ** (len(seasons) - 1 - i)
    m = pd.read_csv(ROOT / "data" / "history" / s / "merged_gw.csv", encoding="utf-8", on_bad_lines="skip",
                    low_memory=False)
    pr = pd.read_csv(ROOT / "data" / "history" / s / "players_raw.csv", encoding="utf-8", low_memory=False)
    m["code"] = m["element"].map(pr.set_index("id")["code"])
    g = m.dropna(subset=["code"]).groupby("code")[["minutes", "expected_goals", "expected_assists"]].sum()
    rows.append(g.mul(w))
P = pd.concat(rows).groupby(level=0).sum()
P = P[P["minutes"] > 0]
out = pd.DataFrame({"code": P.index.astype(int), "minutes": P["minutes"].round(1),
                    "xg": P["expected_goals"].round(3), "xa": P["expected_assists"].round(3)})
out.to_csv(ROOT / "fpl" / "priors.csv", index=False)
print(f"wrote {len(out)} players from {', '.join(seasons)} to fpl/priors.csv")
