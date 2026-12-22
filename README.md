# Pitchwise

An FPL planner with nothing behind a paywall. Every input can be edited: minutes, xG/xA per 90, bonus,
clean-sheet chances, team strength, plus bookmaker odds for clean sheets, scorers and assisters, which it can
also fetch automatically. Made by Doruk Çelik. Not affiliated with the Premier League or Fantasy Premier League.

## Run on your computer

Double-click `start.bat`, or:

```
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

It opens at http://localhost:8501.

## Tabs

- **Lineup:** your team on a pitch. Click a player for captain / vice, lock / ban (used by the Solver for that
  gameweek), transfers with the points difference for every week, and expected minutes. Drag a player onto
  another (or use SUB) to substitute. Free transfers, hits and the bank update as you plan. The Solver's plan
  can be shown here too. **Share** makes a picture of the gameweek's team and your planned transfers (download it,
  or send it from your phone) and a link that opens the plan on the site; the plan travels inside the link
  (`?plan=…`), so nothing is stored, and opening it doesn't change the friend's own saved team.
- **Projections:** expected points per gameweek for every player, with a per-fixture breakdown.
- **Fixtures:** auto odds, clean-sheet sliders per match, an Odds button to type clean-sheet prices, and a fixture
  ticker.
- **Players:** sliders for minutes, xG/90, xA/90 and bonus/90, scorer and assist odds per gameweek, and tables
  for editing many players at once.
- **Teams:** attack and defence ratings, with sliders to adjust them.
- **Solver:** multi-gameweek transfer plan (free transfers, hits, budget, Wildcard, Free Hit, Bench Boost and
  Triple Captain, locks and bans), with:
  - **Presets for risk and disruption:** Balanced, Differentials, Consistent, No surprises, Roll more, or your
    own. Risk trades steady points for upside; disruption sets how much later weeks count and what a banked free
    transfer is worth.
  - **Rules:** "Must have at least 2 DEF under £5.0m in GW13–GW15", "Prefer at least 2 players on penalties,
    worth 2 pts per GW", "Must not buy GKP until GW16". Must rules are hard; Prefer rules add points.
  - **Chip suggestions:** best week for each chip you still have, with the expected gain.
  - **Plan report** (also for your own plan on the pitch): template % and swing vs the field, key bets for and
    against, swing by club, points per GW vs the field, weak spots, what each transfer adds, free transfer and
    bank pressure, autosub risk, points DNA and a fixture-strength matrix.
- **Leagues:** rival analysis for any of your classic leagues: standings with projections and the chance each
  rival beats you, chips left, threats and edges by league ownership, and head to head with any rival.
  Rivals' teams are as of the last deadline, because FPL hides new transfers until then.
  During a gameweek it opens on the **live table**: everyone's points and league rank right now, with provisional
  bonus (from minute 30), captains, chips, hits, automatic substitutions and the vice-captain worked out by FPL's
  rules. It updates by itself every minute around matches; click a team for its players' points. After the
  gameweek the same view shows the result. The calculation (`fpl/live.py`) matched FPL's official points for all
  240 line-ups of 60 managers in GW13-16.

## Auto odds (The Odds API)

- **Match odds:** 1X2 and over/under prices, made margin-free, median across bookmakers, then a Poisson fit
  gives each side's expected goals and so the clean-sheet chances.
- **Scorer and assist odds:** from US bookmakers (the only ones The Odds API has for football player props).
- **Your entries win:** odds or CS% you type yourself always replace fetched odds.
- Locally, paste a free key from https://the-odds-api.com in **Fixtures** (saved in `data/odds_api_key.txt`).

## Put it online for friends (Streamlit Community Cloud, free)

1. Put this folder in a GitHub repository (private is fine). `.gitignore` keeps out your local edits, caches
   and any key.
2. Go to https://share.streamlit.io, sign in with GitHub, choose **Create app**, pick the repository and
   `app.py`, and pick Python 3.11 or 3.12.
3. Under **Advanced settings → Secrets**, paste:

   ```toml
   PITCHWISE_WEB = "1"
   ODDS_API_KEY = "your key from the-odds-api.com"
   ADMIN_PASSWORD = "a password only you know"
   ```

4. Deploy and share the link. A link with `?team=1234567` opens that team directly.

How the website behaves:

- Each visitor's edits (team ID, overrides, planned transfers, settings) are saved in their own browser, so
  friends never see or overwrite each other's work.
- Match odds refresh for everyone with your key at most twice a day (about 8 credits a day of the free 500 a
  month). Type the owner password in **Fixtures → Setup** to fetch scorer and assist odds too. Friends can paste
  their own key there; it stays in their browser.
- The free server sleeps after 12 hours without visitors; waking it takes about 30 seconds. To prevent that,
  GitHub opens the site in a real browser every 4 hours (`.github/workflows/keep-awake.yml`, which runs
  `tools/keep_awake.py`; put your own address there). GitHub emails you if the site doesn't come up. It turns the
  schedule off after 60 days without a change in the repository: switch it back on in the **Actions** tab.
- If the FPL site ever refuses requests from the server, the app shows an error; running it locally always works.

## Look

- No sidebar: first-time visitors get a welcome page with one box for their FPL team ID. After that a slim bar
  under the header holds **Team**, the planning horizon, **Model** (model settings), **Refresh** and the theme.
- Two themes in the Midnight & Mint palette (dark and light). Switch with **Auto / Dark / Light** in the bar.
  The page reloads when you switch; your edits are kept.
- The app's own vector icons (`fpl/icons.py`), no emojis.

## Data

- Data comes from the public FPL API (no login) and is cached in `data/cache/`.
- Locally your edits are saved in `data/overrides.json`. Delete that file to start fresh.
- Selling prices and free transfers are estimated from your public transfer history. Free transfers follow
  FPL's rules: +1 per gameweek up to 5, and a Wildcard or Free Hit week keeps your banked transfers as they
  were, without adding one. Transfers you've already made for the coming gameweek aren't public until the
  deadline, so plan them on the pitch (or in Solver).
- Past seasons: `fpl/priors.csv` holds every player's minutes, xG and xA from the last two seasons (the
  latest counts fully, the one before half), keyed by FPL's player code, which stays the same across seasons.
  They're added to this season's numbers, worth at most 900 minutes (Model → Past seasons), so new arrivals
  and players with few minutes start from their own record instead of the position average. To rebuild it,
  put the season folders of the public vaastav/Fantasy-Premier-League dataset (`merged_gw.csv`,
  `players_raw.csv`) in `data/history/<season>/` and run `python tools/build_priors.py 2024-25 2025-26`.
