#!/usr/bin/env bash
# =============================================================================
# Cyber-Arc Local PostgreSQL Initializer (FR-13.2, FR-14.1, Section 16 Security)
#
# Configures a dedicated local PostgreSQL database strictly bound to 127.0.0.1
# and local Unix socket (NEVER accepts external network connections):
#   - Owner role : cyberarc_owner (DDL migrations only)
#   - App role   : cyberarc_app   (runtime role; audit_log INSERT+SELECT ONLY,
#                                  UPDATE/DELETE/TRUNCATE revoked + DB trigger)
#   - Database   : cyberarc
#   - Schema     : db/schema.sql
#
# Supports BOTH:
#   - System PostgreSQL service (Ubuntu / WSL2 / GCloud VM via sudo/postgres)
#   - Standalone local user cluster (Docker / unprivileged sandbox via pg_ctl)
#
# Usage:
#   bash sandbox/init-postgres.sh [--port 5432] [--db cyberarc] [--local-cluster]
# =============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCHEMA_FILE="$ROOT_DIR/db/schema.sql"
if [[ ! -f "$SCHEMA_FILE" && -f "${XDG_CONFIG_HOME:-$HOME/.config}/opencode/db/schema.sql" ]]; then
  SCHEMA_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/db/schema.sql"
fi
PG_PORT="${CYBERARC_PG_PORT:-5432}"
PG_DB="${CYBERARC_PG_DB:-cyberarc}"
PG_OWNER="${CYBERARC_PG_OWNER:-cyberarc_owner}"
PG_APP="${CYBERARC_PG_APP:-cyberarc_app}"
USE_LOCAL_CLUSTER="${CYBERARC_PG_LOCAL_CLUSTER:-0}"
PG_DATA_DIR="${CYBERARC_PG_DATA_DIR:-$HOME/.local/share/cyberarc/pgdata}"
PG_SOCK_DIR="${CYBERARC_PG_SOCKET_DIR:-$HOME/.local/share/cyberarc/pgrun}"
ENV_FILE="${CYBERARC_ENV_FILE:-$HOME/.config/opencode/cyberarc-pg.env}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PG_PORT="$2"; shift 2 ;;
    --db) PG_DB="$2"; shift 2 ;;
    --local-cluster) USE_LOCAL_CLUSTER=1; shift ;;
    --data-dir) PG_DATA_DIR="$2"; shift 2 ;;
    --socket-dir) PG_SOCK_DIR="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

if [[ ! -f "$SCHEMA_FILE" ]]; then
  echo "ERROR: Schema file not found at $SCHEMA_FILE" >&2
  exit 1
fi

