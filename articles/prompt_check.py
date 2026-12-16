"""Check a labeler prompt change on frozen headlines before deploying it.

    uv run --with pyarrow python articles/prompt_check.py               # working tree against HEAD
    uv run --with pyarrow python articles/prompt_check.py --base=dd48ef6
    uv run --with pyarrow python articles/prompt_check.py --groups=hand,review-government

Why (18 Nov): codebook 6 added one sentence about market moves and, besides the
market headlines it was meant for, moved 3% to 5% of a day's borderline government
headlines (three Enem reapplication headlines and a Federal Police one left the
government). The hand cases tested before the deploy had almost no borderline
headlines, so it showed up only after the relabel. Any change to the prompt text
moves some borderline answers; this script shows which ones before the deploy.

What it does: the baseline prompt (`articles/labeler.py` at `--base`) labels every
headline in `articles/regression_set.json` twice, the working-tree prompt once, one
headline per call as in production. A headline whose two baseline runs disagree is
noise and is listed apart. Every other headline where the candidate differs from
the baseline (government in or out, or the tone when both call it government) is a
change the prompt caused. The report also lists where the candidate departs from
Pedro's reviewed marks and decisions and from the hand cases' expected answers, and
whether the baseline already departed there.

Pedro's marks are a review, not ground truth: the report says "differs from Pedro's
review", never "wrong". About 1,250 calls and US$ 0.09 for the full set.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SET_FILE = ROOT / "articles" / "regression_set.json"
OUT_DIR = ROOT / "out" / "prompt_check"
CALLS_IN_FLIGHT = 16
COST_PER_CALL = 0.00007  # US$, measured on 18 Nov (992 calls, US$ 0.071)


def government(answer: dict | None) -> bool | None:
    return None if answer is None else answer.get("role") == "subject"


def tone(answer: dict | None) -> str | None:
    """The tone the site counts: only for government headlines, mixed folded into neutral."""
    if not government(answer):
        return None
    value = answer.get("tone")
    return "neutral" if value == "mixed" else value


def reading(answer: dict | None) -> tuple[bool | None, str | None]:
    return government(answer), tone(answer)


def compare(units: list[dict], base: list[list[dict | None]], cand: list[dict | None]) -> dict:
    """Sort every headline into noise, prompt-caused changes and departures from reviews.

    `base` holds one list of answers per baseline run, `cand` the candidate's answers,
    all in the order of `units`.
    """
    report = {"noise": [], "changed": [], "pedro_government": [], "pedro_tone": [], "expected": []}
    for i, unit in enumerate(units):
        runs = [reading(run[i]) for run in base]
        now = reading(cand[i])
        row = {"headline": unit["headline"], "kicker": unit.get("kicker", ""), "group": unit.get("group"),
               "base": runs[0], "candidate": now}
        if len(set(runs)) > 1:
            report["noise"].append({**row, "base_runs": runs})
        elif now != runs[0]:
            report["changed"].append(row)
        if "pedro_government" in unit and now[0] != unit["pedro_government"]:
            report["pedro_government"].append({**row, "pedro": unit["pedro_government"], "decision": unit.get("decision"),
                                               "base_agreed_with_pedro": runs[0][0] == unit["pedro_government"]})
        if "pedro_tone" in unit and now[0] and now[1] != _fold(unit["pedro_tone"]):
            report["pedro_tone"].append({**row, "pedro": unit["pedro_tone"],
                                         "base_agreed_with_pedro": runs[0][1] == _fold(unit["pedro_tone"])})
        if "expect_government" in unit:
            wrong = now[0] != unit["expect_government"] or (
                unit["expect_government"] and "expect_tone" in unit and now[1] != _fold(unit["expect_tone"]))
            if wrong:
                report["expected"].append({**row, "expected": (unit["expect_government"], unit.get("expect_tone"))})
    return report


def _fold(value: str) -> str:
    return "neutral" if value == "mixed" else value


def load_labeler(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def baseline_file(ref: str, folder: Path) -> Path:
    text = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:articles/labeler.py"],
                          check=True, capture_output=True, text=True).stdout
    path = folder / "labeler_base.py"
    path.write_text(text)
    return path


def label_all(module, units: list[dict], roster: dict) -> tuple[list[dict | None], float]:
    def one(unit):
        kinds = "columnist" if unit.get("opinion") else ""
        reply, answer = module.label_unit({"headline": unit["headline"], "kicker": unit.get("kicker", ""), "kinds": kinds},
                                          roster, unit["date"], None)
        return answer, module.cost(reply)
    with ThreadPoolExecutor(max_workers=CALLS_IN_FLIGHT) as pool:
        results = list(pool.map(one, units))
    return [r[0] for r in results], sum(r[1] for r in results)


def show(answer: tuple) -> str:
    gov, value = answer
    return "none" if gov is None else (f"gov/{value}" if gov else "not gov")


def print_report(report: dict, units: int, base_ref: str, cost: float) -> None:
    print(f"\n{units} headlines; baseline {base_ref} twice, working tree once; US$ {cost:.3f}\n")
    print(f"Noise (the two baseline runs disagree): {len(report['noise'])}")
    print(f"Changed by the prompt (baseline runs agree, candidate differs): {len(report['changed'])}")
    for row in report["changed"]:
        print(f"  {show(row['base']):12} -> {show(row['candidate']):12} [{row['group']}] {row['headline'][:90]}")
    sections = (("pedro_government", "Differs from Pedro's review, government or not"),
                ("pedro_tone", "Differs from Pedro's review, tone"),
                ("expected", "Differs from a hand case's expected answer"))
    for key, title in sections:
        rows = report[key]
        new = [r for r in rows if r.get("base_agreed_with_pedro", True)] if key != "expected" else rows
        print(f"\n{title}: {len(rows)} ({len(new)} where the baseline did not)")
        for row in rows:
            note = f" (decision: {row['decision']})" if row.get("decision") else ""
            old = "" if key == "expected" or row["base_agreed_with_pedro"] else "  [baseline too]"
            print(f"  {show(row['candidate']):12}{old} [{row['group']}] {row['headline'][:90]}{note}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="HEAD", help="git ref of the baseline labeler.py (default HEAD)")
    parser.add_argument("--groups", help="comma-separated groups of the set to run (default all)")
    parser.add_argument("--limit", type=int, help="first N headlines only, for a quick look")
    args = parser.parse_args(argv)

    from articles import labeler as candidate
    from articles.label import ROSTER_FILE

    data = json.loads(SET_FILE.read_text())
    units = data["units"]
    if args.groups:
        wanted = set(args.groups.split(","))
        units = [u for u in units if u.get("group") in wanted]
    if args.limit:
        units = units[: args.limit]
    roster = json.loads(Path(ROSTER_FILE).read_text())
    print(f"{len(units)} headlines, {3 * len(units)} calls, about US$ {3 * len(units) * COST_PER_CALL:.2f}", flush=True)

    with tempfile.TemporaryDirectory() as folder:
        base = load_labeler(baseline_file(args.base, Path(folder)), "labeler_base")
        if base.system_prompt(roster, "2026-11-16") == candidate.system_prompt(roster, "2026-11-16"):
            print("note: the working tree has the same prompt as the baseline; every change below is noise")
        run1, c1 = label_all(base, units, roster)
        run2, c2 = label_all(base, units, roster)
        cand, c3 = label_all(candidate, units, roster)

    report = compare(units, [run1, run2], cand)
    print_report(report, len(units), args.base, c1 + c2 + c3)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    out = OUT_DIR / f"{stamp}-{candidate.CODEBOOK}-vs-{args.base}.json"
    out.write_text(json.dumps({"base": args.base, "candidate_codebook": candidate.CODEBOOK, "units": len(units),
                               "cost_usd": round(c1 + c2 + c3, 4), "report": report}, ensure_ascii=False, indent=1))
    print(f"\nwritten {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
