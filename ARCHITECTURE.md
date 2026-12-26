# Architecture

What runs, where, and in what order. The method behind the numbers is in
[`METHOD.md`](METHOD.md); a drawn system map is in `docs/architecture.html`
(open it offline); how the system got here is in
[`docs/journal.md`](docs/journal.md).

## The daily chain

```
every hour        00:30 BRT          01:10 BRT           02:10 BRT
readers (9) ───▶  slot builder ───▶  labeler ─────────▶  daily job ────────────────▶ site
raw pages         silver/slots       silver/headlines    gold copies, facts,        Cloudflare
screenshots       silver/coverage    silver/labels       events, weekly JSON        Pages
run records                                              reader check, panel pool
```

Everything runs on AWS in `sa-east-1`, so requests leave from a Brazilian
address. Each step reads what the previous one wrote to S3; there is no
database server.

| Step | Lambda | Schedule (UTC) | Code |
|---|---|---|---|
| Homepage readers | `pulso-da-capa-reader-<portal>`, one per portal | every hour | `readers/reader.py` |
| Slot builder | `pulso-da-capa-builder` | 03:30 | `slots/lambda_run.py` |
| Labeler | `pulso-da-capa-labeler` | 04:10 | `articles/lambda_run.py` |
| Daily job | `pulso-da-capa-daily` | 05:10 | `tools/lambda_run.py`, `tools/daily.py` |
| Event judge | `pulso-da-capa-events` | called by the daily job | `weekly/event_match.py` |
| Reader check | `pulso-da-capa-reader-check` | :20 every third hour | `tools/reader_check.py` |

All of them use one container image (Playwright and the Lambda runtime), built
by `infra/build.sh`; an environment variable picks the handler and the portal.

### 1. Readers

Each run fetches the desktop and phone homepage over plain HTTP and stores
them gzipped, exactly as received. Portals that build the page with JavaScript
(g1, Terra, Metrópoles, Gazeta do Povo) are also rendered in headless Chromium.
Gazeta do Povo is scrolled to the end of the page (`scroll_to_end`), because its
recommendation blocks load only when they are on screen. Every third
hour the run keeps a 2,500 px desktop screenshot, stored straight in Glacier
Instant Retrieval. Each run writes a record to `runs/` with status, size,
link count and health.

Portals under `collect_only` in `config/portals.json` (Gazeta do Povo and
Jovem Pan, whose raw page is complete without a browser) are
collected and health-checked like the others, but the slot builder, the
labeler and the weekly calculator do not read that list, so they never enter
the numbers or the site.

The raw layer is the only irreplaceable data: a parser can be fixed and run
again over stored pages, a missed page is lost. Nothing ever deletes or
rewrites it.

### 2. Slot builder

Rebuilds the Brasília day that just ended for every portal: one slot rule per
portal (`slots/<portal>.py`, shared model in `slots/common.py`) turns each
copy into ordered rows. `check_layout` flags copies where a heading appears
above rank 1 without becoming a row, or where several headlines collapse onto
one top link, which is how breaking-news templates show up. Two flagged copies
in a portal-day fail the run. A new rule version writes beside the old output.

A scheduled run also rebuilds, as time allows, any day of the last week that
has no coverage file, so a missed night catches up on its own.

### 3. Labeler

Builds the day's headline table (one row per headline instance: portal, link,
headline, kicker) and labels every unit twice, one headline per call, with
DeepSeek Flash (`articles/labeler.py`). It also catches up one missed day per
run.

### 4. Daily job

1. Rebuilds the week that contains today from the silver tables
   (`weekly/exposure.py`): the collection grid, the counted page, weights,
   the label join and coverage.
2. Matches stories across portals for each closed day not matched yet
   (`weekly/story_match.py`, at most one new day per run), then calls the
   event judge (`weekly/event_match.py`).
3. Computes the figures (`weekly/figures.py`), following each day's facts across
   the week through their shared links, and publishes the week
   (`weekly/publish.py`): `open.json` for the week in progress, a frozen
   `v<n>.json` once it closes.
4. Compares the portals over the closed weeks (`weekly/standing.py`), from the
   published week files, into the site's `data/standing.json`.
5. Deploys the site through the Cloudflare Pages API (`tools/cloudflare.py`)
   and checks that the live site serves what was just deployed.
6. Checks the readers' run records for the past 24 hours and refreshes the
   calibration panel's pool from the two most recent labelled days (every day
   when the codebook changed).

Each step needs the one before it. If matching or the judge fails, nothing is
published and the page stays as it was the day before, with an alarm.

## Storage

One versioned bucket, `pulso-da-capa-data-<account>`, in three layers:

```
raw/<portal>/<device>/<date>/<HHMM>Z.html.gz      as received (UTC paths)
rendered/...                                      browser-rendered copies
shots/...jpg                                      screenshots every 3 hours
runs/<portal>/<date>/<HHMM>Z.json                 one record per run

silver/slots/portal=/device=/rule=/date=/         one slot of one copy
silver/coverage/portal=/device=/date=/            one stamp on the collection grid
silver/headlines/portal=/date=/                   one headline instance
silver/labels/model=/codebook=/date=/             one headline under one codebook

gold/copies/, gold/exposure/week=/v=/             weekly tables
gold/story_groups/date=/, gold/story_events/date=/  facts and events of a day
gold/weeks/<monday>/v<n>.json                     one week as the site shows it
```

