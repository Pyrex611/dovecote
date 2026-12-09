CREATE TABLE IF NOT EXISTS races (
    race_id       TEXT PRIMARY KEY,
    release_at    TIMESTAMPTZ NOT NULL,
    payload_hash  TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS race_distances (
    race_id       TEXT NOT NULL REFERENCES races(race_id) ON DELETE CASCADE,
    loft_id       TEXT NOT NULL,
    distance_m    NUMERIC(18, 6) NOT NULL,
    PRIMARY KEY (race_id, loft_id)
);

CREATE TABLE IF NOT EXISTS race_entries (
    race_id       TEXT NOT NULL REFERENCES races(race_id) ON DELETE CASCADE,
    ring          TEXT NOT NULL,
    loft_id       TEXT NOT NULL,
    PRIMARY KEY (race_id, ring)
);

CREATE TABLE IF NOT EXISTS timer_events (
    id            BIGSERIAL PRIMARY KEY,
    timer_id      TEXT NOT NULL,
    seq           BIGINT NOT NULL,
    event_type    TEXT NOT NULL CHECK (event_type IN ('arrival', 'power_on', 'clock_check')),
    race_id       TEXT NULL,
    ring          TEXT NULL,
    clock         TIMESTAMPTZ NOT NULL,
    true_time     TIMESTAMPTZ NULL,
    payload_hash  TEXT NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (timer_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_timer_events_race_id
    ON timer_events (race_id)
    WHERE race_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_timer_events_timer_seq
    ON timer_events (timer_id, seq);

CREATE INDEX IF NOT EXISTS idx_timer_events_clock_ops
    ON timer_events (timer_id, seq)
    WHERE event_type IN ('power_on', 'clock_check');

CREATE TABLE IF NOT EXISTS ring_replacements (
    id            BIGSERIAL PRIMARY KEY,
    old_ring      TEXT NOT NULL,
    new_ring      TEXT NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (old_ring, new_ring)
);