# my-stats

A personal dashboard. Each section is a **stat module**; the first one is
**Expenses**, read from the uk-agents Expenditure Tracker's SQLite ledger.

- Live: `http://<this-machine>:8081` (via Caddy in `~/apps/proxy`)
- Stack: FastAPI + a single static page (no JS libraries, hand-drawn SVG charts,
  light/dark), refreshes every 60 s.

## Expenses

Reads `expenses.db` (default `~/.local/share/uk-agents/expenses/expenses.db`,
override with `EXPENSES_DB`) **read-only** and shows:

- tiles: this month, last month, 12-month total
- bar chart: spending per month for the last 12 months (empty months show as €0)
- ranked bars: where the money went this month, per place (top 9 + "Other")

Undone expenses (`deleted_at` set) are excluded, matching the tracker's own totals.

## Adding a stat

1. Create `app/stats/<name>.py` with a subclass of `Stat` (see `app/stats/base.py`
   for the payload: `tiles`, `charts` of kind `bar` / `hbar`, `note`).
2. Register an instance in `REGISTRY` in `app/stats/__init__.py`.
3. Add a test in `tests/`. If the stat needs host data, mount it in
   `docker-compose.yml` and pass its path through an env var.

The page renders any registered stat automatically. Raise `StatUnavailable("…")`
when the source is missing: that section shows the message, the rest still loads.

## Run

```bash
uv run uvicorn app.main:app --reload --port 8090   # local dev
uv run pytest                                       # tests
~/apps/deploy.sh my-stats                           # on the server: pull + rebuild
```

Config lives in `.env` (copy `.env.example`, chmod 600; not committed).