# Locate PostgreSQL binaries (supports PG 15, 16, 17, 18 on Ubuntu/Debian)
PG_BIN_DIR=""
for candidate in /usr/lib/postgresql/*/bin /usr/bin; do
  if [[ -x "$candidate/initdb" && -x "$candidate/pg_ctl" ]]; then
    PG_BIN_DIR="$candidate"
  fi
done
if [[ -z "$PG_BIN_DIR" ]]; then
  echo "ERROR: PostgreSQL server binaries (initdb/pg_ctl) not found. Install 'postgresql' package first." >&2
  exit 1
fi

# Generate or reuse persistent local scram-sha-256 credentials (stored chmod 600)
mkdir -p "$(dirname "$ENV_FILE")" "$HOME/.local/share/cyberarc/outputs"
if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi
if [[ -z "${CYBERARC_PG_APP_PASSWORD:-}" ]]; then
  CYBERARC_PG_APP_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
fi
if [[ -z "${CYBERARC_PG_OWNER_PASSWORD:-}" ]]; then
  CYBERARC_PG_OWNER_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
fi

# Decide whether to manage a dedicated user-owned cluster or the system cluster.
# Dedicated user cluster works seamlessly in containers, WSL2, and sandboxed Linux
# without requiring systemd or root at runtime.
if [[ "$USE_LOCAL_CLUSTER" != "1" ]] && command -v pg_ctlcluster >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
  PG_VER="$(ls /etc/postgresql 2>/dev/null | sort -V | tail -n 1 || true)"
  if [[ -n "$PG_VER" && -d "/etc/postgresql/$PG_VER/main" ]]; then
    # Always enforce loopback 127.0.0.1 ONLY + no SQL case-data logging (FR-14.1, Sec 16)
    PG_CONF="/etc/postgresql/$PG_VER/main/postgresql.conf"
    PG_HBA="/etc/postgresql/$PG_VER/main/pg_hba.conf"
    sudo sed -i "s/^[#[:space:]]*listen_addresses.*/listen_addresses = '127.0.0.1'/" "$PG_CONF"
    sudo sed -i "s/^[#[:space:]]*port =.*/port = ${PG_PORT}/" "$PG_CONF"
    sudo sed -i "s/^[#[:space:]]*log_statement.*/log_statement = 'none'/" "$PG_CONF"
    # Allow scram-sha-256 over Unix socket for Cyber-Arc roles (enables --unshare-net Bubblewrap sandbox)
    if ! sudo grep -q "^local[[:space:]]\+${PG_DB}[[:space:]]\+${PG_APP}[[:space:]]" "$PG_HBA"; then
      TMP_HBA="$(mktemp)"
      {
        echo "# Cyber-Arc local Unix socket scram-sha-256 auth (for --unshare-net Bubblewrap sandbox)"
        echo "local   ${PG_DB}        ${PG_APP}                         scram-sha-256"
        echo "local   ${PG_DB}        ${PG_OWNER}                       scram-sha-256"
        sudo cat "$PG_HBA"
      } > "$TMP_HBA"
      sudo cp "$TMP_HBA" "$PG_HBA"
      sudo chown postgres:postgres "$PG_HBA"
      sudo chmod 640 "$PG_HBA"
      rm -f "$TMP_HBA"
    fi
    if pg_isready -h 127.0.0.1 -p "$PG_PORT" >/dev/null 2>&1; then
      CUR_LISTEN="$(sudo -u postgres psql -p "$PG_PORT" -tAc "SHOW listen_addresses;" 2>/dev/null | tr -d '[:space:]' || true)"
      if [[ "$CUR_LISTEN" != "127.0.0.1" ]]; then
        sudo pg_ctlcluster "$PG_VER" main restart >/dev/null 2>&1 || true
      else
        sudo pg_ctlcluster "$PG_VER" main reload >/dev/null 2>&1 || true
      fi
    else
      sudo pg_ctlcluster "$PG_VER" main start >/dev/null 2>&1 || true
    fi
    PG_SOCK_DIR="/var/run/postgresql"
  else
    USE_LOCAL_CLUSTER=1
  fi
elif ! pg_isready -h 127.0.0.1 -p "$PG_PORT" >/dev/null 2>&1; then
  USE_LOCAL_CLUSTER=1
fi

if [[ "$USE_LOCAL_CLUSTER" == "1" ]]; then
  mkdir -p "$PG_DATA_DIR" "$PG_SOCK_DIR"
  chmod 700 "$PG_DATA_DIR" "$PG_SOCK_DIR"
  if [[ ! -f "$PG_DATA_DIR/PG_VERSION" ]]; then
    echo "[cyberarc-pg] Initializing local PostgreSQL cluster at $PG_DATA_DIR (127.0.0.1:${PG_PORT})..."
    "$PG_BIN_DIR/initdb" \
      -D "$PG_DATA_DIR" \
      --encoding=UTF8 \
      --locale=C.UTF-8 \
      --auth-local=trust \
      --auth-host=scram-sha-256 \
      --data-checksums \
      --no-instructions >/dev/null

    cat >> "$PG_DATA_DIR/postgresql.conf" <<EOF

# --- Cyber-Arc Local Loopback-Only Configuration (FR-14.1, Sec 16) ---
listen_addresses = '127.0.0.1'
port = ${PG_PORT}
unix_socket_directories = '${PG_SOCK_DIR}'
password_encryption = scram-sha-256
shared_buffers = 256MB
work_mem = 32MB
maintenance_work_mem = 128MB
synchronous_commit = on
log_statement = 'none'
EOF

    cat > "$PG_DATA_DIR/pg_hba.conf" <<EOF
# TYPE  DATABASE        USER            ADDRESS                 METHOD
local   all             all                                     trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
EOF
  fi

  if ! "$PG_BIN_DIR/pg_ctl" -D "$PG_DATA_DIR" status >/dev/null 2>&1; then
    echo "[cyberarc-pg] Starting local PostgreSQL cluster on 127.0.0.1:${PG_PORT}..."
    "$PG_BIN_DIR/pg_ctl" -D "$PG_DATA_DIR" -l "$PG_DATA_DIR/postgres.log" \
      -o "-k ${PG_SOCK_DIR} -p ${PG_PORT} -h 127.0.0.1" start >/dev/null
  fi
  PSQL_ADMIN=(psql -h "$PG_SOCK_DIR" -p "$PG_PORT" -v ON_ERROR_STOP=1)
else
  PG_SOCK_DIR="/var/run/postgresql"
  PSQL_ADMIN=(sudo -u postgres psql -p "$PG_PORT" -v ON_ERROR_STOP=1)
fi

