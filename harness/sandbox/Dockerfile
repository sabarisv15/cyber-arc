FROM ubuntu:26.04

ARG OPENCODE_INSTALL_MODE=online

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=4 \
    OPENBLAS_NUM_THREADS=4 \
    OPENCODE_LOG_LEVEL=ERROR \
    OPENCODE_SESSION_ROOT=/tmp/opencode-sessions \
    OPENCODE_SESSION_BWRAP=auto \
    OPENCODE_AUDIT_LOG=/tmp/opencode_audit.jsonl \
    HOME=/home/user \
    PATH="/home/user/.opencode/bin:/home/user/.local/bin:/usr/local/bin:/usr/bin:/bin"

# 1. System packages (document extraction, Tamil/English OCR, PDF rendering, office tools, Bubblewrap)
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
    python3 \
    python3-pip \
    qpdf \
    ripgrep \
    sqlite3 \
    tesseract-ocr \
    tesseract-ocr-tam \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# 2. Non-root user matching sandbox path layout
RUN useradd -m -s /bin/bash user \
    && mkdir -p /home/user/.config/opencode/commands /home/user/.config/opencode/plugins /home/user/.config/opencode/skills /home/user/.opencode/bin /home/user/.cache/rapid_doc/models /home/user/workspace

# 3. Install pinned Python packages
COPY specs/requirements-core.txt /tmp/requirements-core.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements-core.txt \
    && rm -f /tmp/requirements-core.txt

# 4. Copy OpenCode General Harness config, plugins, skills, and sandbox launchers
COPY config/AGENTS.md /home/user/.config/opencode/AGENTS.md
COPY config/commands/ /home/user/.config/opencode/commands/
COPY config/opencode.jsonc /home/user/.config/opencode/opencode.jsonc
COPY config/opencode.muse15.jsonc /home/user/.config/opencode/opencode.muse15.jsonc
COPY config/opencode.adaption.example.jsonc /home/user/.config/opencode/opencode.adaption.example.jsonc
COPY plugins/ /home/user/.config/opencode/plugins/
COPY skills/ /home/user/.config/opencode/skills/
COPY sandbox/run-chat.sh /usr/local/bin/opencode-chat
COPY sandbox/run-server.sh /usr/local/bin/opencode-server
COPY specs/vllm-gemma4-serving.sh /usr/local/bin/vllm-gemma4-serving.sh

RUN chmod +x \
      /usr/local/bin/opencode-chat \
      /usr/local/bin/opencode-server \
      /usr/local/bin/vllm-gemma4-serving.sh \
    && find /home/user/.config/opencode/skills -type f -name "*.py" -exec chmod +x {} + \
    && chown -R user:user /home/user

USER user
WORKDIR /home/user/workspace

# 5. Install ArcNave CLI (pass --build-arg OPENCODE_INSTALL_MODE=offline with pre-copied binary for air-gapped builds)
RUN if [ "$OPENCODE_INSTALL_MODE" = "online" ]; then \
      curl -fsSL https://opencode.ai/v2/install | bash; \
    else \
      test -x /home/user/.opencode/bin/opencode || (echo "ERROR: Place offline opencode binary at /home/user/.opencode/bin/opencode" >&2 && exit 1); \
    fi

CMD ["/bin/bash"]