Silver and gold are Parquet in Hive-style folders, read with DuckDB and
PyArrow. The version is in the path, so a new rule, codebook or correction
lands beside the old output. Dates are Brasília days; weeks are named by
their Monday. The table schemas and the checks the weekly calculator must
pass are in [`docs/gold-contract.md`](docs/gold-contract.md).

Raw and rendered pages move to Glacier Instant Retrieval after 30 days;
non-current versions under `silver/` and `gold/` expire after three days, and
under the other prefixes they are kept.

## The site

A static page (`site/index.html`) that reads the weekly JSON files. No server
and no database. It is served by Cloudflare Pages on `pulsodacapa.com.br`.
The same files are also reachable on the `pages.dev` address, which sends
`X-Robots-Tag: noindex` so only the domain is indexed. Visits are counted by
Cloudflare Web Analytics, without cookies.

The static files ship inside the container image, so a change to the page
goes out with the next build and the next daily run.

## Calibration panel

`calib/` is a separate Cloudflare Pages site with a Pages Function and a D1
database. It draws headlines from the two most recent labelled days, 10 per
batch and 20 per browser per hour, and never shows the model's label until the
batch ends. IPs are stored only as a salted hash, for the rate limit. It reads
the labels and writes nothing back to S3. Details in
[`calib/README.md`](calib/README.md).

## Alerts

- Every batch Lambda has an error alarm, and all of them feed one composite
  alarm that emails, so a failure that hits everything is one email.
- Readers have no CloudWatch alarm of their own. The reader check reads
  `runs/` every three hours and emails when a portal has two bad hours in the
  last three (a missing run counts as bad), and again when it recovers. The
  daily job runs the same check as a backstop.

## Secrets

API keys (DeepSeek, Cloudflare, the panel's admin token, TypeSafe) are
`SecureString` parameters in SSM Parameter Store under `/pulso-da-capa/`,
created by hand so they never sit in Terraform state. Each Lambda role can
read only the parameter it uses. `tools/secret.py` reads them.

## Infrastructure as code

Terraform in `infra/` (state bucket and image repository in
`infra/bootstrap/`). Code is deployed by the pipeline below. To change
infrastructure:

```bash
cd infra && terraform plan && terraform apply
```

With no `image_digest`, this keeps the image that is running (read from the
daily Lambda). To deploy code by hand, `infra/build.sh` builds the working
tree, pushes it and prints the `apply` command with the new digest.

`terraform apply` applies the whole plan. To pause collection, disable the
schedules on their own before touching anything else.

### Deploy pipeline

`infra/pipeline/` defines a CodePipeline that does the same from a push to
`main`: tests, image build and `terraform plan` in CodeBuild, then `apply` of
that saved plan with no one reviewing it. Pushes that touch only documents do
not start it. It is a separate Terraform root, applied by hand, so the pipeline
never changes itself.

Before the apply, `tools/plan_gate.py` reads the plan and lets through only a
new image on existing Lambdas. Anything else (a schedule, a role, the bucket, a
new portal, an environment variable) stops the pipeline, and the change is
applied by hand. The build role can change nothing but the Lambdas' code, so
this does not rest on the script alone. A failed build emails the alert topic.
The gate does not judge the code inside the image: that is what the tests are
for.

Its two parameters are created by hand, like the keys:
`/pulso-da-capa/deploy/alert_email` (`SecureString`) and
`/pulso-da-capa/deploy/collect` (`String`, `true` or `false`). After changing
anything in `infra/pipeline/` or in the gate:
`cd infra/pipeline && terraform init -backend-config=../backend.hcl && terraform apply`.

The `pulso-da-capa` connection to GitHub is authorized once, by hand, in the
console (Developer Tools > Settings > Connections).

Since the pipeline applies images on its own:

- To pause collection, set the `collect` parameter too, or the next deploys
  stop at the gate.

## Cost

Measured in October and November 2026: about US$ 10 a month on DeepSeek
(labels, matching and the event judge) and under US$ 10 on AWS (Lambda just
past the free tier, S3, one composite alarm). The site and the panel run on
Cloudflare's free tier.

## Running locally

Requirements: [`uv`](https://docs.astral.sh/uv/), Python 3.12, AWS credentials
for your own account, Docker and Terraform ≥ 1.10 for deploys. There is no
project virtualenv; scripts run with `uv run --with ...`.

```bash
# all tests (no AWS needed)
uv run --with "selectolax,pyarrow,pytest,boto3,requests" python -m pytest -q

# collection health for the last 24 hours
uv run --with "boto3[crt]" python readers/status.py 24

# copy one portal's stored pages into cache/, then build its slot lists
uv run --with "boto3[crt]" python tools/fetch_raw.py g1 desktop 2026-10-20
uv run --with "selectolax,pyarrow,boto3[crt]" python slots/build.py all desktop 2026-10-20

# review a slot rule on the live page: annotated screenshot + local review page
uv run --with "playwright,selectolax,requests" python tools/review.py g1

# preview the site with local data
python3 -m http.server 8778 --directory site
```

The account's names stay out of the repository. Before running anything
against AWS, create three git-ignored files from their examples:

| File | From | Holds |
|---|---|---|
| `config/local.json` | `config/local.example.json` | the data bucket's name (or set `BUCKET`) |
| `infra/backend.hcl` | `infra/backend.hcl.example` | the Terraform state bucket |
| `infra/terraform.tfvars` | `infra/terraform.tfvars.example` | the alert e-mail and the collection switch |

Then `cd infra && terraform init -backend-config=backend.hcl`.
