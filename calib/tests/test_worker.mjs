// Tests for the calibration API handler, run without Wrangler.
//
//   node --test calib/tests/test_worker.mjs
//
// D1 is stood in by an in-memory node:sqlite database built from
// worker/schema.sql, so every query in the handler runs for real.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";

import { handleApi, unseenItems } from "../worker/src/index.js";
import { POOL } from "../worker/src/pool.generated.js";

const VOTER = "11111111-1111-4111-8111-111111111111";
const OTHER = "22222222-2222-4222-8222-222222222222";
const TOKEN = "test-admin-token";
const SCHEMA = readFileSync(new URL("../worker/schema.sql", import.meta.url), "utf8");

class Statement {
  constructor(db, sql, args = []) {
    this.db = db;
    this.sql = sql;
    this.args = args;
  }

  bind(...args) {
    return new Statement(this.db, this.sql, args);
  }

  async first() {
    return this.db.prepare(this.sql).get(...this.args) ?? null;
  }

  async all() {
    return { results: this.db.prepare(this.sql).all(...this.args) };
  }

  async run() {
    this.db.prepare(this.sql).run(...this.args);
    return { success: true };
  }
}

function makeEnv() {
  const db = new DatabaseSync(":memory:");
  db.exec(SCHEMA);
  return {
    ADMIN_TOKEN: TOKEN,
    DB: {
      raw: db,
      prepare: (sql) => new Statement(db, sql),
      async batch(statements) {
        db.exec("BEGIN");
        try {
          for (const statement of statements) await statement.run();
          db.exec("COMMIT");
        } catch (error) {
          db.exec("ROLLBACK");
          throw error;
        }
      },
    },
  };
}

async function call(env, path, { method = "GET", body, voter = VOTER, token } = {}) {
  const url = new URL(`https://leitura.test${path}`);
  const headers = { "x-voter-id": voter };
  if (token) headers["x-admin-token"] = token;
  if (body !== undefined) headers["content-type"] = "application/json";
  const request = new Request(url, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
  });
  const response = await handleApi(request, env, url);
  return { status: response.status, data: await response.json() };
}

function insertBatch(env, id, voterId, items, completedAt) {
  env.DB.raw.prepare(
    `INSERT INTO batches (id, voter_id, pool_id, item_ids, created_at, completed_at)
     VALUES (?, ?, 'pool-1', ?, '2026-10-21T10:00:00Z', ?)`
  ).run(id, voterId, JSON.stringify(items.map((item) => item.id)), completedAt);
}

function insertVotes(env, voterId, batchId, items, labels) {
  const statement = env.DB.raw.prepare(
    `INSERT INTO votes (voter_id, batch_id, item_id, label, created_at)
     VALUES (?, ?, ?, ?, '2026-10-21T10:01:00Z')`
  );
  items.forEach((item, index) => statement.run(voterId, batchId, item.id, labels[index]));
}

const seedDates = [...new Set(POOL.filter((item) => item.active !== false).map((item) => item.date))].sort();
const recentSeed = new Set(seedDates.slice(-2));

// --- summary -------------------------------------------------------------------

test("a browser with no finished batch gets an empty summary", async () => {
  const { data } = await call(makeEnv(), "/api/summary");
  assert.equal(data.batch, null);
  assert.equal(data.total, 0);
  assert.deepEqual(data.items, []);
});

