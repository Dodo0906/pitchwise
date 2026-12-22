# Pitchwise

A free planner for [Fantasy Premier League](https://fantasy.premierleague.com) (FPL). It projects points for every player, finds the best transfers for the coming weeks, and lets you change every number the projections are built on.

**Try it: [pitchwise.streamlit.app](https://pitchwise.streamlit.app/)**. You only need your FPL team ID, with no login or password.

![Lineup tab: a team on the pitch with expected points for each player](docs/lineup.webp)

## What it does

- **Plan on the pitch.** Make transfers, substitutions and captain choices, and see how each one changes your points in every gameweek.
- **Project points.** Every player gets expected points per gameweek, split into goals, assists, clean sheets, bonus and more.
- **Find the best plan.** The solver plans transfers and chips several weeks ahead, within your budget, free transfers and own rules, such as "must have two defenders under £5.0m".
- **Edit anything.** Change minutes, xG, xA, clean-sheet chances and team strength, or bring in bookmaker odds.
- **Follow your leagues.** See the live table during a gameweek, and the chance that each rival finishes above you.
- **Share a plan** as a picture or a link.

| Projections | Solver plan |
|---|---|
| ![Table of expected points per player and gameweek](docs/projections.webp) | ![Six-gameweek transfer plan with a report](docs/solver.webp) |

## How it works

1. **Team strength:** a Poisson model fits each team's attack and defence to recent match xG and goals. Bookmaker odds for upcoming matches can be added.
2. **Match goals:** the ratings give the expected goals for both sides of every fixture, and from those the clean-sheet chances.
3. **Players:** expected minutes come from recent gameweeks and injury news. Each player's xG and xA per 90 is pulled towards their past seasons and the average for their position, so a few good games don't distort it.
4. **Points:** the official FPL scoring rules turn all of this into expected points per fixture.
5. **Transfers:** a mixed-integer program picks the squad, line-up, captain, transfers and chips for all weeks at once.

The live league table works out provisional bonus, automatic substitutions and the vice-captain by itself. It matched FPL's official points for all 240 line-ups of 60 managers in gameweeks 13–16.

## Run it on your computer

Tested with Python 3.11.

```sh
git clone https://github.com/Dodo0906/pitchwise.git
cd pitchwise
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

It opens at http://localhost:8501. On Windows you can double-click `start.bat` instead.

To host your own copy, set up bookmaker odds or rebuild the past-season data, see [docs/setup.md](docs/setup.md).

## Code

| | |
|---|---|
| `app.py` | The Streamlit app |
| `fpl/model.py` | Projection model |
| `fpl/optimizer.py` | Transfer solver (PuLP and CBC) |
| `fpl/odds.py` | Bookmaker odds |
| `fpl/live.py`, `fpl/rivals.py` | Live league table and rival analysis |
| `fpl/components/` | The interactive pitch |

Built with Python, Streamlit, pandas, SciPy and PuLP.

## Credits

Made by [Doruk Çelik](https://doruk.cfd). Data comes from the public FPL API, [The Odds API](https://the-odds-api.com) and the [vaastav/Fantasy-Premier-League](https://github.com/vaastav/Fantasy-Premier-League) dataset. Not affiliated with the Premier League or Fantasy Premier League.
