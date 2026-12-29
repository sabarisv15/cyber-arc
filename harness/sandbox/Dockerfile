FROM ubuntu:26.04

ARG OPENCODE_INSTALL_MODE=online

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=4 \
    OPENBLAS_NUM_THREADS=4 \
    OPENCODE_LOG_LEVEL=ERROR \
    OPENCODE_SESSION_ROOT=/tmp/opencode-sessions \
    OPENCODE_SESSION_BWRAP=auto \
    CYBERARC_PG_HOST=127.0.0.1 \
    CYBERARC_PG_PORT=5432 \
    CYBERARC_PG_DB=cyberarc \
    CYBERARC_PG_LOCAL_CLUSTER=1 \
    CYBERARC_PG_DATA_DIR=/home/user/.local/share/cyberarc/pgdata \
    CYBERARC_PG_SOCKET_DIR=/home/user/.local/share/cyberarc/pgrun \
    CYBERARC_OUTPUT_ROOT=/home/user/.local/share/cyberarc/outputs \
    CYBERARC_ENV_FILE=/home/user/.config/opencode/cyberarc-pg.env \
    CYBERARC_PADDLEOCRVL_SERVICE_URL=http://127.0.0.1:8119 \
    CYBERARC_VLM_FALLBACK_URL=http://127.0.0.1:8080/v1 \
    CYBERARC_VLM_FALLBACK_KEY=arcnave-local \
    CYBERARC_VLM_FALLBACK_MODEL=muse-glimmer-1.5 \
    HOME=/home/user \
    PATH="/home/user/.opencode/bin:/home/user/.local/bin:/usr/local/bin:/usr/bin:/bin"

# 1. Exact verified sandbox packages + Local PostgreSQL (FR-14.1, Sec 16 loopback-only)
RUN apt-get update && apt-get install -y --no-install-recommends \
    bubblewrap \
    ca-certificates \
    curl \
    fonts-noto-core \
    fonts-noto-extra \
    ghostscript \
    libcairo2 \
    libgl1 \
    libglib2.0-0 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libreoffice-calc \
    libreoffice-core \
    libreoffice-writer \
    nodejs \
    npm \
    pandoc \
    poppler-utils \
    postgresql \
    postgresql-client \
    python3 \
    python3-pip \
    qpdf \
    ripgrep \
    sqlite3 \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# 2. Non-root user matching verified sandbox path layout + Cyber-Arc PostgreSQL directories
RUN useradd -m -s /bin/bash user \
    && mkdir -p \
      /home/user/.config/opencode/commands \
      /home/user/.config/opencode/db \
      /home/user/.config/opencode/plugins \
      /home/user/.config/opencode/skills \
      /home/user/.local/share/cyberarc/pgdata \
      /home/user/.local/share/cyberarc/pgrun \
      /home/user/.local/share/cyberarc/outputs \
      /home/user/.opencode/bin \
      /home/user/workspace

# 3. Install pinned Python packages (including psycopg[binary] + bcrypt)
COPY specs/requirements-core.txt /tmp/requirements-core.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements-core.txt \
    && rm -f /tmp/requirements-core.txt

# 4. Copy Cyber-Arc Harness config, PostgreSQL schema, plugins, skills, and sandbox launchers
COPY config/AGENTS.md /home/user/.config/opencode/AGENTS.md
COPY config/commands/ /home/user/.config/opencode/commands/
COPY config/opencode.muse15.jsonc /home/user/.config/opencode/opencode.jsonc
COPY config/opencode.muse15.jsonc /home/user/.config/opencode/opencode.muse15.jsonc
COPY db/ /home/user/.config/opencode/db/
COPY plugins/ /home/user/.config/opencode/plugins/
COPY skills/ /home/user/.config/opencode/skills/
COPY sandbox/init-postgres.sh /usr/local/bin/cyberarc-init-postgres
COPY sandbox/run-chat.sh /usr/local/bin/cyberarc-chat
COPY sandbox/run-server.sh /usr/local/bin/cyberarc-server
COPY specs/serve-local-models.sh /usr/local/bin/cyberarc-serve-models

RUN chmod +x \
      /usr/local/bin/cyberarc-init-postgres \
      /usr/local/bin/cyberarc-chat \
      /usr/local/bin/cyberarc-server \
      /usr/local/bin/cyberarc-serve-models \
    && ln -sf /usr/local/bin/cyberarc-chat /usr/local/bin/opencode-chat \
    && ln -sf /usr/local/bin/cyberarc-server /usr/local/bin/opencode-server \
    && find /home/user/.config/opencode/skills -type f -name "*.py" -exec chmod +x {} + \
    && chown -R user:user /home/user

USER user
WORKDIR /home/user/workspace

# 5. Install the runtime CLI: version-pinned release archive, SHA-256 verified against
#    sandbox/opencode-cli.sha256 (never a script piped from the network).
#    Air-gapped builds: --build-arg OPENCODE_INSTALL_MODE=offline with the binary pre-copied to
#    /home/user/.opencode/bin/opencode in a derived image.
COPY --chown=user:user sandbox/install-opencode.sh sandbox/opencode-cli.sha256 /tmp/opencode-install/
RUN if [ "$OPENCODE_INSTALL_MODE" = "online" ]; then \
      bash /tmp/opencode-install/install-opencode.sh --dir /home/user/.opencode/bin \
      && /home/user/.opencode/bin/opencode --version; \
    else \
      test -x /home/user/.opencode/bin/opencode || (echo "ERROR: Place offline opencode binary at /home/user/.opencode/bin/opencode" >&2 && exit 1); \
    fi \
    && rm -rf /tmp/opencode-install

# 6. Pre-initialize dedicated local loopback PostgreSQL cluster & apply schema.sql inside the image
RUN /usr/local/bin/cyberarc-init-postgres --local-cluster

CMD ["/bin/bash"]