test("the summary covers the last finished batch, in the order shown", async () => {
  const env = makeEnv();
  const items = POOL.slice(0, 4);
  const labels = ["neu", "pos", "neg", "neg"];
  insertBatch(env, "b-old", VOTER, POOL.slice(4, 5), "2026-10-21T10:05:00Z");
  insertBatch(env, "b-new", VOTER, items, "2026-10-22T10:07:00Z");
  insertVotes(env, VOTER, "b-old", POOL.slice(4, 5), ["pos"]);
  insertVotes(env, VOTER, "b-new", items, labels);
  const { data } = await call(env, "/api/summary");

  assert.equal(data.batch.id, "b-new");
  assert.equal(data.total, 4);
  assert.deepEqual(data.items.map((item) => item.id), items.map((item) => item.id));

  const expectedAgrees = items.filter((item, index) => item.classifier === labels[index]).length;
  assert.equal(data.agrees, expectedAgrees);
  assert.equal(data.disagrees, 4 - expectedAgrees);

  for (const [index, item] of data.items.entries()) {
    assert.equal(item.label, labels[index]);
    assert.equal(item.classifier, items[index].classifier);
    assert.equal(item.agrees, items[index].classifier === labels[index]);
    // Private pool fields stay on the server.
    assert.equal("classifier_raw" in item, false);
    assert.equal("theme" in item, false);
    assert.equal("source_url" in item, false);
  }
});

test("an open batch is never summarised", async () => {
  const env = makeEnv();
  const items = POOL.slice(0, 2);
  insertBatch(env, "b-open", VOTER, items, null);
  insertVotes(env, VOTER, "b-open", items, ["neu", "neu"]);
  const { data } = await call(env, "/api/summary");
  assert.equal(data.batch, null);
});

test("one browser cannot read another browser's summary", async () => {
  const env = makeEnv();
  const items = POOL.slice(0, 2);
  insertBatch(env, "b-other", OTHER, items, "2026-10-22T10:07:00Z");
  insertVotes(env, OTHER, "b-other", items, ["neu", "pos"]);
  const { data } = await call(env, "/api/summary");
  assert.equal(data.batch, null);
});

test("the draw skips items out of the draw and stories rated under another variant", () => {
  const pool = [
    { id: "a", active: true, same_story: ["old-a"] },
    { id: "b", active: true },
    { id: "old-a", active: false },
    { id: "c" },
  ];
  assert.deepEqual(unseenItems(new Set(), pool).map((item) => item.id), ["a", "b", "c"]);
  assert.deepEqual(unseenItems(new Set(["old-a"]), pool).map((item) => item.id), ["b", "c"]);
  assert.deepEqual(unseenItems(new Set(["b"]), pool).map((item) => item.id), ["a", "c"]);
});

// --- batches of 10 ---------------------------------------------------------------

async function rateOpenBatch(env, session) {
  for (const item of session.items) {
    const { status } = await call(env, "/api/vote", {
      method: "POST", body: { item_id: item.id, label: "neu", duration_ms: 900 },
    });
    assert.equal(status, 200);
  }
}

test("a batch has 10 items from the two most recent dates, then asks for 10 more, then waits", async () => {
  const env = makeEnv();
  const first = (await call(env, "/api/start", { method: "POST", body: { origin: "site" } })).data;
  assert.equal(first.state, "voting");
  assert.equal(first.items.length, 10);
  assert.deepEqual(first.pool.dates, [...recentSeed]);
  for (const item of first.items) assert.ok(recentSeed.has(item.date), item.date);
  assert.equal("classifier" in first.items[0], false);

  await rateOpenBatch(env, first);
  const between = (await call(env, "/api/session")).data;
  assert.equal(between.state, "more");
  assert.equal(between.pool.next_batch_size, 10);
  assert.equal((await call(env, "/api/summary")).data.total, 10);

  const second = (await call(env, "/api/start", { method: "POST", body: { origin: "site" } })).data;
  assert.equal(second.items.length, 10);
  const firstIds = new Set(first.items.map((item) => item.id));
  assert.ok(second.items.every((item) => !firstIds.has(item.id)));

  await rateOpenBatch(env, second);
  const after = (await call(env, "/api/session")).data;
  assert.equal(after.state, "waiting");
  assert.equal(after.limit.remaining, 0);
  const again = (await call(env, "/api/start", { method: "POST", body: {} })).data;
  assert.equal(again.state, "waiting");
});

