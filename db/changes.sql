-- Changes that came after the first deployment. schema.sql runs only for a new database, so an older one gets them here.
-- 'scripts/setup.py' runs this file at every start, so every line must be safe to repeat.

ALTER TABLE providers ADD COLUMN IF NOT EXISTS backup_only BOOLEAN NOT NULL DEFAULT FALSE;

-- ---------- Shadow traffic ----------

-- Which teams try a candidate model, and with how many of their calls. No row means none.
CREATE TABLE IF NOT EXISTS shadow_settings (
    team_id    BIGINT PRIMARY KEY REFERENCES teams (id),
    model_id   BIGINT NOT NULL REFERENCES models (id),       -- the candidate
    percent    INTEGER NOT NULL CHECK (percent BETWEEN 1 AND 100),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now()            -- older calls are not copied
);

-- One row for each copied call. Both calls have a trace, with the answer, the time and the cost.
CREATE TABLE IF NOT EXISTS shadow_results (
    request_id        UUID PRIMARY KEY REFERENCES traces (request_id) ON DELETE CASCADE,  -- the real call
    model_id          BIGINT NOT NULL REFERENCES models (id),           -- the candidate
    shadow_request_id UUID,                                             -- the copy
    same_meaning      BOOLEAN,              -- what the judge model said; empty when there is no verdict
    error             TEXT,                 -- why the candidate gave no answer
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- A/B tests ----------

-- A team's users are split between two models. A test that ended stays here, because its traces point to it.
CREATE TABLE IF NOT EXISTS ab_tests (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    team_id    BIGINT NOT NULL REFERENCES teams (id),
    model_a    BIGINT NOT NULL REFERENCES models (id),
    model_b    BIGINT NOT NULL REFERENCES models (id),
    percent_b  INTEGER NOT NULL CHECK (percent_b BETWEEN 1 AND 99),   -- everybody else gets model A
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at   TIMESTAMPTZ,                                           -- empty while the test runs
    CHECK (model_a <> model_b)
);

-- A team can run only one test at a time.
CREATE UNIQUE INDEX IF NOT EXISTS one_running_ab_test_per_team ON ab_tests (team_id) WHERE ended_at IS NULL;

ALTER TABLE traces ADD COLUMN IF NOT EXISTS ab_test_id BIGINT REFERENCES ab_tests (id);
ALTER TABLE traces ADD COLUMN IF NOT EXISTS ab_group TEXT CHECK (ab_group IN ('A', 'B'));
CREATE INDEX IF NOT EXISTS traces_of_ab_tests ON traces (ab_test_id) WHERE ab_test_id IS NOT NULL;

-- A route that was removed on the teams page. Its row stays, because old traces point to it.
ALTER TABLE routes ADD COLUMN IF NOT EXISTS removed_at TIMESTAMPTZ;
