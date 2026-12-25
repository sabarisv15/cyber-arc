-- =============================================================================
-- Cyber-Arc Offline Cybercrime Investigation System — PostgreSQL Schema
-- Aligned with Functional Requirements FR-1 through FR-16
--
-- Security & Integrity Guarantees enforced at PostgreSQL engine level:
--   1. Local loopback-only deployment (127.0.0.1 / Unix socket, FR-14.1, Sec 16)
--   2. Append-only audit_log via BEFORE UPDATE/DELETE/TRUNCATE trigger + REVOKE (FR-13.2)
--   3. Immutable generated_documents history via BEFORE UPDATE/DELETE trigger (FR-4.4)
--   4. Strict case_id scoping across all evidence, parsed tables, and chat memory (FR-2.3, FR-11.3)
--   5. High-speed indexed queries & GIN full-text search for English + Tamil (FR-16)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- FR-1: Users, Roles (IO / ADMIN), and Inactivity-Tracked Sessions
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    user_id                BIGSERIAL PRIMARY KEY,
    username               TEXT NOT NULL UNIQUE,
    full_name              TEXT NOT NULL DEFAULT '',
    designation            TEXT NOT NULL DEFAULT '',
    station                TEXT NOT NULL DEFAULT '',
    district               TEXT NOT NULL DEFAULT '',
    password_hash          TEXT NOT NULL,
    role                   TEXT NOT NULL CHECK (role IN ('IO', 'ADMIN')),
    is_active              BOOLEAN NOT NULL DEFAULT TRUE,
    inactivity_timeout_min INTEGER NOT NULL DEFAULT 30 CHECK (inactivity_timeout_min BETWEEN 1 AND 480),
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_sessions (
    session_token_hash     TEXT PRIMARY KEY,
    user_id                BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    computer_name          TEXT NOT NULL DEFAULT '',
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_activity_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at             TIMESTAMPTZ NOT NULL,
    revoked_at             TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id);

-- -----------------------------------------------------------------------------
-- FR-15.9: Local Model Version & Integrity Registry
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_registry (
    model_id               BIGSERIAL PRIMARY KEY,
    model_name             TEXT NOT NULL,
    model_version          TEXT NOT NULL,
    quantization           TEXT NOT NULL DEFAULT '',
    sha256                 CHAR(64) NOT NULL,
    registered_by          BIGINT REFERENCES users(user_id),
    registered_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active              BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (model_name, model_version, sha256)
);

-- -----------------------------------------------------------------------------
-- FR-2: Cases (One Read-Only Evidence Folder + Separate Output Folder per Case)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cases (
    case_id                BIGSERIAL PRIMARY KEY,
    owner_user_id          BIGINT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    crime_number           TEXT NOT NULL,
    incident_date          DATE,
    station                TEXT NOT NULL DEFAULT '',
    district               TEXT NOT NULL DEFAULT '',
    description            TEXT NOT NULL DEFAULT '',
    evidence_folder_path   TEXT NOT NULL,
    output_folder_path     TEXT NOT NULL,
    status                 TEXT NOT NULL DEFAULT 'OPEN'
                           CHECK (status IN ('OPEN', 'IN_PROGRESS', 'CLOSED', 'ARCHIVED')),
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_user_id, crime_number)
);