test("the batch records where the person came from, and the export carries it", async () => {
  const env = makeEnv();
  const site = (await call(env, "/api/start", { method: "POST", body: { origin: "site" } })).data;
  await rateOpenBatch(env, site);
  const friend = (await call(env, "/api/start", {
    method: "POST", voter: OTHER, body: { origin: "javascript:alert(1)" },
  })).data;
  for (const item of friend.items.slice(0, 1)) {
    await call(env, "/api/vote", { method: "POST", voter: OTHER, body: { item_id: item.id, label: "pos" } });
  }
  const origins = env.DB.raw.prepare("SELECT voter_id, origin FROM batches ORDER BY created_at").all();
  assert.deepEqual(origins.map((row) => row.origin), ["site", null]);

  const { data } = await call(env, "/api/admin/export", { token: TOKEN });
  assert.equal(data.votes.length, 11);
  assert.deepEqual([...new Set(data.votes.map((vote) => vote.origin))].sort(), [null, "site"].sort());
});

// --- the pool in D1 ---------------------------------------------------------------

function item(id, date, overrides = {}) {
  return {
    id, headline: `Manchete ${id} sobre o governo federal`, kicker: "", portal: "g1",
    portal_name: "g1", date, date_label: `${date.slice(8)}/${date.slice(5, 7)}`,
    classifier: "neg", classifier_raw: "bad", theme: "economy", codebook: "pulso-da-capa-5",
    active: true, ...overrides,
  };
}

test("the pool endpoint needs the admin token", async () => {
  const env = makeEnv();
  assert.equal((await call(env, "/api/admin/pool")).status, 403);
  assert.equal((await call(env, "/api/admin/pool", { method: "POST", body: {} })).status, 403);
  assert.equal((await call(env, "/api/admin/pool", { method: "DELETE", token: TOKEN })).status, 405);
});

test("new dates written to D1 move the draw window; a D1 row overrides the seed", async () => {
  const env = makeEnv();
  const fresh = [
    ...Array.from({ length: 6 }, (_, n) => item(`aaaaaaaa${n}0`, "2026-10-22")),
    ...Array.from({ length: 6 }, (_, n) => item(`bbbbbbbb${n}0`, "2026-10-23")),
  ];
  const seedItem = POOL.find((entry) => entry.active !== false);
  const retired = { ...seedItem, active: false, retired: "not confirmed by pulso-da-capa-6" };
  const post = await call(env, "/api/admin/pool", {
    method: "POST", token: TOKEN, body: { codebook: "pulso-da-capa-6", items: [...fresh, retired] },
  });
  assert.equal(post.status, 200);
  assert.deepEqual(post.data.dates, ["2026-10-22", "2026-10-23"]);
  assert.equal(post.data.drawable, 12);

  const pool = (await call(env, "/api/admin/pool", { token: TOKEN })).data;
  assert.equal(pool.codebook, "pulso-da-capa-6");
  assert.equal(pool.items.find((entry) => entry.id === seedItem.id).active, false);
  assert.equal(pool.items.length, POOL.length + fresh.length);

  const session = (await call(env, "/api/start", { method: "POST", body: {} })).data;
  assert.equal(session.items.length, 10);
  assert.ok(session.items.every((entry) => entry.date >= "2026-10-22"));
});

test("a malformed pool item is refused and nothing is written", async () => {
  const env = makeEnv();
  const bad = { ...item("cccccccc00", "2026-10-23"), classifier: "mixed" };
  const post = await call(env, "/api/admin/pool", {
    method: "POST", token: TOKEN, body: { codebook: "pulso-da-capa-5", items: [item("dddddddd00", "2026-10-23"), bad] },
  });
  assert.equal(post.status, 400);
  assert.deepEqual(post.data.ids, ["cccccccc00"]);
  assert.equal(env.DB.raw.prepare("SELECT COUNT(*) AS n FROM pool_items").get().n, 0);
});
