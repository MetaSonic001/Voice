-- The journey platform (ADR 0035). Only additions.

-- The test evidence a release was published with (bound to the draft version it was run on).
ALTER TABLE content_releases ADD COLUMN IF NOT EXISTS evidence jsonb;

-- What a product manager needs that the platform can't do yet (a new bank operation, a new field, a new way to start).
CREATE TABLE IF NOT EXISTS capability_requests (
    id          bigserial PRIMARY KEY,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    journey     text NOT NULL DEFAULT '',   -- the journey it came from
    step        text NOT NULL DEFAULT '',   -- the step, when it came from one
    draft_rev   int,                        -- the draft version it was raised on
    need        text NOT NULL,              -- the customer need, in plain words
    sample      text NOT NULL DEFAULT '',   -- a sample conversation
    expected    text NOT NULL DEFAULT '',   -- the expected outcome
    missing     text NOT NULL DEFAULT '',   -- the data or action that is missing, if known
    status      text NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'reviewing', 'available_to_test', 'resolved', 'declined')),
    note        text NOT NULL DEFAULT '',   -- engineering's answer
    author      text NOT NULL DEFAULT '',
    updated_by  text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS capability_requests_journey ON capability_requests (journey, id DESC);
