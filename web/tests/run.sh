#!/usr/bin/env bash
# Fresh throwaway instance on port 8001 (its own database on 5434), then the API test.
cd "$(dirname "$0")/.."
export SEED_SAMPLE_TEMPLATES=1 CYBERARC_WEB_DATA=/tmp/cyberarc-test CYBERARC_PG_PORT=5434 CYBERARC_PG_SOCKET_DIR=/tmp/cyberarc-test-run PORT=8001
pkill -f "port 8001" ; /usr/lib/postgresql/*/bin/pg_ctl -D $CYBERARC_WEB_DATA/pgdata stop -m immediate >/dev/null 2>&1
rm -rf "$CYBERARC_WEB_DATA"; mkdir -p "$CYBERARC_WEB_DATA"
(set -m; ./start.sh >"$CYBERARC_WEB_DATA/server.log" 2>&1 &)
for i in $(seq 40); do curl -sf localhost:8001/api/state >/dev/null && break; sleep 0.5; done
(cd backend && python3 -c "
import json,app
out=[]
for r in (app.io_api,app.io_poll,app.admin_api):
    out+=[[m,x.path] for x in r.routes for m in x.methods]
json.dump(out,open('../tests/routes.json','w'))")
python3 tests/api_test.py http://127.0.0.1:8001 "$@"
