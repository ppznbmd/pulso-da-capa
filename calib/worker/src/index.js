// Shared API handler for the Pulso da Capa calibration panel.
//
// The Pages Function in ../../pages/functions/api/ imports handleApi. The
// Worker default export below only redirects the old workers.dev address to
// the Pages site.
//
// The pool is all eligible government stories from the silver labels. Since
// 23 Oct it lives in D1 (`pool_items`), refreshed every day by the daily Lambda
// through POST /api/admin/pool; the bundled POOL is the seed of 19-21 Oct, and
// a D1 row wins over a seed item with the same id. Only the two most recent
// dates in the draw are drawn. A browser gets up to 10 unseen items per batch,
// and can ask for another 10 while the hourly limit allows; the batch is stored
// in D1 so a reload does not redraw it, and the votes table is the record of
// what that browser already answered. The classifier label never reaches the browser
// while the batch is open; after the batch is finished, /api/summary returns
// what that browser answered with the classifier label beside it.
//
// Only items with `active` set are drawn. An item the current labels no longer
// confirm, or a second item of the same story, stays in the pool so old batches and
// votes resolve, but leaves the draw; the story's item lists it in `same_story`,
// so whoever rated it is not asked the same story again.

import { POOL as SEED, POOL_ID, POOL_CODEBOOK } from "./pool.generated.js";

const COOKIE = "pulso_voter";
const COOKIE_MAX_AGE = 60 * 60 * 24 * 365;
const HOUR_MS = 60 * 60 * 1000;
const BATCH_SIZE = 10;
// How many of the most recent dates in the draw are drawn (Pedro, 23 Oct: people
// rate the news of the last two days).
const RECENT_DATES = 2;
// Where the batch came from: the invite on the Pulso da Capa site links here
// with ?origem=site. A person who has just read the site may have seen the
// classifier's label, so these ratings are analysed apart.
const ORIGINS = new Set(["site"]);
const LABELS = new Set(["neg", "neu", "pos"]);
const LABEL_NAMES = { neg: "negativa", neu: "neutra", pos: "positiva" };
const PAGES_ORIGIN = "https://pulso-leitura.pages.dev";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    return Response.redirect(
      (env.PAGES_ORIGIN || PAGES_ORIGIN) + url.pathname + url.search,
      301,
    );
  },
};

async function handleApi(request, env, url) {
  const routes = {
    "/api/health": { method: "GET", handler: health },
    "/api/session": { method: "GET", handler: session },
    "/api/start": { method: "POST", handler: start },
    "/api/vote": { method: "POST", handler: vote },
    "/api/summary": { method: "GET", handler: summary },
    "/api/admin/summary": { method: "GET", handler: adminSummary },
    "/api/admin/export": { method: "GET", handler: adminExport },
    "/api/admin/pool": { method: ["GET", "POST"], handler: adminPool },
  };
  const route = routes[url.pathname];
  if (!route) return json({ error: "not_found" }, 404);
  const methods = [route.method].flat();
  if (!methods.includes(request.method)) {
    return json({ error: "method_not_allowed" }, 405, { Allow: methods.join(", ") });
  }
  return route.handler(request, env, url);
}

async function health(request, env) {
  const pool = await loadPool(env);
  return json({
    ok: true, pool: POOL_ID, items: pool.drawable.length, dates: pool.window, batch: BATCH_SIZE,
  });
}

// --- session -----------------------------------------------------------------

async function session(request, env, url) {
  const voterId = voterIdFromRequest(request);
  const voter = await upsertVoter(request, env, voterId);
  const payload = await sessionPayload(env, voter, voterId);
  return json(payload, 200, { "Set-Cookie": cookieFor(voterId, url) });
}

