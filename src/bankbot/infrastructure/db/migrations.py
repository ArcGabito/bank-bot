"""Esquema de BankBot en T-SQL (SQL Server 2019+ y Azure SQL)."""

from __future__ import annotations

from bankbot.infrastructure.db.migration import Migration

M001 = Migration(
    1,
    "001_initial",
    (
        # Cada archivo de extracto importado (por SHA-256: el mismo archivo no se importa dos veces).
        """CREATE TABLE statements (
      id                    INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_statements PRIMARY KEY,
      sha256                NVARCHAR(64)   NOT NULL,
      file_name             NVARCHAR(260)  NOT NULL,
      format                NVARCHAR(20)   NOT NULL,
      account               NVARCHAR(50)   NOT NULL,
      currency              NVARCHAR(3)    NOT NULL,
      period_start          DATE           NULL,
      period_end            DATE           NULL,
      opening_balance_cents BIGINT         NULL,
      closing_balance_cents BIGINT         NULL,
      transactions          INT            NOT NULL CONSTRAINT df_statements_tx DEFAULT 0,
      new_transactions      INT            NOT NULL CONSTRAINT df_statements_new DEFAULT 0,
      imported_by           NVARCHAR(100)  NULL,
      imported_at           DATETIME2(3)   NOT NULL CONSTRAINT df_statements_imported DEFAULT SYSUTCDATETIME(),
      CONSTRAINT uq_statements UNIQUE (sha256, account)
    )""",
        """CREATE TABLE bank_transactions (
      id               INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_bank_transactions PRIMARY KEY,
      statement_id     INT            NOT NULL CONSTRAINT fk_bank_transactions_statement REFERENCES statements (id),
      account          NVARCHAR(50)   NOT NULL,
      booking_date     DATE           NOT NULL,
      value_date       DATE           NULL,
      -- Positivo: abono (ingreso). Negativo: cargo (egreso).
      amount_cents     BIGINT         NOT NULL,
      currency         NVARCHAR(3)    NOT NULL,
      description      NVARCHAR(1000) NOT NULL,
      reference        NVARCHAR(200)  NULL,
      operation_number NVARCHAR(100)  NULL,
      balance_cents    BIGINT         NULL,
      fingerprint      NVARCHAR(64)   NOT NULL CONSTRAINT uq_bank_transactions_fp UNIQUE,
      status           NVARCHAR(12)   NOT NULL CONSTRAINT df_bank_transactions_status DEFAULT N'unmatched'
                       CONSTRAINT ck_bank_transactions_status
                       CHECK (status IN (N'unmatched', N'proposed', N'matched', N'classified', N'ignored')),
      category         NVARCHAR(40)   NULL,
      note             NVARCHAR(1000) NULL,
      created_at       DATETIME2(3)   NOT NULL CONSTRAINT df_bank_transactions_created DEFAULT SYSUTCDATETIME(),
      updated_at       DATETIME2(3)   NOT NULL CONSTRAINT df_bank_transactions_updated DEFAULT SYSUTCDATETIME()
    )""",
        """CREATE INDEX ix_bank_transactions_status ON bank_transactions (status, account, booking_date)""",
        """CREATE INDEX ix_bank_transactions_date ON bank_transactions (account, booking_date)""",
        # Cuentas por cobrar y por pagar que se esperan ver en el banco.
        """CREATE TABLE open_items (
      id                  INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_open_items PRIMARY KEY,
      -- csv, api, invoicebot…: junto con external_id evita duplicar una partida al reimportar.
      source              NVARCHAR(30)   NOT NULL,
      external_id         NVARCHAR(100)  NOT NULL,
      kind                NVARCHAR(10)   NOT NULL CONSTRAINT ck_open_items_kind CHECK (kind IN (N'receivable', N'payable')),
      document_number     NVARCHAR(60)   NOT NULL,
      counterparty        NVARCHAR(300)  NULL,
      counterparty_tax_id NVARCHAR(20)   NULL,
      issue_date          DATE           NULL,
      due_date            DATE           NULL,
      currency            NVARCHAR(3)    NOT NULL,
      amount_cents        BIGINT         NOT NULL CONSTRAINT ck_open_items_amount CHECK (amount_cents > 0),
      open_amount_cents   BIGINT         NOT NULL,
      reference           NVARCHAR(200)  NULL,
      status              NVARCHAR(10)   NOT NULL CONSTRAINT df_open_items_status DEFAULT N'open'
                          CONSTRAINT ck_open_items_status CHECK (status IN (N'open', N'partial', N'paid', N'cancelled')),
      created_at          DATETIME2(3)   NOT NULL CONSTRAINT df_open_items_created DEFAULT SYSUTCDATETIME(),
      updated_at          DATETIME2(3)   NOT NULL CONSTRAINT df_open_items_updated DEFAULT SYSUTCDATETIME(),
      CONSTRAINT uq_open_items UNIQUE (source, external_id)
    )""",
        """CREATE INDEX ix_open_items_status ON open_items (status, currency, kind)""",
        # Propuestas y conciliaciones confirmadas (una por movimiento vigente).
        """CREATE TABLE matches (
      id             INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_matches PRIMARY KEY,
      transaction_id INT            NOT NULL CONSTRAINT fk_matches_transaction REFERENCES bank_transactions (id),
      match_rule     NVARCHAR(40)   NOT NULL,
      rules_version  NVARCHAR(20)   NOT NULL,
      confidence     DECIMAL(4, 3)  NOT NULL,
      explanation    NVARCHAR(1000) NOT NULL,
      category       NVARCHAR(40)   NULL,
      status         NVARCHAR(10)   NOT NULL
                     CONSTRAINT ck_matches_status CHECK (status IN (N'proposed', N'confirmed', N'rejected', N'undone')),
      decided_by     NVARCHAR(100)  NULL,
      decided_at     DATETIME2(3)   NULL,
      note           NVARCHAR(1000) NULL,
      created_at     DATETIME2(3)   NOT NULL CONSTRAINT df_matches_created DEFAULT SYSUTCDATETIME()
    )""",
        """CREATE INDEX ix_matches_transaction ON matches (transaction_id, status)""",
        """CREATE INDEX ix_matches_status ON matches (status)""",
        """CREATE TABLE match_items (
      match_id     INT    NOT NULL CONSTRAINT fk_match_items_match REFERENCES matches (id) ON DELETE CASCADE,
      open_item_id INT    NOT NULL CONSTRAINT fk_match_items_item REFERENCES open_items (id),
      amount_cents BIGINT NOT NULL,
      CONSTRAINT pk_match_items PRIMARY KEY (match_id, open_item_id)
    )""",
        """CREATE INDEX ix_match_items_item ON match_items (open_item_id)""",
        # Auditoría de cada decisión humana o automática.
        """CREATE TABLE audit_log (
      id         INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_audit_log PRIMARY KEY,
      entity     NVARCHAR(20)   NOT NULL,
      entity_id  INT            NOT NULL,
      action     NVARCHAR(30)   NOT NULL,
      detail     NVARCHAR(1000) NULL,
      [user]     NVARCHAR(100)  NOT NULL,
      created_at DATETIME2(3)   NOT NULL CONSTRAINT df_audit_log_created DEFAULT SYSUTCDATETIME()
    )""",
        """CREATE INDEX ix_audit_log_entity ON audit_log (entity, entity_id)""",
        """CREATE TABLE bot_runs (
      id            INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_bot_runs PRIMARY KEY,
      [trigger]     NVARCHAR(10)   NOT NULL
                    CONSTRAINT ck_bot_runs_trigger CHECK ([trigger] IN (N'manual', N'scheduled', N'watch', N'api')),
      status        NVARCHAR(10)   NOT NULL
                    CONSTRAINT ck_bot_runs_status CHECK (status IN (N'running', N'success', N'partial', N'failed')),
      exit_code     INT            NULL,
      summary       NVARCHAR(MAX)  NULL,
      error_message NVARCHAR(4000) NULL,
      host          NVARCHAR(255)  NULL,
      pid           INT            NULL,
      started_at    DATETIME2(3)   NOT NULL CONSTRAINT df_bot_runs_started DEFAULT SYSUTCDATETIME(),
      finished_at   DATETIME2(3)   NULL
    )""",
        """CREATE TABLE users (
      id            INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_users PRIMARY KEY,
      username      NVARCHAR(40)  NOT NULL CONSTRAINT uq_users_username UNIQUE,
      display_name  NVARCHAR(100) NOT NULL,
      password_hash NVARCHAR(200) NOT NULL,
      active        BIT           NOT NULL CONSTRAINT df_users_active DEFAULT 1,
      created_at    DATETIME2(3)  NOT NULL CONSTRAINT df_users_created DEFAULT SYSUTCDATETIME(),
      updated_at    DATETIME2(3)  NOT NULL CONSTRAINT df_users_updated DEFAULT SYSUTCDATETIME(),
      last_login_at DATETIME2(3)  NULL
    )""",
        """CREATE TABLE review_sessions (
      token_hash   BINARY(32)    NOT NULL CONSTRAINT pk_review_sessions PRIMARY KEY,
      user_id      INT           NOT NULL CONSTRAINT fk_review_sessions_user REFERENCES users (id) ON DELETE CASCADE,
      user_version DATETIME2(3)  NOT NULL,
      csrf_token   NVARCHAR(64)  NOT NULL,
      ip           NVARCHAR(64)  NULL,
      created_at   DATETIME2(3)  NOT NULL CONSTRAINT df_review_sessions_created DEFAULT SYSUTCDATETIME(),
      expires_at   DATETIME2(3)  NOT NULL
    )""",
        """CREATE TABLE api_keys (
      id           INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_api_keys PRIMARY KEY,
      name         NVARCHAR(100) NOT NULL,
      prefix       NVARCHAR(16)  NOT NULL,
      key_hash     BINARY(32)    NOT NULL CONSTRAINT uq_api_keys_hash UNIQUE,
      scope        NVARCHAR(10)  NOT NULL CONSTRAINT ck_api_keys_scope CHECK (scope IN (N'read', N'write')),
      created_by   NVARCHAR(100) NULL,
      active       BIT           NOT NULL CONSTRAINT df_api_keys_active DEFAULT 1,
      created_at   DATETIME2(3)  NOT NULL CONSTRAINT df_api_keys_created DEFAULT SYSUTCDATETIME(),
      last_used_at DATETIME2(3)  NULL,
      revoked_at   DATETIME2(3)  NULL
    )""",
        # Vista para Power BI / Excel: importes en unidades.
        """CREATE VIEW v_bank_transactions AS
    SELECT t.id, t.account, t.booking_date, t.value_date, t.currency,
      CAST(t.amount_cents / 100.0 AS DECIMAL(18, 2)) AS amount,
      t.description, t.reference, t.operation_number, t.status, t.category,
      CAST(t.balance_cents / 100.0 AS DECIMAL(18, 2)) AS balance,
      s.file_name AS statement_file
    FROM bank_transactions t JOIN statements s ON s.id = t.statement_id""",
    ),
)

