-- One-time migration from the fixed-round schema to the pool/batch schema.
-- Safe to run on the production database created on 21 Oct 2026; the votes
-- table was empty when it ran.
--
--   npx wrangler d1 execute pulso-da-capa-leitura --remote --file migrate-002-pool.sql
--
-- Do not run it twice: ALTER TABLE ... ADD COLUMN batch_id fails when the
-- column already exists.

CREATE TABLE IF NOT EXISTS batches (
  id           TEXT PRIMARY KEY,
  voter_id     TEXT NOT NULL,
  pool_id      TEXT NOT NULL,
  item_ids     TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  completed_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS batches_one_open
  ON batches (voter_id) WHERE completed_at IS NULL;
CREATE INDEX IF NOT EXISTS batches_voter
  ON batches (voter_id, created_at);

ALTER TABLE votes ADD COLUMN batch_id TEXT;

DROP INDEX IF EXISTS votes_once;
CREATE UNIQUE INDEX IF NOT EXISTS votes_once
  ON votes (voter_id, item_id);

CREATE INDEX IF NOT EXISTS votes_batch_item
  ON votes (batch_id, item_id);
CREATE INDEX IF NOT EXISTS votes_item
  ON votes (item_id);
