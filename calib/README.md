# Calibration panel (`calib/`)

A small Cloudflare site where friends and family rate headlines as negative,
neutral or positive **for the federal government**. The ratings are compared
with the classifier afterwards. The panel is separate from the public Pulso da
Capa site; it exists to calibrate the labeler, not to publish results.

Live at <https://pulso-leitura.pages.dev>. The old
`pulso-leitura.coachdopedro.workers.dev` address redirects there, so a stale
link does not split votes between two hosts.

## What the person sees

1. An entry page explains the task, the three options and the limits. The name
   is optional, and not asked at all of someone who came from the site's invite.
2. One headline per screen, with its kicker and portal. The classifier label is
   never sent to the browser: the rating is blind.
3. Each batch draws up to **10 headlines** the browser has **not rated yet**,
   only from the **two most recent dates** in the pool (Pedro, 23 Oct). The
   batch is stored, so a reload keeps the same questions; a finished batch never
   repeats an item. When it ends, the page shows the recap and asks "Quer
   avaliar mais 10?"; "Parar por aqui" ends there.
4. A browser can send at most **20 ratings per hour**. The limit is checked on
   the server (D1), not only in the browser. A 21st request gets HTTP 429 with
   `Retry-After`; the page shows a countdown.
5. A second ceiling of **100 ratings per hour per IP hash** catches someone who
   clears the browser storage. It is deliberately high enough for a family
   behind one router.
6. After two batches the hourly limit is reached. When there are unseen
   headlines left, the person can come back after the hour; the draw is new,
   and none of the earlier questions comes back.
