CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registry_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS suppliers (
    id TEXT PRIMARY KEY,
    supplier_id TEXT NOT NULL,
    supplier_name TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    parser_id TEXT NOT NULL,
    parser_metadata TEXT NOT NULL,
    column_mappings TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL,
    success_count INTEGER NOT NULL DEFAULT 0,
    total_matches INTEGER NOT NULL DEFAULT 0,
    total_pdfs_processed INTEGER NOT NULL DEFAULT 0,
    success_rate REAL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_updated TEXT
);

CREATE TABLE IF NOT EXISTS supplier_versions (
    supplier_id TEXT NOT NULL,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    action TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    PRIMARY KEY (supplier_id, version),
    FOREIGN KEY (supplier_id) REFERENCES suppliers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fingerprint_candidates (
    id TEXT PRIMARY KEY,
    fingerprint_id TEXT NOT NULL UNIQUE,
    fingerprint TEXT NOT NULL,
    suggested_name TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    observations INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS registry_statistics (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    counters TEXT NOT NULL
);

INSERT OR IGNORE INTO registry_metadata (key, value) VALUES ('legacy_imported', '0');
INSERT OR IGNORE INTO registry_metadata (key, value) VALUES ('revision', '0');