async function start(request, env, url) {
  const voterId = voterIdFromRequest(request);
  const voter = await upsertVoter(request, env, voterId);
  const body = await readJson(request);
  const name = cleanName(body?.name);
  const origin = ORIGINS.has(body?.origin) ? body.origin : null;
  const pool = await loadPool(env);
  if (name) {
    await env.DB.prepare("UPDATE voters SET name = ?, last_seen = ? WHERE id = ?")
      .bind(name, new Date().toISOString(), voterId).run();
    voter.name = name;
  }

  let open = await getOpenBatch(env, voterId);
  if (!open) {
    const now = Date.now();
    const recent = await recentVotes(env, voterId, now);
    const limit = limitBlock(env, recent, now);
    if (limit.remaining > 0) {
      const answered = await votedItemIds(env, voterId);
      const unseen = unseenItems(answered, pool.drawable);
      if (unseen.length > 0) {
        const batchItems = shuffle(unseen).slice(0, Math.min(BATCH_SIZE, limit.remaining));
        const batchId = crypto.randomUUID();
        try {
          await env.DB.prepare(
            `INSERT INTO batches (id, voter_id, pool_id, item_ids, created_at, origin)
             VALUES (?, ?, ?, ?, ?, ?)`
          ).bind(
            batchId,
            voterId,
            POOL_ID,
            JSON.stringify(batchItems.map((item) => item.id)),
            new Date(now).toISOString(),
            origin,
          ).run();
        } catch (error) {
          // Another tab won the race for the single open batch.
          open = await getOpenBatch(env, voterId);
          if (!open) throw error;
        }
      }
    }
  }

  const payload = await sessionPayload(env, voter, voterId, pool);
  return json(payload, 200, { "Set-Cookie": cookieFor(voterId, url) });
}

async function sessionPayload(env, voter, voterId, pool = null) {
  pool = pool || await loadPool(env);
  const now = Date.now();
  const recent = await recentVotes(env, voterId, now);
  const limit = limitBlock(env, recent, now);
  const answered = await votedItemIds(env, voterId);
  const unseen = unseenItems(answered, pool.drawable).length;
  const poolInfo = {
    size: pool.drawable.length,
    answered: pool.drawable.length - unseen,
    unseen,
    dates: pool.window,
    next_batch_size: Math.min(BATCH_SIZE, unseen, limit.remaining),
  };

  let state = "entry";
  let batch = null;
  let progress = { answered: 0, total: 0, remaining: 0 };
  let items = [];

  const open = await getOpenBatch(env, voterId);
  if (open) {
    const batchItems = batchItemsFrom(open, pool);
    const answeredInBatch = await countBatchVotes(env, voterId, open.id);
    if (answeredInBatch >= batchItems.length) {
      await completeBatch(env, open.id);
    } else {
      batch = { id: open.id, size: batchItems.length };
      progress = {
        answered: answeredInBatch,
        total: batchItems.length,
        remaining: Math.max(0, batchItems.length - answeredInBatch),
      };
      if (limit.remaining <= 0) {
        state = "blocked";
      } else {
        state = "voting";
        items = batchItems
          .filter((item) => !answered.has(item.id))
          .map(publicItem);
      }
    }
  }

  if (!batch) {
    if (poolInfo.unseen === 0) state = "complete";
    else if (limit.remaining <= 0) state = "waiting";
    // A batch finished within the hour and there is room for another: the page
    // shows the recap and asks whether the person wants 10 more.
    else if (recent.count > 0) state = "more";
    else state = "entry";
  }

  return {
    state,
    voter: { name: voter.name || null },
    batch,
    items,
    progress,
    pool: poolInfo,
    limit: {
      max: votesPerHour(env),
      used: recent.count,
      remaining: limit.remaining,
      retry_after: limit.retryAfter,
    },
  };
}

// --- rating ------------------------------------------------------------------

