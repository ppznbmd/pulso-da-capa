-- D1 schema for the Pulso da Capa calibration panel.
-- One row per anonymous browser, one row per 20-headline batch, one row per
-- rating. The pool of headlines lives in the Worker bundle, not in D1.

CREATE TABLE IF NOT EXISTS voters (
  id         TEXT PRIMARY KEY,
  name       TEXT,
  first_seen TEXT NOT NULL,
  last_seen  TEXT NOT NULL,
  ua         TEXT,
  ip_hash    TEXT
);

-- A batch is the set of items a browser was given in one session. It stays
-- open until the person answers every item, so a reload does not redraw.
CREATE TABLE IF NOT EXISTS batches (
  id           TEXT PRIMARY KEY,
  voter_id     TEXT NOT NULL,
  pool_id      TEXT NOT NULL,
  item_ids     TEXT NOT NULL,      -- JSON array, in the order shown
  created_at   TEXT NOT NULL,
  completed_at TEXT,
  origin       TEXT                -- 'site' when the person came from the site's invite
);

-- Only one open batch per browser. A double click on "Começar" cannot create
-- two overlapping batches.
CREATE UNIQUE INDEX IF NOT EXISTS batches_one_open
  ON batches (voter_id) WHERE completed_at IS NULL;
CREATE INDEX IF NOT EXISTS batches_voter
  ON batches (voter_id, created_at);

CREATE TABLE IF NOT EXISTS votes (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  voter_id    TEXT NOT NULL,
  batch_id    TEXT NOT NULL,
  round_id    TEXT,                -- legacy column, new rows use the batch id
  item_id     TEXT NOT NULL,
  label       TEXT NOT NULL CHECK (label IN ('neg', 'neu', 'pos')),
  duration_ms INTEGER,
  created_at  TEXT NOT NULL,
  ua          TEXT,
  ip_hash     TEXT
);

-- An item is answered once per browser, across every batch.
CREATE UNIQUE INDEX IF NOT EXISTS votes_once
  ON votes (voter_id, item_id);

-- The hourly limit reads this index.
CREATE INDEX IF NOT EXISTS votes_voter_time
  ON votes (voter_id, created_at);

-- The per-IP ceiling reads this index.
CREATE INDEX IF NOT EXISTS votes_ip_time
  ON votes (ip_hash, created_at);

-- The admin summary and the batch completion check read these.
CREATE INDEX IF NOT EXISTS votes_batch_item
  ON votes (batch_id, item_id);
CREATE INDEX IF NOT EXISTS votes_item
  ON votes (item_id);

-- The pool since 23 Oct: one row per item, the item itself as JSON (classifier
-- label included; the API strips it). Written by POST /api/admin/pool from the
-- daily refresh; a row overrides the bundled seed item with the same id. Rows
-- are never deleted, an item leaves the draw with active = 0.
CREATE TABLE IF NOT EXISTS pool_items (
  id         TEXT PRIMARY KEY,
  date       TEXT NOT NULL,
  active     INTEGER NOT NULL,
  item       TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- The codebook of the current labels and when the pool was last written.
CREATE TABLE IF NOT EXISTS pool_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
