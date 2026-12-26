-- All permanent data for the platform.
-- Fast, temporary data (rate counters, budget use, breaker state) lives in Redis.

CREATE EXTENSION IF NOT EXISTS vector;

-- ---------- Providers and models ----------

CREATE TABLE providers (
    name        TEXT PRIMARY KEY,           -- the name used by the X-Tomato-Chaos header
    base_url    TEXT NOT NULL,
    api_key_env TEXT NOT NULL,              -- which environment variable holds the key, never the key itself
    enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    backup_only BOOLEAN NOT NULL DEFAULT FALSE  -- used only after all the other providers failed
);

CREATE TABLE models (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider_name      TEXT NOT NULL REFERENCES providers (name),
    name               TEXT NOT NULL,       -- the model name the provider expects
    supports_tools     BOOLEAN NOT NULL DEFAULT TRUE,
    supports_json      BOOLEAN NOT NULL DEFAULT TRUE,
    quality_score      NUMERIC(4, 3) NOT NULL DEFAULT 0.5 CHECK (quality_score BETWEEN 0 AND 1),
    extra_body         JSONB NOT NULL DEFAULT '{}',  -- added to every request, for settings only this model has
    enabled            BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (provider_name, name)
);

-- Prices change, so each price has a start date. Old traces keep the cost they had.
CREATE TABLE model_prices (
    model_id              BIGINT NOT NULL REFERENCES models (id),
    valid_from            TIMESTAMPTZ NOT NULL DEFAULT now(),
    input_inr_per_million  NUMERIC(12, 4) NOT NULL CHECK (input_inr_per_million >= 0),
    output_inr_per_million NUMERIC(12, 4) NOT NULL CHECK (output_inr_per_million >= 0),
    PRIMARY KEY (model_id, valid_from)
);

-- ---------- Teams and their settings ----------

