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
