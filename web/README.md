# ArcNave web app

Local web version of ArcNave: create the administrator account, then the Administrator's Dashboard, user accounts,
audit log, anonymised export and model update. The investigation workspace for officers is not connected in this
preview; its backend APIs remain and are covered by the API test. No AI model is connected.

## Start

Needs PostgreSQL server binaries (tested with 18), Python 3.14, Tesseract with `eng` and `tam`.

    pip install -r requirements.txt
    ./start.sh            # PostgreSQL on 127.0.0.1:5433, app on http://localhost:8000

Data lives in `data/` (git-ignored). Delete it (after stopping the server and database) to return to first run.
`PORT`, `CYBERARC_PG_PORT`, `CYBERARC_WEB_DATA` override the defaults.

Stop: Ctrl+C, then `/usr/lib/postgresql/*/bin/pg_ctl -D data/pgdata stop`.

## Layout

- `vendor/` unchanged copies of the harness scripts and schema
- `backend/app.py` thin API; `backend/cyber_ext.py` functions the harness lacks (to port to the repo)
- `frontend/` static files (no build step)
- `sample-evidence/`, `templates/` fictional sample data and templates

The session token is held only in page memory (header `X-Session-Token`): no cookies or web storage,
so it works inside a sandboxed iframe. Reloading the page signs you out.

## Tests

    tests/run.sh --slow                                # API tests on a throwaway instance (port 8001)
    python3 tests/browser_test.py URL SHOTDIR DATA_DIR  # needs a fresh instance and its data folder; uses Playwright
