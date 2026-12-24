"""Refresh the site with the week so far: calculate, publish and deploy.

    uv run --with "pyarrow,boto3[crt]" python tools/daily.py
    uv run --with "pyarrow,boto3[crt]" python tools/daily.py --no-deploy
    uv run --with "pyarrow,boto3[crt]" python tools/daily.py --local --no-deploy

What one run does, in order:

1. takes the week that contains today (Brasília) and rebuilds it from the raw
   layer, so the page shows the week before it ends;
2. groups each closed day's government headlines into facts, once a day
   (`weekly/story_match.py`, kept in `gold/story_groups/`), for the fact of the day,
   and joins the facts that are angles of one event (`weekly/event_match.py`, its
   own Lambda when `EVENTS_FUNCTION` is set, kept in `gold/story_events/`);
3. writes that week as `open.json`, provisional: it is overwritten every day and
   never writes a correction line (see `weekly/publish.py`);
4. on the first run after a week ends, freezes that week as `v1.json` — the week
   is done when the builder has built its last day and the labeler has labeled
   it, which on a Monday morning is already true;
5. compares the portals over the closed weeks (`weekly/standing.py`);
6. deploys `site/` to Cloudflare Pages unless `--no-deploy`.

Run it after the labeler (04:10 UTC), so the day before is built and labeled.
A missed run of this job is harmless: every run rebuilds the whole week from
silver and the raw layer, so the next one catches up. The slot tables and the
labels it reads are written once a day by the builder and the labeler; since
22 Oct each of those also rebuilds the days of the last week it missed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from weekly import event_match, exposure, publish, standing, story_match  # noqa: E402

SITE = ROOT / "site" / "data"
FIRST_WEEK = "2026-10-19"
BRASILIA = dt.timezone(dt.timedelta(hours=-3))


def week_of(day: dt.date) -> str:
    """The Monday of the week that contains `day`."""
    return (day - dt.timedelta(days=day.weekday())).isoformat()


def weeks_to_run(today: dt.date, index: dict | None) -> list[tuple[str, bool]]:
    """(week, final) pairs: every past week not frozen yet, then the current one.

    `final` weeks are written as a numbered version and frozen; the current week
    is written as `open.json` and rebuilt again tomorrow.
    """
    current = week_of(today)
    frozen = {row["week"] for row in (index or {}).get("weeks", [])
              if not row.get("open") and row.get("current_version")}
    out: list[tuple[str, bool]] = []
    week = dt.date.fromisoformat(FIRST_WEEK)
    while week.isoformat() < current:
        if week.isoformat() not in frozen:
            out.append((week.isoformat(), True))
        week += dt.timedelta(days=7)
    out.append((current, False))
    return out


def run_week(week: str, final: bool, local: bool, site: Path, today: dt.date | None = None,
             match_budget: list[int] | None = None) -> dict:
    """Calculate and publish one week. Returns the publish result.

    The calculator writes gold beside itself and uploads only in `main()`, so the
    flush and the checks are repeated here: publishing reads the newest version
    from the bucket, and a week that failed a check must not be published.
    """
    calculated = exposure.calculate(week, local=local, upload=not local, version=None)
    exposure.summary(calculated)
    if calculated["problems"]:
        raise SystemExit("checks failed: " + "; ".join(calculated["problems"]))
    if not local:
        calculated["sink"].flush_to_bucket()
    budget = match_budget if match_budget is not None else [MATCH_DAYS_PER_RUN]
    budget[0] -= match_closed_days(week, local, today, max_new=budget[0])
    judge_closed_days(week, local, today)
    return publish.publish(week, local=local, upload=not local, version=None,
                           reason=None, from_version=calculated.get("version"),
                           site=str(site), open_week=not final)


def closed_days(week: str, today: dt.date) -> list[str]:
    """The days of `week` that ended before `today` (Brasília)."""
    return [day for day in exposure.week_days(week) if day < today.isoformat()]


# Days matched per run. A day took two to five minutes on 19-25 Oct (election day:
# 2,310 calls), on top of a run that took up to 391 s of its 900 s. One closes per
# morning in normal operation; a longer hole closes over the next mornings.
MATCH_DAYS_PER_RUN = 1


def match_closed_days(week: str, local: bool, today: dt.date | None = None,
                      max_new: int = MATCH_DAYS_PER_RUN) -> int:
    """Group the closed days' headlines into facts, once per day (`weekly/story_match.py`).

    Each step needs the one before it (decided 28 Oct by Pedro): a closed day
    that failed or was left for a later run stops the week here, so the event
    judge and the publish never run on missing facts. Returns how many days it
    tried to match.
    """
    today = today or dt.datetime.now(BRASILIA).date()
    days = closed_days(week, today)
    if not days or max_new <= 0:
        return 0
    gold = publish.Gold(local=local, upload=not local)
    versions = gold.versions(week)
    if not versions:
        return 0
    copies = gold.read(week, versions[-1], "copies")
    names = {portal["id"]: portal["name"] for portal in exposure.load_portals()}
    status = story_match.ensure_days(gold, copies, days, names=names, max_new=max_new)
    gold.flush()
    for day, what in status.items():
        print(f"  facts {day}: {what}")
    missing = {day: what for day, what in status.items() if what.startswith(("failed", "later"))}
    if missing:
        raise SystemExit("facts not ready: " + "; ".join(f"{day} {what}" for day, what in missing.items()))
    return sum(1 for what in status.values() if what.startswith("matched"))


EVENTS_FUNCTION = os.environ.get("EVENTS_FUNCTION")


def judge_closed_days(week: str, local: bool, today: dt.date | None = None) -> dict[str, str]:
    """Join the closed days' facts that are angles of one event (`weekly/event_match.py`).

    On the Lambda this calls the events Lambda and waits for it; from a workstation
    it runs here. A failure stops the week: the publish never goes out with a
    day's facts unjoined (decided 28 Oct by Pedro).
    """
    today = today or dt.datetime.now(BRASILIA).date()
    days = closed_days(week, today)
    if not days:
        return {}
    try:
        if EVENTS_FUNCTION and not local:
            import boto3
            from botocore.config import Config

            client = boto3.client("lambda", region_name=publish.REGION,
                                  config=Config(read_timeout=900, retries={"max_attempts": 0}))
            reply = client.invoke(FunctionName=EVENTS_FUNCTION, Payload=json.dumps({"days": days}).encode())
            body = json.loads(reply["Payload"].read() or b"{}")
            if reply.get("FunctionError"):
                raise RuntimeError(body.get("errorMessage") or reply["FunctionError"])
            status = body.get("days", {})
        else:
            gold = publish.Gold(local=local, upload=not local)
            status = event_match.ensure_days(gold, days)
            gold.flush()
    except Exception as error:  # noqa: BLE001 - reported as the week's failure
        raise SystemExit(f"events failed: {error}")
    for day, what in status.items():
        print(f"  events {day}: {what}")
    failed = {day: what for day, what in status.items() if what.startswith("failed")}
    if failed:
        raise SystemExit("events failed: " + "; ".join(f"{day} {what}" for day, what in failed.items()))
    return status


def refresh(today: dt.date, local: bool, site: Path) -> tuple[list[dict], list[str]]:
    """Run the plan: rebuild the open week, freeze the weeks that ended.

    Returns the publish results and the failures. A week that is not ready (a day
    the builder has not reached, a label table still missing, a day without its
    facts or its events) is not published; the Lambda then deploys nothing.
    """
    gold = publish.Gold(local=local, upload=False)
    plan = weeks_to_run(today, gold.read_json("weeks/index.json"))
    names = ", ".join(f"{week} (final)" if final else f"{week} (open)" for week, final in plan)
    print(f"today {today}, current week {week_of(today)}: {names}")

    results, failures = [], []
    match_budget = [MATCH_DAYS_PER_RUN]  # shared by the weeks of this run
    for week, final in plan:
        try:
            result = run_week(week, final, local, site, today=today, match_budget=match_budget)
        except SystemExit as error:
            failures.append(f"{week}: {error}")
            print(f"  {week}: not ready ({error})")
            continue
        results.append(result)
        publish.summary(result)
        if final:
            print(f"  froze {week} as v1")

    if failures:
        print(f"{len(failures)} week(s) could not be published yet:")
        for line in failures:
            print(f"  {line}")
    return results, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild the week so far and publish the page.")
    parser.add_argument("--local", action="store_true", help="read out/ and write out/gold/")
    parser.add_argument("--no-deploy", action="store_true", help="stop after writing site/data")
    parser.add_argument("--dry-run", action="store_true", help="stage the deploy but do not push")
    parser.add_argument("--site", default=str(SITE), help="where the page reads its data")
    parser.add_argument("--today", help="override today (YYYY-MM-DD), for a test run")
    args = parser.parse_args(argv)

    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(BRASILIA).date()
    _, failures = refresh(today, args.local, Path(args.site))
    try:
        standing.write(Path(args.site))
    except FileNotFoundError as error:  # a workstation may not hold every published week
        print(f"  standing.json not written: {error}")

    if args.no_deploy:
        print("  deploy skipped (--no-deploy)")
        return 1 if failures else 0

    from tools.deploy_site import deploy, files_to_publish, stage

    site_root = Path(args.site).parent
    for path in files_to_publish(site_root):
        print(f"  {path.relative_to(site_root)}  {path.stat().st_size:>8,} B")
    staged = stage(site_root)
    code = deploy(staged, dry_run=args.dry_run)
    if code == 0 and not args.dry_run:
        print("  deployed https://pulsodacapa.pages.dev/")
    return 0 if code == 0 and not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