_NOW = "CONSTRAINT df_{0}_created DEFAULT SYSUTCDATETIME()"

#: Trabajos en cola (Dramatiq + Redis o en el mismo proceso), tareas programadas y eventos
#: de integración (outbox + webhooks firmados). SQL Server es la fuente de verdad.
M002 = Migration(
    2,
    "002_jobs_events",
    (
        """CREATE TABLE jobs (
      id              BIGINT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_jobs PRIMARY KEY,
      task            NVARCHAR(100)  NOT NULL,
      queue           NVARCHAR(40)   NOT NULL,
      status          NVARCHAR(12)   NOT NULL CONSTRAINT ck_jobs_status
        CHECK (status IN (N'queued', N'running', N'retrying', N'succeeded', N'failed', N'cancelled')),
      payload         NVARCHAR(MAX)  NULL,
      result          NVARCHAR(MAX)  NULL,
      error_message   NVARCHAR(4000) NULL,
      attempts        INT            NOT NULL CONSTRAINT df_jobs_attempts DEFAULT 0,
      max_attempts    INT            NOT NULL,
      dedupe_key      NVARCHAR(200)  NULL,
      idempotency_key NVARCHAR(200)  NULL,
      parent_id       BIGINT         NULL,
      created_by      NVARCHAR(150)  NULL,
      worker          NVARCHAR(200)  NULL,
      run_after       DATETIME2(3)   NULL,
      published_at    DATETIME2(3)   NULL,
      created_at      DATETIME2(3)   NOT NULL CONSTRAINT df_jobs_created DEFAULT SYSUTCDATETIME(),
      started_at      DATETIME2(3)   NULL,
      finished_at     DATETIME2(3)   NULL,
      updated_at      DATETIME2(3)   NOT NULL CONSTRAINT df_jobs_updated DEFAULT SYSUTCDATETIME()
    )""",
        "CREATE UNIQUE INDEX uq_jobs_dedupe ON jobs (dedupe_key) WHERE dedupe_key IS NOT NULL",
        "CREATE UNIQUE INDEX uq_jobs_idempotency ON jobs (idempotency_key) WHERE idempotency_key IS NOT NULL",
        "CREATE INDEX ix_jobs_status ON jobs (status, published_at) INCLUDE (run_after, created_at)",
        "CREATE INDEX ix_jobs_task ON jobs (task, id DESC)",
        "CREATE INDEX ix_jobs_parent ON jobs (parent_id) WHERE parent_id IS NOT NULL",
        """CREATE TABLE schedules (
      name        NVARCHAR(60)  NOT NULL CONSTRAINT pk_schedules PRIMARY KEY,
      task        NVARCHAR(100) NOT NULL,
      cron        NVARCHAR(100) NOT NULL,
      payload     NVARCHAR(MAX) NULL,
      enabled     BIT           NOT NULL CONSTRAINT df_schedules_enabled DEFAULT 1,
      source      NVARCHAR(10)  NOT NULL CONSTRAINT df_schedules_source DEFAULT N'config'
        CONSTRAINT ck_schedules_source CHECK (source IN (N'config', N'manual')),
      next_run_at DATETIME2(3)  NULL,
      last_run_at DATETIME2(3)  NULL,
      last_job_id BIGINT        NULL,
      updated_at  DATETIME2(3)  NOT NULL CONSTRAINT df_schedules_updated DEFAULT SYSUTCDATETIME()
    )""",
        f"""CREATE TABLE webhooks (
      id         INT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_webhooks PRIMARY KEY,
      name       NVARCHAR(100) NOT NULL,
      url        NVARCHAR(500) NOT NULL,
      secret     NVARCHAR(100) NOT NULL,
      events     NVARCHAR(500) NOT NULL CONSTRAINT df_webhooks_events DEFAULT N'*',
      company_id INT           NULL,
      active     BIT           NOT NULL CONSTRAINT df_webhooks_active DEFAULT 1,
      created_at DATETIME2(3)  NOT NULL {_NOW.format("webhooks")}
    )""",
        f"""CREATE TABLE outbox_events (
      id         BIGINT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_outbox_events PRIMARY KEY,
      event_id   NVARCHAR(36)  NOT NULL CONSTRAINT uq_outbox_events_event UNIQUE,
      type       NVARCHAR(80)  NOT NULL,
      subject    NVARCHAR(100) NULL,
      company_id INT           NULL,
      data       NVARCHAR(MAX) NOT NULL,
      created_at DATETIME2(3)  NOT NULL {_NOW.format("outbox_events")}
    )""",
        "CREATE INDEX ix_outbox_events_type ON outbox_events (type, id DESC)",
        f"""CREATE TABLE webhook_deliveries (
      id               BIGINT IDENTITY(1, 1) NOT NULL CONSTRAINT pk_webhook_deliveries PRIMARY KEY,
      event_id         BIGINT NOT NULL CONSTRAINT fk_deliveries_event REFERENCES outbox_events (id) ON DELETE CASCADE,
      webhook_id       INT    NOT NULL CONSTRAINT fk_deliveries_webhook REFERENCES webhooks (id) ON DELETE CASCADE,
      status           NVARCHAR(12)   NOT NULL CONSTRAINT df_deliveries_status DEFAULT N'pending'
        CONSTRAINT ck_deliveries_status CHECK (status IN (N'pending', N'delivered', N'failed')),
      attempts         INT            NOT NULL CONSTRAINT df_deliveries_attempts DEFAULT 0,
      last_status_code INT            NULL,
      last_error       NVARCHAR(1000) NULL,
      delivered_at     DATETIME2(3)   NULL,
      created_at       DATETIME2(3)   NOT NULL {_NOW.format("webhook_deliveries")}
    )""",
        "CREATE INDEX ix_webhook_deliveries_pending ON webhook_deliveries (status, id) WHERE status = N'pending'",
        "ALTER TABLE bot_runs DROP CONSTRAINT ck_bot_runs_trigger",
        """ALTER TABLE bot_runs ADD CONSTRAINT ck_bot_runs_trigger
      CHECK ([trigger] IN (N'manual', N'scheduled', N'watch', N'api', N'queue'))""",
    ),
)

MIGRATIONS = (M001, M002)
