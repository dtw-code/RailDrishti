# RailDrishti

Will you reach the gate on time?

RailDrishti works backwards from the moment you *must* arrive — an exam gate, an
interview, a flight — and tells you which train will actually get you there,
given that train's own record and the fog forecast along its route.

Built for AWS Winter Hacks, 17–20 Dec 2026.

**The full build plan, with research findings and checkpoints, is in
[PLAN.md](PLAN.md). Read that first.**

## Setup

```powershell
py -3.11 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Checkpoints

Run these in order. Each one gates the next.

```powershell
.\.venv\Scripts\python.exe scripts\00_setup_check.py
```

Verifies the toolchain and — importantly — that the Open-Meteo host you are
using actually serves `visibility`. The ERA5 archive API does not, and reaching
for it would silently remove the fog signal from the whole project.

```powershell
.\.venv\Scripts\python.exe scripts\01_check_fog_variable.py
```

Shows the winter visibility distribution for Delhi and Kanpur, so you can see
the fog variable has real dynamic range before modelling on it.

```powershell
.\.venv\Scripts\python.exe scripts\03_fog_signal.py
```

**Checkpoint C4 — the gate the project turns on.** Does low visibility along the
route actually predict a worse arrival at Delhi? Downloads the rail history on
first run, so give it time.

## Data and attribution

- Rail history: [pjay-in/indian-railways-delays](https://huggingface.co/datasets/pjay-in/indian-railways-delays)
  — CC BY 4.0 (repo tag); the `2025-02-08_2026-02-07` config is derived from
  work by `rxydenxd` published under MIT.
- Weather: [Open-Meteo](https://open-meteo.com/) — CC BY 4.0. Visibility and
  fog features come from the historical-forecast and forecast APIs.
- Live rail: [RailRadar API](https://railradar.in/docs) — free tier,
  500 requests/month.
- Station coordinates: [datameet/railways](https://github.com/datameet/railways) — CC0.

Fog figures are model estimates, not measurements. The UI says so too.
