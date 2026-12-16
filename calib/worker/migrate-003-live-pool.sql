-- Pool in D1 and the origin of a batch (23 Oct 2026).
--
--   npx wrangler d1 execute pulso-da-capa-leitura --remote --file migrate-003-live-pool.sql
--
-- Do not run it twice: ALTER TABLE ... ADD COLUMN origin fails when the column
-- already exists. The two tables are created only if missing.

ALTER TABLE batches ADD COLUMN origin TEXT;

CREATE TABLE IF NOT EXISTS pool_items (
  id         TEXT PRIMARY KEY,
  date       TEXT NOT NULL,
  active     INTEGER NOT NULL,
  item       TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pool_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
