CREATE TABLE IF NOT EXISTS training_queue (
    id TEXT PRIMARY KEY,
    candidate_id TEXT,
    fingerprint_id TEXT NOT NULL,
    supplier_name TEXT,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
    submitted_at TEXT NOT NULL,
    reviewed_at TEXT,
    review_note TEXT
);

CREATE TABLE IF NOT EXISTS recognition_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id TEXT,
    supplier_name TEXT,
    matched_version TEXT,
    confidence REAL NOT NULL,
    result TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recognition_events_supplier
    ON recognition_events (supplier_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_recognition_events_time
    ON recognition_events (occurred_at);
CREATE INDEX IF NOT EXISTS idx_training_queue_status
    ON training_queue (status, submitted_at);