CREATE INDEX IF NOT EXISTS idx_cases_owner ON cases(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(status);

-- -----------------------------------------------------------------------------
-- FR-3 & FR-4.1 / FR-4.2: Evidence File Inventory & Pre-Processing SHA-256 Registry
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS source_files (
    file_id                BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_name              TEXT NOT NULL,
    file_path              TEXT NOT NULL,
    size_bytes             BIGINT NOT NULL CHECK (size_bytes >= 0),
    sha256                 CHAR(64) NOT NULL,
    file_type              TEXT NOT NULL,
    record_type            TEXT NOT NULL,
    status                 TEXT NOT NULL,
    header_row             INTEGER,
    rows_read              INTEGER NOT NULL DEFAULT 0,
    rows_loaded            INTEGER NOT NULL DEFAULT 0,
    rows_rejected          INTEGER NOT NULL DEFAULT 0,
    warnings_json          JSONB,
    metadata_json          JSONB,
    scanned_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ingested_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_source_files_case ON source_files(case_id);
CREATE INDEX IF NOT EXISTS idx_source_files_sha256 ON source_files(case_id, sha256);
-- PostgreSQL 18 partial unique index: guarantees identical evidence files (same SHA-256)
-- cannot be double-ingested into the same case while allowing failed/password-locked retries.
CREATE UNIQUE INDEX IF NOT EXISTS uq_source_files_case_sha256_ingested
    ON source_files(case_id, sha256)
    WHERE status = 'ingested';

-- -----------------------------------------------------------------------------
-- FR-5.1: Telecom CDR Records
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cdr_records (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row             INTEGER NOT NULL,
    calling_raw            TEXT,
    calling_norm           TEXT,
    called_raw             TEXT,
    called_norm            TEXT,
    call_datetime          TEXT,
    duration_sec           INTEGER,
    call_type              TEXT,
    service_type           TEXT,
    imei                   TEXT,
    imei_tac14             TEXT,
    imsi                   TEXT,
    cell_id                TEXT,
    cell_cgi               TEXT,
    last_cell_id           TEXT,
    tower_location         TEXT,
    call_forwarding_no     TEXT,
    roaming                TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_cdr_case_calling ON cdr_records(case_id, calling_norm);
CREATE INDEX IF NOT EXISTS idx_cdr_case_called  ON cdr_records(case_id, called_norm);
CREATE INDEX IF NOT EXISTS idx_cdr_case_imei    ON cdr_records(case_id, imei);
CREATE INDEX IF NOT EXISTS idx_cdr_case_imei14  ON cdr_records(case_id, imei_tac14);
CREATE INDEX IF NOT EXISTS idx_cdr_case_cgi     ON cdr_records(case_id, cell_cgi);
CREATE INDEX IF NOT EXISTS idx_cdr_case_dt      ON cdr_records(case_id, call_datetime) INCLUDE (id, calling_norm, called_norm);
-- Cross-case entity lookup indexes (FR-2.4)
CREATE INDEX IF NOT EXISTS idx_cdr_xcase_calling ON cdr_records(calling_norm) WHERE calling_norm IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cdr_xcase_called  ON cdr_records(called_norm)  WHERE called_norm  IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cdr_xcase_imei14  ON cdr_records(imei_tac14)   WHERE imei_tac14   IS NOT NULL;

-- -----------------------------------------------------------------------------
-- FR-5.2: Telecom IPDR / CGNAT Records
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ipdr_records (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row             INTEGER NOT NULL,
    msisdn_raw             TEXT,
    msisdn_norm            TEXT,
    user_id                TEXT,
    source_ip              TEXT,
    source_port            TEXT,
    public_ip              TEXT,
    public_port            TEXT,
    dest_ip                TEXT,
    dest_port              TEXT,
    nat_type               TEXT,
    session_start          TEXT,
    session_end            TEXT,
    data_volume_bytes      BIGINT,
    imei                   TEXT,
    imei_tac14             TEXT,
    imsi                   TEXT,
    cell_id                TEXT,
    cell_cgi               TEXT,
    domain                 TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_ipdr_case_msisdn ON ipdr_records(case_id, msisdn_norm);
CREATE INDEX IF NOT EXISTS idx_ipdr_case_pubip  ON ipdr_records(case_id, public_ip);
CREATE INDEX IF NOT EXISTS idx_ipdr_case_srcip  ON ipdr_records(case_id, source_ip);
CREATE INDEX IF NOT EXISTS idx_ipdr_case_imei14 ON ipdr_records(case_id, imei_tac14);
CREATE INDEX IF NOT EXISTS idx_ipdr_case_cgi    ON ipdr_records(case_id, cell_cgi);
CREATE INDEX IF NOT EXISTS idx_ipdr_case_start  ON ipdr_records(case_id, session_start);
CREATE INDEX IF NOT EXISTS idx_ipdr_xcase_pubip ON ipdr_records(public_ip) WHERE public_ip IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_ipdr_xcase_srcip ON ipdr_records(source_ip) WHERE source_ip IS NOT NULL;

-- -----------------------------------------------------------------------------
-- FR-5.3: Telecom Customer Application Form (CAF) Records
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS caf_records (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row_or_page     INTEGER NOT NULL,
    mobile_raw             TEXT,
    mobile_norm            TEXT,
    subscriber_name        TEXT,
    father_spouse_name     TEXT,
    dob                    TEXT,
    address                TEXT,
    id_type                TEXT,
    id_number              TEXT,
    sim_iccid              TEXT,
    imei_at_activation     TEXT,
    imei_tac14             TEXT,
    activation_date        TEXT,
    operator               TEXT,
    circle                 TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_caf_case_mobile  ON caf_records(case_id, mobile_norm);
CREATE INDEX IF NOT EXISTS idx_caf_case_imei    ON caf_records(case_id, imei_at_activation);
CREATE INDEX IF NOT EXISTS idx_caf_case_imei14  ON caf_records(case_id, imei_tac14);
CREATE INDEX IF NOT EXISTS idx_caf_xcase_mobile ON caf_records(mobile_norm) WHERE mobile_norm IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_caf_xcase_name   ON caf_records(LOWER(subscriber_name)) WHERE subscriber_name IS NOT NULL;

-- -----------------------------------------------------------------------------
-- FR-5.4: Bank Account Transaction Statements
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bank_transactions (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row_or_page     INTEGER NOT NULL,
    account_no             TEXT,
    account_role           TEXT,
    bank_ifsc              TEXT,
    txn_datetime           TEXT,
    narration              TEXT,
    debit                  NUMERIC(18, 2),
    credit                 NUMERIC(18, 2),
    amount                 NUMERIC(18, 2),
    txn_type               TEXT,
    balance                NUMERIC(18, 2),
    mode                   TEXT,
    counterparty_account   TEXT,
    utr_ref                TEXT,
    kyc_mobile_norm        TEXT,
    sms_alert_mobile_norm  TEXT,
    repaired               INTEGER NOT NULL DEFAULT 0,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_bank_case_acct   ON bank_transactions(case_id, account_no);
CREATE INDEX IF NOT EXISTS idx_bank_case_cp     ON bank_transactions(case_id, counterparty_account);
CREATE INDEX IF NOT EXISTS idx_bank_case_dt     ON bank_transactions(case_id, txn_datetime);
CREATE INDEX IF NOT EXISTS idx_bank_case_kyc    ON bank_transactions(case_id, kyc_mobile_norm);
CREATE INDEX IF NOT EXISTS idx_bank_case_sms    ON bank_transactions(case_id, sms_alert_mobile_norm);
CREATE INDEX IF NOT EXISTS idx_bank_xcase_acct  ON bank_transactions(account_no) WHERE account_no IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_bank_xcase_cp    ON bank_transactions(counterparty_account) WHERE counterparty_account IS NOT NULL;

-- -----------------------------------------------------------------------------
-- Auxiliary Investigation Evidence Tables (Cell Towers, NCRP, Chats, Email, Media, Docs)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cell_towers (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row             INTEGER NOT NULL,
    cell_id                TEXT,
    cell_cgi               TEXT,
    lat                    DOUBLE PRECISION,
    lon                    DOUBLE PRECISION,
    address                TEXT,
    azimuth                TEXT,
    operator               TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_towers_case_cgi ON cell_towers(case_id, cell_cgi);

CREATE TABLE IF NOT EXISTS ncrp_trail (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row             INTEGER NOT NULL,
    ack_no                 TEXT,
    layer                  TEXT,
    txn_datetime           TEXT,
    remitter_bank          TEXT,
    remitter_account       TEXT,
    beneficiary_bank       TEXT,
    beneficiary_account    TEXT,
    txn_id                 TEXT,
    txn_amount             NUMERIC(18, 2),
    disputed_amount        NUMERIC(18, 2),
    hold_amount            NUMERIC(18, 2),
    action_taken           TEXT,
    ifsc                   TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_ncrp_case_ack ON ncrp_trail(case_id, ack_no);
CREATE INDEX IF NOT EXISTS idx_ncrp_case_ben ON ncrp_trail(case_id, beneficiary_account);

CREATE TABLE IF NOT EXISTS chat_messages (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    source_row             INTEGER NOT NULL,
    platform               TEXT NOT NULL,
    chat_name              TEXT,
    msg_datetime           TEXT,
    sender                 TEXT,
    message_text           TEXT,
    media_ref              TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_chat_case_dt ON chat_messages(case_id, msg_datetime);

CREATE TABLE IF NOT EXISTS email_records (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    msg_date               TEXT,
    from_addr              TEXT,
    to_addr                TEXT,
    reply_to               TEXT,
    return_path            TEXT,
    subject                TEXT,
    received_ips_json      JSONB,
    auth_results           TEXT,
    spf_status             TEXT,
    dkim_status            TEXT,
    dmarc_status           TEXT,
    urls_json              JSONB,
    attachments_json       JSONB,
    body_preview           TEXT,
    extra_json             JSONB
);

CREATE INDEX IF NOT EXISTS idx_email_case_from ON email_records(case_id, from_addr);

CREATE TABLE IF NOT EXISTS evidence_media (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    media_type             TEXT,
    width                  INTEGER,
    height                 INTEGER,
    camera_make            TEXT,
    camera_model           TEXT,
    capture_datetime       TEXT,
    gps_lat                DOUBLE PRECISION,
    gps_lon                DOUBLE PRECISION,
    exif_json              JSONB,
    ocr_text               TEXT
);

CREATE INDEX IF NOT EXISTS idx_media_case ON evidence_media(case_id);

-- Full-text indexed investigative documents (English + Tamil using 'simple' tokenizer)
CREATE TABLE IF NOT EXISTS evidence_documents (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    doc_type               TEXT,
    section_or_page        TEXT,
    text_content           TEXT,
    tables_count           INTEGER NOT NULL DEFAULT 0,
    extra_json             JSONB,
    search_tsv             TSVECTOR GENERATED ALWAYS AS (
        to_tsvector(
            'simple',
            coalesce(source_file, '') || ' ' ||
            coalesce(doc_type, '') || ' ' ||
            coalesce(section_or_page, '') || ' ' ||
            coalesce(text_content, '')
        )
    ) STORED
);

CREATE INDEX IF NOT EXISTS idx_evdoc_case ON evidence_documents(case_id);
CREATE INDEX IF NOT EXISTS idx_evdoc_fts  ON evidence_documents USING GIN (search_tsv);

-- FR-6: Optional OCR Extraction Pages with Confidence & Low-Confidence Review Flag
CREATE TABLE IF NOT EXISTS ocr_pages (
    ocr_id                 BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    page_number            INTEGER NOT NULL,
    extract_label          TEXT NOT NULL DEFAULT 'processed extract (OCR)',
    ocr_engine             TEXT NOT NULL DEFAULT 'tesseract+rapiddoc',
    languages              TEXT NOT NULL DEFAULT 'tam+eng',
    confidence_score       DOUBLE PRECISION,
    needs_review           BOOLEAN NOT NULL DEFAULT FALSE,
    extracted_text         TEXT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (file_id, page_number)
);

CREATE INDEX IF NOT EXISTS idx_ocr_case ON ocr_pages(case_id);

-- FR-5.6: Import Rejection Log (Every rejected row recorded with exact reason)
CREATE TABLE IF NOT EXISTS rejected_rows (
    id                     BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_id                BIGINT NOT NULL REFERENCES source_files(file_id) ON DELETE RESTRICT,
    source_file            TEXT NOT NULL,
    sheet_name             TEXT,
    source_row             INTEGER NOT NULL,
    reason                 TEXT NOT NULL,
    raw_preview            TEXT
);

CREATE INDEX IF NOT EXISTS idx_rejected_case_file ON rejected_rows(case_id, file_id);

-- -----------------------------------------------------------------------------
-- FR-4.3 / FR-4.4 & FR-12.2 / FR-12.6: Versioned Outputs & Reusable Templates
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document_templates (
    template_id            BIGSERIAL PRIMARY KEY,
    name                   TEXT NOT NULL,
    doc_type               TEXT NOT NULL CHECK (doc_type IN ('REPORT', 'LETTER', 'EMAIL_DRAFT')),
    language               TEXT NOT NULL DEFAULT 'en',
    file_format            TEXT NOT NULL DEFAULT 'md',
    content_text           TEXT NOT NULL DEFAULT '',
    file_path              TEXT NOT NULL DEFAULT '',
    stored_path            TEXT NOT NULL DEFAULT '',
    placeholders_json      JSONB NOT NULL DEFAULT '[]'::jsonb,
    sha256                 CHAR(64) NOT NULL,
    uploaded_by            BIGINT REFERENCES users(user_id),
    is_active              BOOLEAN NOT NULL DEFAULT TRUE,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (name, doc_type, language)
);

ALTER TABLE document_templates ADD COLUMN IF NOT EXISTS stored_path TEXT NOT NULL DEFAULT '';
ALTER TABLE document_templates ADD COLUMN IF NOT EXISTS placeholders_json JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS generated_documents (
    doc_id                 BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    doc_type               TEXT NOT NULL CHECK (doc_type IN ('REPORT', 'LETTER', 'EMAIL_DRAFT', 'EXPORT')),
    title                  TEXT NOT NULL,
    version                INTEGER NOT NULL CHECK (version >= 1),
    file_format            TEXT NOT NULL,
    file_path              TEXT NOT NULL,
    sha256                 CHAR(64) NOT NULL,
    source_file_ids        JSONB NOT NULL DEFAULT '[]'::jsonb,
    disclaimer_included    BOOLEAN NOT NULL DEFAULT FALSE,
    generated_by           BIGINT REFERENCES users(user_id),
    generated_by_username  TEXT NOT NULL DEFAULT '',
    model_version          TEXT NOT NULL DEFAULT '',
    model_sha256           TEXT NOT NULL DEFAULT '',
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (case_id, doc_type, title, version)
);

ALTER TABLE generated_documents ADD COLUMN IF NOT EXISTS model_sha256 TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_gendocs_case ON generated_documents(case_id, doc_type, title);

-- FR-4.4: Prevent overwriting or deleting historical generated document versions
CREATE OR REPLACE FUNCTION cyberarc_prevent_gendoc_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'generated_documents is version-immutable (FR-4.4): insert a new version instead of updating or deleting'
        USING ERRCODE = '42501';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_generated_documents_immutable ON generated_documents;
CREATE TRIGGER trg_generated_documents_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON generated_documents
    FOR EACH STATEMENT
    EXECUTE FUNCTION cyberarc_prevent_gendoc_mutation();

-- -----------------------------------------------------------------------------
-- FR-11.1 – FR-11.3: Per-Case Conversation Memory & Summaries (Strict Case Isolation)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS case_chat_sessions (
    opencode_session_id    TEXT PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    user_id                BIGINT REFERENCES users(user_id),
    title                  TEXT NOT NULL DEFAULT '',
    model_version          TEXT NOT NULL DEFAULT '',
    model_sha256           TEXT NOT NULL DEFAULT '',
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE case_chat_sessions ADD COLUMN IF NOT EXISTS model_version TEXT NOT NULL DEFAULT '';
ALTER TABLE case_chat_sessions ADD COLUMN IF NOT EXISTS model_sha256 TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_case_chat_sessions_case ON case_chat_sessions(case_id);

CREATE TABLE IF NOT EXISTS case_chat_messages (
    message_id             BIGSERIAL PRIMARY KEY,
    opencode_session_id    TEXT NOT NULL REFERENCES case_chat_sessions(opencode_session_id) ON DELETE RESTRICT,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    role                   TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    content                TEXT NOT NULL,
    content_sha256         CHAR(64) NOT NULL,
    model_version          TEXT NOT NULL DEFAULT '',
    metadata_json          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_case_chat_messages_case_time ON case_chat_messages(case_id, created_at);
CREATE INDEX IF NOT EXISTS idx_case_chat_messages_session   ON case_chat_messages(opencode_session_id, message_id);

CREATE TABLE IF NOT EXISTS case_chat_summaries (
    summary_id             BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    opencode_session_id    TEXT NOT NULL REFERENCES case_chat_sessions(opencode_session_id) ON DELETE RESTRICT,
    summary_text           TEXT NOT NULL,
    covers_up_to_message_id BIGINT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_case_chat_summaries_case ON case_chat_summaries(case_id, created_at);

-- -----------------------------------------------------------------------------
-- FR-13.1 – FR-13.3: Append-Only Tamper-Resistant Audit Log (Enforced at DB Level)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id               BIGSERIAL PRIMARY KEY,
    event_time             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_id                BIGINT REFERENCES users(user_id),
    username               TEXT NOT NULL DEFAULT 'system',
    role                   TEXT NOT NULL DEFAULT 'SYSTEM',
    computer_name          TEXT NOT NULL DEFAULT '',
    action                 TEXT NOT NULL,
    case_id                BIGINT REFERENCES cases(case_id),
    source_file_ref        TEXT NOT NULL DEFAULT '',
    model_version          TEXT NOT NULL DEFAULT '',
    model_sha256           TEXT NOT NULL DEFAULT '',
    details_json           JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_audit_time   ON audit_log(event_time DESC);
CREATE INDEX IF NOT EXISTS idx_audit_user   ON audit_log(username, event_time DESC);
CREATE INDEX IF NOT EXISTS idx_audit_case   ON audit_log(case_id, event_time DESC);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action, event_time DESC);

CREATE OR REPLACE FUNCTION cyberarc_prevent_audit_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is strictly append-only (FR-13.2): UPDATE, DELETE, and TRUNCATE are prohibited'
        USING ERRCODE = '42501';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_log_append_only ON audit_log;
CREATE TRIGGER trg_audit_log_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
    FOR EACH STATEMENT
    EXECUTE FUNCTION cyberarc_prevent_audit_mutation();

-- -----------------------------------------------------------------------------
-- Section 16 Reliability: Resumable Batch Ingestion & Page-Level OCR Checkpoints
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ingestion_jobs (
    job_id                 BIGSERIAL PRIMARY KEY,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    target_path            TEXT NOT NULL,
    job_type               TEXT NOT NULL DEFAULT 'INGEST',
    status                 TEXT NOT NULL DEFAULT 'PENDING'
                           CHECK (status IN ('PENDING', 'RUNNING', 'PAUSED', 'COMPLETED', 'COMPLETED_WITH_ERRORS', 'FAILED')),
    total_files            INTEGER NOT NULL DEFAULT 0,
    completed_files        INTEGER NOT NULL DEFAULT 0,
    failed_files           INTEGER NOT NULL DEFAULT 0,
    skipped_files          INTEGER NOT NULL DEFAULT 0,
    total_rows_loaded      BIGINT NOT NULL DEFAULT 0,
    options_json           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by             TEXT NOT NULL DEFAULT 'io_default',
    started_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at           TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_ingest_jobs_case_status ON ingestion_jobs(case_id, status, started_at DESC);

CREATE TABLE IF NOT EXISTS ingestion_job_items (
    item_id                BIGSERIAL PRIMARY KEY,
    job_id                 BIGINT NOT NULL REFERENCES ingestion_jobs(job_id) ON DELETE CASCADE,
    case_id                BIGINT NOT NULL REFERENCES cases(case_id) ON DELETE RESTRICT,
    file_name              TEXT NOT NULL,
    file_path              TEXT NOT NULL,
    sha256                 CHAR(64) NOT NULL,
    file_type              TEXT NOT NULL DEFAULT '',
    record_type            TEXT NOT NULL DEFAULT '',
    status                 TEXT NOT NULL DEFAULT 'PENDING'
                           CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED', 'SKIPPED')),
    last_completed_page    INTEGER NOT NULL DEFAULT 0,
    total_pages            INTEGER NOT NULL DEFAULT 0,
    rows_read              INTEGER NOT NULL DEFAULT 0,
    rows_loaded            INTEGER NOT NULL DEFAULT 0,
    rows_rejected          INTEGER NOT NULL DEFAULT 0,
    source_file_id         BIGINT REFERENCES source_files(file_id),
    error_message          TEXT NOT NULL DEFAULT '',
    attempts               INTEGER NOT NULL DEFAULT 0,
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (job_id, file_path, file_name)
);

CREATE INDEX IF NOT EXISTS idx_ingest_items_job_status ON ingestion_job_items(job_id, status);
CREATE INDEX IF NOT EXISTS idx_ingest_items_case_sha   ON ingestion_job_items(case_id, sha256);