async function vote(request, env) {
  const voterId = voterIdFromRequest(request);
  const voter = await getVoter(env, voterId);
  if (!voter) return json({ error: "session_required" }, 409);

  const body = await readJson(request);
  const itemId = typeof body?.item_id === "string" ? body.item_id : "";
  const label = typeof body?.label === "string" ? body.label : "";
  if (!LABELS.has(label)) return json({ error: "invalid_label" }, 400);

  const open = await getOpenBatch(env, voterId);
  if (!open) return json({ error: "batch_not_started" }, 409);
  const batchItems = batchItemsFrom(open, await loadPool(env));
  if (!batchItems.some((item) => item.id === itemId)) {
    return json({ error: "unknown_item" }, 400);
  }

  const now = Date.now();
  const already = await env.DB.prepare(
    "SELECT 1 FROM votes WHERE voter_id = ? AND item_id = ?"
  ).bind(voterId, itemId).first();
  if (already) {
    // A lost response should not look like a new rating.
    const answered = await countBatchVotes(env, voterId, open.id);
    return json(await voteResponse(env, answered, batchItems.length, now, voterId));
  }

  const recent = await recentVotes(env, voterId, now);
  const limit = limitBlock(env, recent, now);
  if (limit.remaining <= 0) {
    return json({
      error: "rate_limited",
      retry_after: limit.retryAfter,
      limit: { max: votesPerHour(env), remaining: 0, retry_after: limit.retryAfter },
    }, 429, { "Retry-After": String(limit.retryAfter) });
  }

  const ipHash = await hashIp(request, env);
  if (ipHash) {
    const ipRecent = await recentIpVotes(env, ipHash, now);
    const ipMax = ipVotesPerHour(env);
    if (ipRecent >= ipMax) {
      const retry = Math.max(60, Math.ceil(HOUR_MS / 1000));
      return json({ error: "rate_limited", retry_after: retry }, 429,
        { "Retry-After": String(retry) });
    }
  }

  const createdAt = new Date(now).toISOString();
  const duration = clampDuration(body?.duration_ms);
  const ua = userAgent(request);
  await env.DB.prepare(
    `INSERT INTO votes
       (voter_id, batch_id, round_id, item_id, label, duration_ms, created_at, ua, ip_hash)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
  ).bind(
    voterId, open.id, open.id, itemId, label, duration, createdAt, ua, ipHash,
  ).run();

  const answered = await countBatchVotes(env, voterId, open.id);
  if (answered >= batchItems.length) await completeBatch(env, open.id);
  return json(await voteResponse(env, answered, batchItems.length, now, voterId),
    200, { "Set-Cookie": cookieFor(voterId, new URL(request.url)) });
}

async function voteResponse(env, answered, total, now, voterId) {
  const after = await recentVotes(env, voterId, now);
  return {
    ok: true,
    progress: {
      answered,
      total,
      remaining: Math.max(0, total - answered),
    },
    completed: answered >= total,
    limit: {
      max: votesPerHour(env),
      used: after.count,
      remaining: Math.max(0, votesPerHour(env) - after.count),
      retry_after: 0,
    },
  };
}

// --- finished session summary ------------------------------------------------

// What the browser answered in its last finished batch, alongside the
// classifier label and whether the two agree. It is read-only and only covers
// completed batches: while a batch is open the person still rates blind, and a
// finished item never comes back, so the next batch is blind again.
async function summary(request, env) {
  const voterId = voterIdFromRequest(request);
  const batch = await env.DB.prepare(
    `SELECT id, voter_id, pool_id, item_ids, created_at, completed_at
       FROM batches
      WHERE voter_id = ? AND completed_at IS NOT NULL
      ORDER BY completed_at DESC
      LIMIT 1`
  ).bind(voterId).first();
  if (!batch) return json({ batch: null, total: 0, agrees: 0, disagrees: 0, items: [] });

  const result = await env.DB.prepare(
    "SELECT item_id, label FROM votes WHERE voter_id = ? AND batch_id = ?"
  ).bind(voterId, batch.id).all();
  const labels = new Map((result.results || []).map((row) => [row.item_id, row.label]));

  let agrees = 0;
  let disagrees = 0;
  const items = [];
  for (const item of batchItemsFrom(batch, await loadPool(env))) {
    const label = labels.get(item.id);
    if (!label) continue;
    const agreesWith = label === item.classifier;
    if (agreesWith) agrees += 1;
    else disagrees += 1;
    items.push({
      ...publicItem(item),
      label,
      classifier: item.classifier,
      agrees: agreesWith,
    });
  }

  return json({
    batch: { id: batch.id, size: items.length, completed_at: batch.completed_at },
    total: items.length,
    agrees,
    disagrees,
    items,
  });
}

// --- batches -----------------------------------------------------------------

async function getOpenBatch(env, voterId) {
  return env.DB.prepare(
    `SELECT id, voter_id, pool_id, item_ids, created_at
       FROM batches
      WHERE voter_id = ? AND completed_at IS NULL
      ORDER BY created_at DESC
      LIMIT 1`
  ).bind(voterId).first();
}

function batchItemsFrom(batch, pool) {
  let ids;
  try {
    ids = JSON.parse(batch.item_ids);
  } catch {
    return [];
  }
  if (!Array.isArray(ids)) return [];
  return ids.map((id) => pool.byId.get(id)).filter(Boolean);
}

async function countBatchVotes(env, voterId, batchId) {
  const row = await env.DB.prepare(
    "SELECT COUNT(*) AS n FROM votes WHERE voter_id = ? AND batch_id = ?"
  ).bind(voterId, batchId).first();
  return row?.n || 0;
}

async function completeBatch(env, batchId) {
  await env.DB.prepare(
    "UPDATE batches SET completed_at = ? WHERE id = ? AND completed_at IS NULL"
  ).bind(new Date().toISOString(), batchId).run();
}

// --- voters and limits -------------------------------------------------------

function voterIdFromRequest(request) {
  const cookie = parseCookies(request.headers.get("cookie") || "")[COOKIE];
  if (isVoterId(cookie)) return cookie;
  const header = request.headers.get("x-voter-id");
  if (isVoterId(header)) return header;
  return crypto.randomUUID();
}

function isVoterId(value) {
  return typeof value === "string"
    && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value);
}

function cookieFor(voterId, url) {
  const secure = url.protocol === "https:" ? "; Secure" : "";
  return `${COOKIE}=${voterId}; Path=/; Max-Age=${COOKIE_MAX_AGE}; HttpOnly; SameSite=Lax${secure}`;
}

function parseCookies(header) {
  const out = {};
  for (const part of header.split(";")) {
    const index = part.indexOf("=");
    if (index < 0) continue;
    out[part.slice(0, index).trim()] = decodeURIComponent(part.slice(index + 1).trim());
  }
  return out;
}

async function getVoter(env, voterId) {
  return env.DB.prepare(
    "SELECT id, name FROM voters WHERE id = ?"
  ).bind(voterId).first();
}

async function upsertVoter(request, env, voterId) {
  const now = new Date().toISOString();
  const ipHash = await hashIp(request, env);
  const ua = userAgent(request);
  await env.DB.prepare(
    `INSERT INTO voters (id, first_seen, last_seen, ua, ip_hash)
     VALUES (?, ?, ?, ?, ?)
     ON CONFLICT(id) DO UPDATE SET
       last_seen = excluded.last_seen,
       ua = excluded.ua,
       ip_hash = excluded.ip_hash`
  ).bind(voterId, now, now, ua, ipHash).run();
  const voter = await getVoter(env, voterId);
  if (!voter) throw new Error("voter insert failed");
  return voter;
}

async function recentVotes(env, voterId, now) {
  const since = new Date(now - HOUR_MS).toISOString();
  const row = await env.DB.prepare(
    `SELECT COUNT(*) AS n, MIN(created_at) AS first
       FROM votes WHERE voter_id = ? AND created_at >= ?`
  ).bind(voterId, since).first();
  return { count: row?.n || 0, first: row?.first || null };
}

async function recentIpVotes(env, ipHash, now) {
  const since = new Date(now - HOUR_MS).toISOString();
  const row = await env.DB.prepare(
    "SELECT COUNT(*) AS n FROM votes WHERE ip_hash = ? AND created_at >= ?"
  ).bind(ipHash, since).first();
  return row?.n || 0;
}

function limitBlock(env, recent, now) {
  const max = votesPerHour(env);
  const remaining = Math.max(0, max - recent.count);
  if (remaining > 0 || !recent.first) {
    return { remaining, retryAfter: 0 };
  }
  const unlock = new Date(recent.first).getTime() + HOUR_MS;
  return { remaining: 0, retryAfter: Math.max(1, Math.ceil((unlock - now) / 1000)) };
}

function votesPerHour(env) {
  return Number.parseInt(env.VOTES_PER_HOUR || "20", 10) || 20;
}

function ipVotesPerHour(env) {
  return Number.parseInt(env.IP_VOTES_PER_HOUR || "100", 10) || 100;
}

async function hashIp(request, env) {
  const ip = request.headers.get("cf-connecting-ip");
  if (!ip || !env.IP_SALT) return null;
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(env.IP_SALT),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  const signature = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(ip));
  return [...new Uint8Array(signature)]
    .map((byte) => byte.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

function userAgent(request) {
  return (request.headers.get("user-agent") || "").slice(0, 300);
}

function cleanName(value) {
  if (typeof value !== "string") return null;
  const name = value.trim().replace(/\s+/g, " ");
  if (!name) return null;
  return name.slice(0, 60);
}

function clampDuration(value) {
  if (!Number.isFinite(value)) return null;
  return Math.max(0, Math.min(60 * 60 * 1000, Math.round(value)));
}

async function votedItemIds(env, voterId) {
  const result = await env.DB.prepare(
    "SELECT item_id FROM votes WHERE voter_id = ?"
  ).bind(voterId).all();
  return new Set((result.results || []).map((row) => row.item_id));
}

// --- pool --------------------------------------------------------------------

// The whole pool: the bundled seed, overridden and extended by the D1 rows the
// daily refresh wrote. `drawable` is what a new batch can draw: in the draw, and
// dated on one of the RECENT_DATES most recent dates of the draw. Using the
// dates the pool has, not the calendar, keeps the panel usable on a day the
// labeler is late.
async function loadPool(env) {
  const byId = new Map(SEED.map((item) => [item.id, item]));
  const rows = await env.DB.prepare("SELECT item FROM pool_items").all();
  for (const row of rows.results || []) {
    try {
      const item = JSON.parse(row.item);
      if (item?.id) byId.set(item.id, item);
    } catch {
      // A malformed row is skipped; the next refresh rewrites it.
    }
  }
  const meta = await env.DB.prepare(
    "SELECT value FROM pool_meta WHERE key = 'codebook'"
  ).first();
  const items = [...byId.values()];
  const active = items.filter((item) => item.active !== false);
  const window = [...new Set(active.map((item) => item.date))].sort().slice(-RECENT_DATES);
  return {
    items,
    byId,
    window,
    drawable: active.filter((item) => window.includes(item.date)),
    codebook: meta?.value || POOL_CODEBOOK,
  };
}

// The drawable items this browser has not rated, under any variant of the story.
function unseenItems(answered, pool) {
  return pool.filter((item) => item.active !== false
    && !answered.has(item.id)
    && !(item.same_story || []).some((id) => answered.has(id)));
}

// Whether the item's classifier label comes from the codebook the pool is built
// on. An item that left the draw unconfirmed keeps an older label, which is not
// compared with the people's ratings.
function currentLabel(item, codebook) {
  return (item.codebook || null) === codebook;
}

function publicItem(item) {
  return {
    id: item.id,
    headline: item.headline,
    kicker: item.kicker,
    portal: item.portal,
    portal_name: item.portal_name,
    date: item.date,
    date_label: item.date_label,
  };
}

function shuffle(items) {
  const copy = items.slice();
  for (let index = copy.length - 1; index > 0; index -= 1) {
    const swap = randomInt(index + 1);
    [copy[index], copy[swap]] = [copy[swap], copy[index]];
  }
  return copy;
}

function randomInt(max) {
  const buffer = new Uint32Array(1);
  crypto.getRandomValues(buffer);
  return buffer[0] % max;
}

// --- admin -------------------------------------------------------------------

function authorized(request, env, url) {
  const token = request.headers.get("x-admin-token") || url.searchParams.get("token") || "";
  const expected = env.ADMIN_TOKEN || "";
  if (!token || !expected) return false;
  return timingSafeEqual(token, expected);
}

function timingSafeEqual(a, b) {
  const left = new TextEncoder().encode(a);
  const right = new TextEncoder().encode(b);
  if (left.length !== right.length) return false;
  let diff = 0;
  for (let index = 0; index < left.length; index += 1) diff |= left[index] ^ right[index];
  return diff === 0;
}

async function adminSummary(request, env, url) {
  if (!authorized(request, env, url)) return json({ error: "forbidden" }, 403);
  const pool = await loadPool(env);
  const counts = await env.DB.prepare(
    "SELECT item_id, label, COUNT(*) AS n FROM votes GROUP BY item_id, label"
  ).all();
  const voters = await env.DB.prepare(
    `SELECT v.voter_id, COALESCE(p.name, '') AS name, COUNT(*) AS n,
            MIN(v.created_at) AS first, MAX(v.created_at) AS last
       FROM votes v LEFT JOIN voters p ON p.id = v.voter_id
      GROUP BY v.voter_id
      ORDER BY n DESC, last ASC`
  ).all();
  const totals = await env.DB.prepare(
    `SELECT COUNT(*) AS votes, COUNT(DISTINCT voter_id) AS voters,
            COUNT(DISTINCT item_id) AS answered_items
       FROM votes`
  ).first();
  const voteLabels = await env.DB.prepare(
    "SELECT voter_id, item_id, label FROM votes"
  ).all();

  const countMap = new Map();
  for (const row of counts.results || []) {
    if (!countMap.has(row.item_id)) countMap.set(row.item_id, { neg: 0, neu: 0, pos: 0 });
    countMap.get(row.item_id)[row.label] = row.n;
  }

  const items = pool.items.map((item) => {
    const itemCounts = countMap.get(item.id) || { neg: 0, neu: 0, pos: 0 };
    const total = itemCounts.neg + itemCounts.neu + itemCounts.pos;
    const majority = majorityLabel(itemCounts);
    return {
      id: item.id,
      headline: item.headline,
      kicker: item.kicker,
      portal_name: item.portal_name,
      date_label: item.date_label,
      classifier: item.classifier,
      codebook: item.codebook || null,
      active: item.active !== false,
      theme: item.theme,
      counts: itemCounts,
      total,
      majority,
      agrees: majority && majority !== "tie" && currentLabel(item, pool.codebook)
        ? majority === item.classifier : null,
    };
  });

  const classifierById = new Map(pool.items
    .filter((item) => currentLabel(item, pool.codebook))
    .map((item) => [item.id, item.classifier]));
  const tallies = new Map();
  for (const row of voteLabels.results || []) {
    const classifier = classifierById.get(row.item_id);
    if (!classifier) continue;
    if (!tallies.has(row.voter_id)) tallies.set(row.voter_id, { agrees: 0, disagrees: 0 });
    const tally = tallies.get(row.voter_id);
    if (row.label === classifier) tally.agrees += 1;
    else tally.disagrees += 1;
  }
  let agrees = 0;
  let disagrees = 0;
  for (const tally of tallies.values()) {
    agrees += tally.agrees;
    disagrees += tally.disagrees;
  }

  return json({
    generated_at: new Date().toISOString(),
    active: POOL_ID,
    totals: {
      votes: totals?.votes || 0,
      voters: totals?.voters || 0,
      answered_items: totals?.answered_items || 0,
      agrees,
      disagrees,
    },
    rounds: [{
      id: POOL_ID,
      title: "Banco de manchetes",
      created_at: null,
      items,
      votes: items.reduce((sum, item) => sum + item.total, 0),
      items_with_votes: items.filter((item) => item.total > 0).length,
    }],
    voters: (voters.results || []).map((row) => {
      const tally = tallies.get(row.voter_id) || { agrees: 0, disagrees: 0 };
      return {
        id: row.voter_id,
        name: row.name || null,
        votes: row.n,
        agrees: tally.agrees,
        disagrees: tally.disagrees,
        first: row.first,
        last: row.last,
      };
    }),
  });
}

async function adminExport(request, env, url) {
  if (!authorized(request, env, url)) return json({ error: "forbidden" }, 403);
  const pool = await loadPool(env);
  const result = await env.DB.prepare(
    `SELECT v.batch_id, v.item_id, v.voter_id, COALESCE(p.name, '') AS voter_name,
            v.label, v.duration_ms, v.created_at, b.origin
       FROM votes v
       LEFT JOIN voters p ON p.id = v.voter_id
       LEFT JOIN batches b ON b.id = v.batch_id
      ORDER BY v.created_at ASC, v.id ASC`
  ).all();
  const votes = (result.results || []).map((row) => {
    const item = pool.byId.get(row.item_id);
    return {
      round_id: POOL_ID,
      batch_id: row.batch_id,
      origin: row.origin || null,
      item_id: row.item_id,
      voter_id: row.voter_id,
      voter_name: row.voter_name || null,
      label: row.label,
      label_name: LABEL_NAMES[row.label] || row.label,
      duration_ms: row.duration_ms,
      created_at: row.created_at,
      headline: item?.headline || null,
      kicker: item?.kicker || null,
      portal: item?.portal || null,
      portal_name: item?.portal_name || null,
      date: item?.date || null,
      classifier: item?.classifier || null,
      classifier_raw: item?.classifier_raw || null,
      codebook: item?.codebook || null,
      theme: item?.theme || null,
    };
  });
  const format = (url.searchParams.get("format") || "json").toLowerCase();
  if (format === "csv") {
    const columns = [
      "round_id", "batch_id", "origin", "item_id", "voter_id", "voter_name", "label",
      "label_name", "duration_ms", "created_at", "headline", "kicker", "portal",
      "portal_name", "date", "classifier", "classifier_raw", "codebook", "theme",
    ];
    const lines = [columns.join(",")];
    for (const vote of votes) {
      lines.push(columns.map((column) => csvCell(vote[column])).join(","));
    }
    return new Response("\uFEFF" + lines.join("\n") + "\n", {
      headers: {
        ...securityHeaders(),
        "content-type": "text/csv; charset=utf-8",
        "cache-control": "no-store",
        "content-disposition": 'attachment; filename="pulso-calibracao-votes.csv"',
      },
    });
  }
  return json({
    exported_at: new Date().toISOString(),
    rounds: [{
      id: POOL_ID,
      title: "Banco de manchetes",
      created_at: null,
      codebook: pool.codebook,
      items: pool.items,
    }],
    votes,
  });
}

// GET: the whole pool as the panel sees it (seed plus D1), which is what
// calib/build_pool.py merges the current labels into. POST: the items that
// changed, written to D1. Items are never deleted: an item leaves the draw with
// `active: false`, so old batches and votes still resolve.
async function adminPool(request, env, url) {
  if (!authorized(request, env, url)) return json({ error: "forbidden" }, 403);
  if (request.method === "GET") {
    const pool = await loadPool(env);
    return json({ codebook: pool.codebook, dates: pool.window, items: pool.items });
  }
  const body = await readJson(request);
  const codebook = typeof body?.codebook === "string" ? body.codebook.slice(0, 60) : "";
  const items = Array.isArray(body?.items) ? body.items : null;
  if (!codebook || !items) return json({ error: "invalid_pool" }, 400);
  const invalid = items.filter((item) => !validPoolItem(item)).map((item) => item?.id ?? null);
  if (invalid.length) return json({ error: "invalid_items", ids: invalid.slice(0, 20) }, 400);

  const now = new Date().toISOString();
  const upsert = `INSERT INTO pool_items (id, date, active, item, updated_at)
                  VALUES (?, ?, ?, ?, ?)
                  ON CONFLICT(id) DO UPDATE SET
                    date = excluded.date, active = excluded.active,
                    item = excluded.item, updated_at = excluded.updated_at`;
  const statements = items.map((item) => env.DB.prepare(upsert).bind(
    item.id, item.date, item.active === false ? 0 : 1, JSON.stringify(item), now,
  ));
  statements.push(env.DB.prepare(
    `INSERT INTO pool_meta (key, value) VALUES ('codebook', ?), ('updated_at', ?)
     ON CONFLICT(key) DO UPDATE SET value = excluded.value`
  ).bind(codebook, now));
  for (let index = 0; index < statements.length; index += 100) {
    await env.DB.batch(statements.slice(index, index + 100));
  }
  const pool = await loadPool(env);
  return json({ ok: true, written: items.length, dates: pool.window, drawable: pool.drawable.length });
}

function validPoolItem(item) {
  return item && typeof item === "object"
    && typeof item.id === "string" && /^[0-9a-f]{10}$/.test(item.id)
    && typeof item.headline === "string" && item.headline.length > 0
    && typeof item.date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(item.date)
    && LABELS.has(item.classifier)
    && typeof item.active === "boolean";
}

function majorityLabel(counts) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  if (!entries.length || entries[0][1] === 0) return null;
  if (entries.length > 1 && entries[0][1] === entries[1][1]) return "tie";
  return entries[0][0];
}

function csvCell(value) {
  if (value === null || value === undefined) return "";
  const text = String(value);
  if (/[",\n]/.test(text)) return '"' + text.replaceAll('"', '""') + '"';
  return text;
}

// --- response helpers --------------------------------------------------------

function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      ...securityHeaders(),
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      ...extraHeaders,
    },
  });
}

function securityHeaders() {
  return {
    "content-security-policy": [
      "default-src 'self'",
      "base-uri 'none'",
      "form-action 'self'",
      "frame-ancestors 'none'",
      "img-src 'self' data:",
      "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
      "font-src https://fonts.gstatic.com",
      "script-src 'self'",
      "connect-src 'self'",
    ].join("; "),
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
  };
}

async function readJson(request) {
  try {
    return await request.json();
  } catch {
    return null;
  }
}

export { handleApi, unseenItems };
