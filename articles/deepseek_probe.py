"""DeepSeek probe: label the same headline instances with an instruction-following model.

    uv run --with "pyarrow" python articles/deepseek_probe.py /tmp/known15.json
    uv run --with "pyarrow" python articles/deepseek_probe.py /tmp/known15.json --effort=high --batch=15
    uv run --with "pyarrow" python articles/deepseek_probe.py 2026-10-20 --local --limit=40

Why: Jev returns choice + probabilities under a fixed codebook, and on the known
cases it kept leaning neutral and mixing themes. This probe sends the same task as
a written prompt to DeepSeek Flash, with the government roster in the prompt, and
prints the labels plus what the calls cost. It writes nothing to `silver/`; it is
for comparing engines on the same headlines.

The prompt is not written here: it is imported from `articles/labeler.py`, so the
probe and the daily job cannot drift apart. It encodes the same rules as
`articles/label.py` (decision 7.4), plus two things the Jev criteria could not say
clearly: where the government ends (agencies and state companies in,
STF/PGR/Congress/Central Bank out) and what the election campaign is.

Cost uses the DeepSeek Flash prices the Radar de Rolês project pays off-peak
(US$ 0.15/M prompt, 0.003/M cached, 0.60/M output); check the panel before trusting
the number for a big run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from articles.label import ROSTER_FILE  # noqa: E402
from articles.labeler import chat, cost, parse, system_prompt, user_prompt  # noqa: E402

FIELDS = ("role", "tone", "theme", "ministry")


def merge(passes: list[dict]) -> dict:
    """Per-field agreement across passes: a field keeps its value only when every pass agrees."""
    merged = []
    for i, unit in enumerate(passes[0]["units"]):
        labels = [run["labels"].get(str(i), {}) for run in passes]
        row = {"portal": unit["portal"], "url": unit["url"], "headline": unit["headline"],
               "kicker": unit["kicker"], "max_weight": unit.get("max_weight")}
        for field in FIELDS:
            values = [label.get(field) for label in labels]
            agreed = len(set(values)) == 1
            row[field] = values[0] if agreed else None
            row[f"agree_{field}"] = agreed
            if not agreed:
                row[f"{field}_values"] = values
        merged.append(row)
    return {"units": passes[0]["units"], "labels": merged}


def agreement_stats(merged: dict) -> dict:
    rows = merged["labels"]
    subject_agreed = [r for r in rows if r["agree_role"] and r["role"] == "subject"]
    return {
        "items": len(rows),
        "role_agreed": sum(r["agree_role"] for r in rows),
        "role_agreed_subject": len(subject_agreed),
        "tone_agreed_of_subject": sum(r["agree_tone"] for r in subject_agreed),
        "theme_agreed_of_subject": sum(r["agree_theme"] for r in subject_agreed),
        "ministry_agreed_of_subject": sum(r["agree_ministry"] for r in subject_agreed),
        "all_fields_agreed": sum(all(r[f"agree_{f}"] for f in FIELDS) for r in rows),
    }


def main(argv: list[str]) -> None:
    effort = ([a.split("=", 1)[1] for a in argv if a.startswith("--effort=")] or [None])[0]
    passes = int(([a.split("=", 1)[1] for a in argv if a.startswith("--passes=")] or ["1"])[0])
    batch_size = int(([a.split("=", 1)[1] for a in argv if a.startswith("--batch=")] or ["15"])[0])
    save_to = ([a.split("=", 1)[1] for a in argv if a.startswith("--save=")] or [None])[0]
    args = [a for a in argv if not a.startswith("--")]
    units = json.loads(Path(args[0]).read_text())
    roster = json.loads(ROSTER_FILE.read_text())
    date = units[0]["date"] if units else "2026-10-19"

    replies, runs = [], []
    for n in range(max(1, passes)):
        run_labels = {}
        batches = range(0, len(units), batch_size)
        for start in batches:
            batch = units[start:start + batch_size]
            reply = chat([{"role": "system", "content": system_prompt(roster, date)},
                          {"role": "user", "content": user_prompt(batch, date)}], effort)
            replies.append(reply)
            for i, label in parse(reply["text"]).items():
                run_labels[str(int(i) + start)] = label
            print(f"pass {n + 1}/{passes} batch {start // batch_size + 1}: {reply['prompt_tokens']} in "
                  f"({reply['cached_tokens']} cached), {reply['output_tokens']} out, US$ {cost(reply):.4f}",
                  file=sys.stderr)
        runs.append({"units": units, "labels": run_labels})

    merged = merge(runs) if passes > 1 else {"labels": [dict(runs[0]["labels"].get(str(i), {}), agree_role=True,
                                                            agree_tone=True, agree_theme=True,
                                                            agree_ministry=True) for i in range(len(units))]}
    labels = merged["labels"]
    if save_to:
        Path(save_to).parent.mkdir(parents=True, exist_ok=True)
        Path(save_to).write_text(json.dumps({"units": units, "labels": labels}, ensure_ascii=False, indent=1))

    for i, unit in enumerate(units):
        label = labels[i]
        def show(field):  # a field that the passes did not settle is shown as "?"
            value = label.get(field)
            return value if value is not None else "?"
        print(f"{i + 1:3d} [{unit['portal']:10s}] {unit['headline'][:90]}")
        print(f"      papel={show('role'):9s} tom={show('tone'):8s} tema={show('theme'):26s} "
              f"ministério={show('ministry')}")

    total = sum(cost(r) for r in replies)
    summary = {
        "model": replies[0]["model"] if replies else None,
        "effort": effort or "disabled",
        "passes": passes,
        "items": len(units),
        "batches": len(replies),
        "prompt_tokens": sum(r["prompt_tokens"] for r in replies),
        "cached_tokens": sum(r["cached_tokens"] for r in replies),
        "output_tokens": sum(r["output_tokens"] for r in replies),
        "seconds": round(sum(r["seconds"] for r in replies), 1),
        "usd_total": round(total, 4),
        "usd_per_item": round(total / max(1, len(units)), 5),
        "usd_per_day_200_items": round(total / max(1, len(units)) * 200, 3),
        "usd_per_month_6000_items": round(total / max(1, len(units)) * 6000, 2),
    }
    if passes > 1:
        summary["agreement"] = agreement_stats(merged)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
