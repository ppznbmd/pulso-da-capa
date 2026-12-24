# Pulso da Capa

Weekly measurement of how much exposure the federal government gets on the
homepages of nine Brazilian news portals: hours on the homepage weighted by
slot, split by effect for the government. Site: `pulsodacapa.com.br`.

## This repository is public

Every commit here is published on GitHub. Before writing anything, ask: would
it be fine on the open web?

- **Never in this repository:** contacts, messages or replies from
  journalists and other people; anything about clients, partners, reports
  made for someone, pricing or commercial plans; the AWS account ID, the
  maintainer's e-mail, paths of this machine (`/home/...`); keys and tokens.
- **Where those go:** the private repository `../pulso-da-capa-bastidores`
  (outreach, weekly reports for partners, commercial notes, private plans).
  Read its `AGENTS.md` before working there. Code always stays here; the
  private side calls the tools of this repository, it never copies them.
- The account's names live in git-ignored files: `config/local.json` (data
  bucket), `infra/backend.hcl` (state bucket), `infra/terraform.tfvars` (alert
  e-mail). Code reads `BUCKET` from the environment or `tools/bucket.py`.
- A pre-commit hook (`.githooks/pre-commit`; enable it with
  `ln -s ../../.githooks/pre-commit .git/hooks/pre-commit`) blocks commits
  that add these. It reads extra private patterns from `.git/info/private-patterns`, which is
  never committed. If it blocks a commit, fix the content; never bypass it
  with `--no-verify`.

## Documents

- `METHOD.md`: the rules behind the numbers, **as they stand today**. When a
  rule changes, rewrite the paragraph so it describes the new rule; no dates,
  no "changed on".
- `ARCHITECTURE.md`: what runs where, as it stands today. Same rule.
- `docs/journal.md`: the history. When a decision is taken or something is
  learned, add a short entry under its date (what changed and the number that
  motivated it, two to five lines). No command-by-command logs, no names of
  private people, nothing from the "never" list above.
- `docs/gold-contract.md`: tables and checks of the weekly calculator.
- `docs/architecture.html`: offline system map. Update it in the same commit
  as any change to the architecture, with a line in its change log.

## Agent hooks

`.pi/extensions/pulso-guard.ts` (pi), `.claude/settings.json` (Claude Code)
and `.codex/hooks.json` (Codex, local file) block `terraform destroy` and any
S3 delete, move or `sync --delete` that touches the data bucket or the
`raw/`, `rendered/`, `shots/` and `runs/` prefixes, and warn at the end of a
run when `infra/` or `readers/` changed without `docs/architecture.html`.
`check_hooks.py` is their test. A blocked command is the hook, not a
suggestion: do not work around it, ask.

## Ground rules

- The raw layer (`raw/`, `rendered/`, `shots/`, `runs/`) cannot be collected
  again. Never delete, move or overwrite anything there.
- Code is deployed by pushing to `main` (the pipeline, see
  `ARCHITECTURE.md`); a push that is not only documents goes to production on
  its own. `terraform apply` by hand is for infrastructure the pipeline blocks,
  and keeps the running image. `infra/build.sh` builds the working tree,
  uncommitted changes included: do not use it to deploy without being asked.
- `terraform apply` applies the whole plan. Pause collection on its own before
  touching names; show the plan in plain words and apply only after approval.
- Never invoke a reader by hand with a `scheduled_time` that already has a
  copy: it replaces the real page.
- `aws lambda invoke` gives up after 60 s and re-sends the request while the
  first run is still working: always pass `--cli-read-timeout 900` for the
  batch Lambdas.
- Keys live in SSM Parameter Store under `/pulso-da-capa/` and, on a laptop,
  in `./.env` (git-ignored). Never in Terraform, never printed.

## Working on the method

- The labeler reads the homepage headline and its kicker, nothing else, and
  sends **one headline per call**. Never batch headlines.
- Before deploying any change to the labeler prompt, run
  `articles/prompt_check.py` (410 fixed headlines, about US$ 0.09) and show
  what moved beyond noise. About 9 of the 410 move from noise alone.
- Check a classifier on a few known cases before paying for a full run, and
  give the cost before any larger paid run.
- Human readings are not ground truth. Agreement between the classifier and a
  person is concordance, never "accuracy", in chat or on the site.
- Tone is never shown as a ranked negativity score; show the split of hours
  and phrase rankings in full.
- The article reader (`articles/fetch.py`) is built and unused; do not wire it
  in without the maintainer saying so.
- Before starting anything long-running (backfill, batch labeling), ask
  whether to set up proactive monitoring with it.
- Routine collection health is the agent's job: read the bucket, the run
  records and the alarm history, and say nothing when everything is clean.

## Working with the maintainer

- The site is in Portuguese. Documents in this repository are in English,
  with technical terms in the original.
- Before asking for a decision, explain it with a concrete example (a real
  headline, what happens in each option), one decision at a time, with a
  recommendation.

## Closing a session

When asked to wrap up ("por hoje é isso" or similar):

1. `git status` and `git diff --stat`: what changed in this session, and what
   was already uncommitted or changed by someone else.
2. Documentation: rules in `METHOD.md` / `ARCHITECTURE.md` rewritten to the
   new state, a journal entry for each decision, `docs/architecture.html` with
   any architecture change, `AGENTS.md` and `CLAUDE.md` kept identical.
   Private matters go to `../pulso-da-capa-bastidores`, not here.
3. Run the tests that cover what changed; say what ran and what could not.
4. Commit in themed commits, messages in English, with the trailers the
   maintainer's global rules ask for. Changes made by someone else go in their
   own commit or stay out.
5. Report what was committed and what is open. Ask before pushing.

If nothing changed, say so and commit nothing.