echo "[cyberarc-pg] Provisioning least-privilege roles (${PG_OWNER}, ${PG_APP}) and database (${PG_DB})..."
"${PSQL_ADMIN[@]}" -d postgres <<SQL >/dev/null
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${PG_OWNER}') THEN
    EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', '${PG_OWNER}', '${CYBERARC_PG_OWNER_PASSWORD}');
  ELSE
    EXECUTE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', '${PG_OWNER}', '${CYBERARC_PG_OWNER_PASSWORD}');
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${PG_APP}') THEN
    EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', '${PG_APP}', '${CYBERARC_PG_APP_PASSWORD}');
  ELSE
    EXECUTE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', '${PG_APP}', '${CYBERARC_PG_APP_PASSWORD}');
  END IF;
END
\$\$;
SQL

DB_EXISTS="$("${PSQL_ADMIN[@]}" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '${PG_DB}'" | tr -d '[:space:]')"
if [[ "$DB_EXISTS" != "1" ]]; then
  "${PSQL_ADMIN[@]}" -d postgres -c "CREATE DATABASE \"${PG_DB}\" OWNER \"${PG_OWNER}\" ENCODING 'UTF8';" >/dev/null
fi

"${PSQL_ADMIN[@]}" -d "$PG_DB" <<SQL >/dev/null
ALTER SCHEMA public OWNER TO "${PG_OWNER}";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO "${PG_APP}";
SQL

echo "[cyberarc-pg] Applying Cyber-Arc schema ($SCHEMA_FILE)..."
PGPASSWORD="${CYBERARC_PG_OWNER_PASSWORD}" psql \
  -h 127.0.0.1 -p "$PG_PORT" -U "$PG_OWNER" -d "$PG_DB" \
  -v ON_ERROR_STOP=1 -f "$SCHEMA_FILE" >/dev/null

echo "[cyberarc-pg] Enforcing least-privilege grants & append-only audit_log / generated_documents..."
PGPASSWORD="${CYBERARC_PG_OWNER_PASSWORD}" psql \
  -h 127.0.0.1 -p "$PG_PORT" -U "$PG_OWNER" -d "$PG_DB" \
  -v ON_ERROR_STOP=1 <<SQL >/dev/null
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "${PG_APP}";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "${PG_APP}";

-- PostgreSQL 18 (Sec 14.4.8): allow app role to run ANALYZE on evidence tables after bulk ingestion
GRANT MAINTAIN ON TABLE source_files, cdr_records, bank_transactions, caf_records, ipdr_records TO "${PG_APP}";

-- FR-13.2: Strictly append-only audit_log for application role
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_log FROM "${PG_APP}";
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_log FROM PUBLIC;
GRANT SELECT, INSERT ON TABLE audit_log TO "${PG_APP}";

-- FR-4.4: Strictly append-only versioned generated_documents for application role
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE generated_documents FROM "${PG_APP}";
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE generated_documents FROM PUBLIC;
GRANT SELECT, INSERT ON TABLE generated_documents TO "${PG_APP}";
SQL

# Persist runtime connection config (chmod 600, never logged)
DATABASE_URL="postgresql://${PG_APP}:${CYBERARC_PG_APP_PASSWORD}@127.0.0.1:${PG_PORT}/${PG_DB}"
cat > "$ENV_FILE" <<EOF
# Auto-generated by Cyber-Arc init-postgres.sh (loopback 127.0.0.1 only)
export CYBERARC_PG_HOST="127.0.0.1"
export CYBERARC_PG_PORT="${PG_PORT}"
export CYBERARC_PG_DB="${PG_DB}"
export CYBERARC_PG_OWNER="${PG_OWNER}"
export CYBERARC_PG_APP="${PG_APP}"
export CYBERARC_PG_OWNER_PASSWORD="${CYBERARC_PG_OWNER_PASSWORD}"
export CYBERARC_PG_APP_PASSWORD="${CYBERARC_PG_APP_PASSWORD}"
export CYBERARC_PG_SOCKET_DIR="${PG_SOCK_DIR}"
export CYBERARC_PG_DATA_DIR="${PG_DATA_DIR}"
export CYBERARC_PG_LOCAL_CLUSTER="${USE_LOCAL_CLUSTER}"
export CYBERARC_DATABASE_URL="${DATABASE_URL}"
EOF
chmod 600 "$ENV_FILE"

echo "[cyberarc-pg] Ready: postgresql://${PG_APP}@127.0.0.1:${PG_PORT}/${PG_DB} (loopback-only, scram-sha-256)"
echo "[cyberarc-pg] Socket dir : ${PG_SOCK_DIR}"
echo "[cyberarc-pg] Env file   : ${ENV_FILE} (mode 600)"