7. When a session ends, the page shows a recap of it: how many of the answers
   agreed with the classifier, in full ("Você concordou com o classificador em
   4 de 10 manchetes"), and, behind a click, each headline with the person's
   label, the classifier's label and whether the two agreed. The labels are
   sent only after the batch is finished (`GET /api/summary`), because a
   finished item never comes back and the next session is blind again.

**Invite from the site (23 Oct).** The Pulso da Capa page shows a small card
after 30 s of visible use with at least one scroll, click or key press:
"Quer contribuir com o Pulso?". It links here with `?origem=site`; the page
keeps that in `localStorage`, drops it from the address bar and sends
`origin: "site"` with every batch, stored in `batches.origin` and exported per
vote. Someone who just read the site may have seen the classifier's label for
the same headline, so `analyze.py` reports those ratings apart ("By origin").
Closing the card (×, "Agora não", Esc) means it never comes back in that
browser; whoever clicked through is invited again five days later.

No signup, no email. The panel stores an anonymous browser id (cookie plus
`localStorage`), the optional name, the ratings, the time spent on each
headline, the user agent and a salted hash of the IP address. The raw IP is not
stored.

## Why a pool, not a fixed round

The pool holds every eligible government story from the silver labels,
deduplicated by story: `role=subject`, both label passes agreed, and one of the
three tones. The server draws up to **10 unseen items** per batch from the items
of the two most recent dates in the draw (the dates the pool has, not the
calendar, so a late labeler does not empty the panel). The draw is random.

The pool is **append-only** and lives in D1 since 23 Oct (`pool_items`, one row
per item with the item as JSON; `pool_meta` holds the current codebook). The
handler reads the bundled seed (`worker/src/pool.generated.js`, the 351 items of
19–21 Oct) and lays the D1 rows over it by id. A refresh never deletes, so an
open batch or an old vote never points to an item that disappeared. D1 stores which items that browser already
answered; the next draw excludes them.

Only items with `active: true` are drawn. A rebuild takes an item out of the
draw, without removing it, in three cases (`retired` gives the reason):

- **Not confirmed by the current codebook:** its own headline is no longer
  eligible in the current labels and it reports no story still in the draw. It
  keeps its old label, and `codebook` names the codebook that label came from.
- **Same story as another item:** an older pool item, or the item of a new
  variant, reports the same story. The item that stays lists the others in
  `same_story`, and a browser that rated any of them is not asked the story
  again.
- **Two tones:** a variant of the same story came back with another tone.

"Same story" is a direct match between two headlines (`same_story()` in
`build_pool.py`, sequence ratio 0.65 or more), stricter than the clusters,
which grow by token union and can hold two stories. Every item records the
codebook of its label; the admin page and `analyze.py` compare the people only
with labels from the pool's current codebook.

The pool JSON keeps the classifier label. The API uses it only in the admin
summary and export; `publicItem()` strips it before the API response.

## Architecture

- **`pages/` is the site.** Cloudflare Pages serves the static pages from
  `pages/public/` and runs the API as a Pages Function in
  `pages/functions/api/[[path]].js`.
- **`worker/` holds the API handler and the legacy redirect.** The Pages
  Function imports `handleApi` from `worker/src/index.js`. The Worker itself
  only 301-redirects its old `workers.dev` address to the Pages URL; it does not
  serve the API or the pages anymore.
- **D1 `pulso-da-capa-leitura`** is shared by both. The pages project and the
  Worker use the same database, the same admin token and the same IP salt.
- **The pool is in D1**, refreshed every morning by the daily Lambda
  (`tools/lambda_run.py`, after the page deploy) through
  `build_pool.daily_refresh()`: it reads the labels of the codebook in
  production (`CODEBOOK` in `articles/labeler.py`) for the two most recent
  days only, adds what is new and leaves older items as they are, except that
  one whose story came back with another tone leaves the draw. When the pool
  carries another codebook, it reads every day instead. It posts the items that changed to `POST /api/admin/pool` with the admin token from Parameter Store
  `/pulso-da-capa/leitura` (`{"admin_token": ..., "url": ...}`). A failure there
  fails the run (and its alarm) after the page is out.
- **`worker/src/pool.generated.js`** is the frozen seed of 19–21 Oct; nothing
  rewrites it any more. The old `rounds/` files are the fixed-round archive.

## Files

| Path | What is there |
|---|---|
| `build_pool.py` | Reads the silver labels (local or `--bucket`), clusters story variants, merges them into the panel's pool and posts what changed. The daily Lambda runs the same `refresh()`. |
| `pool/pool.json` | The seed pool of 19–21 Oct, with the private classifier fields. Frozen since 23 Oct. |
| `build.py` | The old fixed-round builder, kept for the archive. Not used by the live site. |
| `curation/2026-10-21-r1.json` | The ids of the old first round. Archive. |
| `rounds/2026-10-21-r1.json` | The old frozen round. Archive. |
| `pages/public/` | The entry page, voting screen, admin page, styles and `_headers`. |
| `pages/functions/api/[[path]].js` | The Pages Function: every `/api/*` request goes to the shared handler. |
| `pages/wrangler.toml` | Pages project, D1 binding and the two limits. |
| `worker/src/index.js` | The shared API handler (`handleApi`) and the old-address redirect. |
| `worker/src/pool.generated.js` | The seed, generated from `pool/pool.json` before 23 Oct; imported by the handler. Do not edit. |
| `worker/wrangler.toml` | The legacy Worker that redirects to Pages. |
| `worker/schema.sql` | D1 tables (`voters`, `batches`, `votes`) and indexes for a fresh database. |
| `worker/migrate-002-pool.sql` | One-time migration of the 21 Oct database to the batch schema. |
| `worker/migrate-003-live-pool.sql` | One-time migration of 23 Oct: `pool_items`, `pool_meta` and `batches.origin`. |
| `export.py` | Downloads the admin export to `calib/export/`. |
| `analyze.py` | Builds the review report, the item CSV and the summary JSON. |

## First deploy

The D1 database is `pulso-da-capa-leitura` (id
`d8a22076-adc5-4f34-b947-7393f4552afb`). The Pages project is `pulso-leitura`.

```bash
cd calib/pages

# once: fresh database
npx wrangler d1 execute pulso-da-capa-leitura --remote --file ../worker/schema.sql

# once: the 21 Oct database used the fixed-round schema
# npx wrangler d1 execute pulso-da-capa-leitura --remote --file ../worker/migrate-002-pool.sql
# once: the pool in D1 and the batch origin (23 Oct)
# npx wrangler d1 execute pulso-da-capa-leitura --remote --file ../worker/migrate-003-live-pool.sql

# once: set the two secrets (the shell must not print them)
set -a; . ../.env; set +a
printf '%s' "$CALIB_ADMIN_TOKEN" | npx wrangler pages secret put ADMIN_TOKEN --project-name pulso-leitura
printf '%s' "$IP_SALT"        | npx wrangler pages secret put IP_SALT --project-name pulso-leitura

# first deployment and every update
npx wrangler pages deploy public --project-name pulso-leitura --branch main
```

The Worker redirect is already deployed. If it ever needs to be recreated or
the Pages origin changes:

```bash
cd calib/worker
npx wrangler deploy
```

`calib/.env` is git-ignored and holds `CALIB_ADMIN_TOKEN`, `IP_SALT` and
`CALIB_URL`. The admin token is also what opens `/admin/`; it is never put in a
URL by the page.

## Build the pool

The daily Lambda does this every morning. By hand, from a workstation (the token
comes from `calib/.env` and is never printed):

```bash
uv run --with pyarrow --with "boto3[crt]" python calib/build_pool.py --bucket --dry-run   # counts only
uv run --with pyarrow --with "boto3[crt]" python calib/build_pool.py --bucket
```

Without `--bucket` it reads the local `out/labels/` files of codebook
`pulso-da-capa-5`. It reads the pool from the panel (`GET /api/admin/pool`),
merges the labels and posts only the items that changed; the last line says
which dates the panel now draws from and how many items that is. A second run
right after the first can still write a handful of items (a variant link that
only appears once the new items exist); the third writes nothing. No deploy is
needed: the pool is data, not code. `GET /api/health` reports the dates and the
size of the draw.

The old `build.py` and `rounds/` files are kept as the record of the first fixed
round; they are not part of the live flow.

## Export and analysis

```bash
uv run python calib/export.py
uv run python calib/analyze.py calib/export/votes-YYYYMMDD-HHMM.json
```

The report is written beside the export (`report.md`, `items.csv`,
`report.json`). It contains:

- how many ratings each headline got;
- Krippendorff's alpha between people (needs two or more ratings per headline);
- the classifier versus the human majority: confusion matrix, concordance and
  Cohen's kappa;
- disagreements, low-consensus headlines and ties;
- per-person counts and median time.

**The report is not an accuracy metric.** The people are not ground truth, and
the pool is every eligible story, not a probability sample. The report calls the
number *concordance*, lists disagreements as review candidates and explicitly
says a one-rating majority is one person's reading.

## Admin page

`/admin/` asks for the token, then shows the number of people, ratings,
agreements and disagreements, the per-headline counts, the classifier label,
the human majority and whether they agree. The "Por pessoa" table gives each
person's ratings, how many of them agreed with the classifier and how many did
not, with a totals row at the bottom. Agreement is per rating against the
classifier label, so there is no tie: it is not the per-headline majority. It
also downloads the raw votes as CSV or JSON. The page is
`noindex` and `robots.txt` disallows the whole site.

## Local development

```bash
cd calib/pages
cp .dev.vars.example .dev.vars   # then put local values in it
npx wrangler d1 execute pulso-da-capa-leitura --local --file ../worker/schema.sql
npx wrangler pages dev public --port 8790   # or the `leitura` entry in .claude/launch.json
```

The local database lives under `calib/pages/.wrangler/` (git-ignored). The
Pages dev server reads `ADMIN_TOKEN` and `IP_SALT` from `.dev.vars`. If the
local database already has the old fixed-round schema, delete
`calib/pages/.wrangler/` or apply `../worker/migrate-002-pool.sql` and
`../worker/migrate-003-live-pool.sql` once. To fill the local pool, run
`build_pool.py --bucket --url http://localhost:8790` with
`CALIB_ADMIN_TOKEN` set to the local `ADMIN_TOKEN`.

## Tests

```bash
node --test calib/tests/test_worker.mjs                      # API handler, D1 on node:sqlite
uv run --with pytest --with pyarrow pytest calib/tests -q    # pool building and the report
```

The Worker test imports `worker/src/index.js` directly and stands D1 in with an
in-memory `node:sqlite` database built from `worker/schema.sql`, so every query
runs for real without Wrangler.

## Notes and limits

- The Pages project and the Worker use `compatibility_date = "2026-09-30"`
  because the local workerd binary bundled with Wrangler 4.140 supports dates up
  to that day. The date is not load-bearing for this API.
- The IP hash ceiling is per IP, not per household member. If several people
  share a router, 100 ratings per hour is the practical cap.
- Clearing cookies and `localStorage` gives a new voter id. The IP ceiling is
  the only defence against that, and it is intentionally generous.
- The recap is the one place the classifier label reaches the browser. It only
  covers a finished batch, never an open one, and the count is presented as
  concordance with the classifier, not as a score for the person: the people
  are not ground truth. The trade-off is that a person who does several
  sessions can learn the classifier's habits; Pedro accepted it on 22 Oct.
- `pool/pool.json` is committed because it is the seed pool. It contains public
  headlines and the classifier label, not secrets. The old `rounds/` files are
  archive only.
- The handler reads the whole pool from D1 on every request. At a few hundred
  items a day that is small; past a few thousand, read only the drawable dates
  and the ids a batch needs.
- Reading every day (a new codebook, or `build_pool.py` run by hand) clusters
  every label row, which grows quadratically with the days: about two minutes on
  a laptop at 68 days. After labels change under the same codebook, run it by
  hand: the daily refresh does not look at older days.
- A custom domain such as `leitura.pulsodacapa.com.br` can be attached to the
  Pages project later; the Worker redirect would then need its `PAGES_ORIGIN`
  env var updated to the custom domain.