CREATE TABLE teams (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    cache_enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    cache_threshold   NUMERIC(4, 3) NOT NULL DEFAULT 0.95 CHECK (cache_threshold BETWEEN 0 AND 1),
    cache_ttl_seconds INTEGER NOT NULL DEFAULT 86400 CHECK (cache_ttl_seconds > 0),
    cache_check       BOOLEAN NOT NULL DEFAULT FALSE,   -- a small model must also agree to a similar match
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE api_keys (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    team_id    BIGINT NOT NULL REFERENCES teams (id),
    key_hash   TEXT NOT NULL UNIQUE,        -- SHA-256 of the key; the key itself is shown once and never stored
    key_prefix TEXT NOT NULL,               -- first few characters, so people can recognise a key
    rpm        INTEGER NOT NULL DEFAULT 60 CHECK (rpm > 0),
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- NULL means "no limit".
CREATE TABLE budgets (
    team_id        BIGINT PRIMARY KEY REFERENCES teams (id),
    monthly_tokens BIGINT CHECK (monthly_tokens >= 0),
    monthly_inr    NUMERIC(12, 4) CHECK (monthly_inr >= 0)
);

CREATE TABLE guardrail_policies (
    team_id        BIGINT PRIMARY KEY REFERENCES teams (id),
    blocked_topics TEXT[] NOT NULL DEFAULT '{}'
);

CREATE TABLE routes (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    team_id    BIGINT NOT NULL REFERENCES teams (id),
    name       TEXT NOT NULL,
    policy     TEXT NOT NULL CHECK (policy IN ('cheapest', 'fastest', 'best')),
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (team_id, name)
);

-- A team can have only one default route.
CREATE UNIQUE INDEX one_default_route_per_team ON routes (team_id) WHERE is_default;

CREATE TABLE route_models (
    route_id BIGINT NOT NULL REFERENCES routes (id) ON DELETE CASCADE,
    model_id BIGINT NOT NULL REFERENCES models (id),
    PRIMARY KEY (route_id, model_id)
);

-- ---------- Prompt registry ----------

CREATE TABLE prompts (
    id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE prompt_versions (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    prompt_id  BIGINT NOT NULL REFERENCES prompts (id),
    version    INTEGER NOT NULL CHECK (version > 0),
    template   TEXT NOT NULL,
    variables  TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (prompt_id, version),
    UNIQUE (prompt_id, id)                  -- lets prompt_labels check that a version belongs to its prompt
);

-- Promote and roll back both mean: point the label at another version.
CREATE TABLE prompt_labels (
    prompt_id  BIGINT NOT NULL REFERENCES prompts (id),
    label      TEXT NOT NULL DEFAULT 'production',
    version_id BIGINT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (prompt_id, label),
    FOREIGN KEY (prompt_id, version_id) REFERENCES prompt_versions (prompt_id, id)
);

-- A saved version is never edited. A change must create a new version.
CREATE FUNCTION refuse_prompt_version_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'prompt versions cannot be changed; create a new version';
END $$;

CREATE TRIGGER prompt_versions_are_immutable
    BEFORE UPDATE ON prompt_versions
    FOR EACH ROW EXECUTE FUNCTION refuse_prompt_version_change();

-- ---------- Evals ----------

CREATE TABLE datasets (
    id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE test_cases (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id BIGINT NOT NULL REFERENCES datasets (id),
    variables  JSONB NOT NULL,              -- values that fill in the prompt template
    expected   TEXT NOT NULL                -- the one right decision
);

CREATE TABLE eval_runs (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id  BIGINT NOT NULL REFERENCES datasets (id),
    prompt_version_ids BIGINT[] NOT NULL CHECK (cardinality(prompt_version_ids) > 0),  -- the versions to compare
    model_ids   BIGINT[] NOT NULL CHECK (cardinality(model_ids) > 0),                  -- the models to compare
    status      TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE TABLE eval_results (
    run_id            BIGINT NOT NULL REFERENCES eval_runs (id),
    test_case_id      BIGINT NOT NULL REFERENCES test_cases (id),
    prompt_version_id BIGINT NOT NULL REFERENCES prompt_versions (id),
    model_id          BIGINT NOT NULL REFERENCES models (id),
    request_id        UUID,                 -- finds the trace, which has the time and the cost
    answer            TEXT,
    correct           BOOLEAN NOT NULL,
    error             TEXT,                 -- why there is no answer, after several tries
    PRIMARY KEY (run_id, test_case_id, prompt_version_id, model_id)
);

-- ---------- Semantic cache ----------

CREATE TABLE cache_entries (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    team_id      BIGINT NOT NULL REFERENCES teams (id),
    context_hash TEXT NOT NULL,             -- hash of route, system prompt and settings
    question     TEXT NOT NULL,             -- private data is already replaced
    embedding    VECTOR(384),               -- 384 numbers for the meaning; empty for a long question
    answer       JSONB NOT NULL,
    cost_inr     NUMERIC(14, 6) NOT NULL DEFAULT 0,  -- what the original call cost, so savings can be shown
    expires_at   TIMESTAMPTZ NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A lookup first narrows to one team and context, then compares meaning.
CREATE INDEX cache_entries_lookup ON cache_entries (team_id, context_hash, expires_at);

-- ---------- Traces ----------

CREATE TABLE traces (
    request_id        UUID PRIMARY KEY,     -- a repeated ID is ignored, so nothing is counted twice
    created_at        TIMESTAMPTZ NOT NULL,
    team_id           BIGINT REFERENCES teams (id),      -- empty when the key was not valid
    api_key_id        BIGINT REFERENCES api_keys (id),
    route_id          BIGINT REFERENCES routes (id) ON DELETE SET NULL,
    requested_model   TEXT,                 -- what the client asked for, such as 'auto'
    conversation_id   TEXT,
    model_id          BIGINT REFERENCES models (id),     -- the model that answered, if any
    prompt_version_id BIGINT REFERENCES prompt_versions (id),
    status_code       INTEGER NOT NULL,
    error_code        TEXT,
    streamed          BOOLEAN NOT NULL DEFAULT FALSE,
    chaos             BOOLEAN NOT NULL DEFAULT FALSE,    -- the request simulated a provider failure
    private_data      BOOLEAN NOT NULL DEFAULT FALSE,    -- private data was found and replaced
    json_repaired     BOOLEAN NOT NULL DEFAULT FALSE,    -- the first answer did not match the schema
    cache             TEXT NOT NULL DEFAULT 'skipped' CHECK (cache IN ('skipped', 'miss', 'hit')),
    input_tokens      INTEGER NOT NULL DEFAULT 0,
    output_tokens     INTEGER NOT NULL DEFAULT 0,
    tokens_estimated  BOOLEAN NOT NULL DEFAULT FALSE,    -- true when the provider sent no count, e.g. the client left early
    cost_inr          NUMERIC(14, 6) NOT NULL DEFAULT 0,
    check_inr         NUMERIC(14, 6) NOT NULL DEFAULT 0, -- small yes/no checks, paid by the platform and not the team
    saved_inr         NUMERIC(14, 6) NOT NULL DEFAULT 0, -- what a cache hit would have cost
    latency_ms        INTEGER NOT NULL,
    first_text_ms     INTEGER,              -- wait until the first piece of text; the 'fastest' policy uses it
    overhead_ms       INTEGER,              -- time spent inside the gateway, without the provider
    request           JSONB,                -- private data is already replaced
    response          JSONB
);

CREATE INDEX traces_by_team_and_time ON traces (team_id, created_at DESC);
CREATE INDEX traces_by_time ON traces (created_at DESC);
CREATE INDEX traces_by_conversation ON traces (conversation_id) WHERE conversation_id IS NOT NULL;

CREATE TABLE provider_attempts (
    request_id UUID NOT NULL REFERENCES traces (request_id) ON DELETE CASCADE,
    attempt    INTEGER NOT NULL,            -- 1 for the first try, 2 for the next one
    model_id   BIGINT NOT NULL REFERENCES models (id),
    outcome    TEXT NOT NULL,               -- 'ok', 'timeout', 'rate_limited', 'breaker_open' and so on
    latency_ms INTEGER NOT NULL,
    PRIMARY KEY (request_id, attempt)
);

-- ---------- Refund agent (mock data) ----------

CREATE SCHEMA refund_agent;

CREATE SEQUENCE refund_agent.order_numbers START 1001;

-- Every visitor of the chat page is a new customer with one conversation.
CREATE TABLE refund_agent.customers (
    id         UUID PRIMARY KEY,            -- also the conversation_id in the traces
    name       TEXT NOT NULL,
    messages   JSONB NOT NULL DEFAULT '[]', -- the conversation so far, in the OpenAI format
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE refund_agent.orders (
    id          TEXT PRIMARY KEY DEFAULT 'ORD-' || nextval('refund_agent.order_numbers'),
    customer_id UUID NOT NULL REFERENCES refund_agent.customers (id),
    items       TEXT NOT NULL,
    amount_inr  NUMERIC(10, 2) NOT NULL CHECK (amount_inr > 0),
    status      TEXT NOT NULL CHECK (status IN ('preparing', 'delivered', 'cancelled')),
    ordered_at  TIMESTAMPTZ NOT NULL
);

CREATE INDEX orders_by_customer ON refund_agent.orders (customer_id);

CREATE TABLE refund_agent.refunds (
    order_id   TEXT PRIMARY KEY REFERENCES refund_agent.orders (id),  -- the primary key allows one refund per order
    amount_inr NUMERIC(10, 2) NOT NULL CHECK (amount_inr > 0),
    reason     TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Cases that a person must decide.
CREATE TABLE refund_agent.escalations (
    order_id   TEXT PRIMARY KEY REFERENCES refund_agent.orders (id),
    summary    TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
