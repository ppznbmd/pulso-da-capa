#!/usr/bin/env python3
"""Analyse the calibration export and write a review report.

The report compares the majority human reading of each headline with the
classifier label.  It deliberately does not call the result accuracy: there is
no ground truth, and the pool is every eligible story, not a probability sample.

Usage:

    uv run python calib/analyze.py calib/export/votes-20261022-1200.json

The export comes from GET /api/admin/export?format=json (see calib/export.py).
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import statistics
from pathlib import Path

LABELS = ("neg", "neu", "pos")
LABEL_NAMES = {"neg": "negative", "neu": "neutral", "pos": "positive"}
LABEL_PT = {"neg": "negativa", "neu": "neutra", "pos": "positiva"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="JSON export from the admin endpoint")
    parser.add_argument("--out", type=Path, help="report path (default: beside the export)")
    parser.add_argument("--csv", type=Path, help="item summary CSV (default: beside the export)")
    parser.add_argument("--json-out", type=Path, help="machine-readable summary JSON")
    return parser.parse_args()


def majority(counts: dict[str, int]) -> str | None:
    ordered = sorted(counts.items(), key=lambda pair: pair[1], reverse=True)
    if not ordered or ordered[0][1] == 0:
        return None
    if len(ordered) > 1 and ordered[0][1] == ordered[1][1]:
        return "tie"
    return ordered[0][0]


def krippendorff_alpha(units: list[list[str]]) -> float | None:
    """Nominal Krippendorff's alpha for units with at least two ratings."""
    units = [unit for unit in units if len(unit) >= 2]
    if not units:
        return None
    labels = sorted({label for unit in units for label in unit})
    observed = {c: {k: 0.0 for k in labels} for c in labels}
    for unit in units:
        size = len(unit)
        for i, c in enumerate(unit):
            for j, k in enumerate(unit):
                if i == j:
                    continue
                observed[c][k] += 1.0 / (size - 1)
    total = sum(sum(row.values()) for row in observed.values())
    if total <= 1:
        return None
    expected = {c: {k: 0.0 for k in labels} for c in labels}
    for c in labels:
        nc = sum(observed[c].values())
        for k in labels:
            nk = sum(observed[k].values())
            expected[c][k] = (nc * (nc - 1) / (total - 1)) if c == k else (nc * nk / (total - 1))
    do = sum(observed[c][k] for c in labels for k in labels if c != k)
    de = sum(expected[c][k] for c in labels for k in labels if c != k)
    return 1.0 - (do / de) if de else None


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    if not pairs:
        return None
    total = len(pairs)
    po = sum(1 for a, b in pairs if a == b) / total
    pe = 0.0
    for label in LABELS:
        pa = sum(1 for a, _ in pairs if a == label) / total
        pb = sum(1 for _, b in pairs if b == label) / total
        pe += pa * pb
    return (po - pe) / (1 - pe) if pe < 1 else None


def fmt(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.0f}%"


def main() -> None:
    args = parse_args()
    with open(args.export, encoding="utf-8") as handle:
        data = json.load(handle)
    votes = data.get("votes", [])
    rounds = data.get("rounds", [])
    items = {}
    for round_data in rounds:
        for item in round_data["items"]:
            # A pool item that left the draw unconfirmed keeps a label from an older
            # codebook; it is not compared with the people's majority.
            current = (round_data.get("codebook") is None
                       or item.get("codebook") == round_data["codebook"])
            items[(round_data["id"], item["id"])] = {**item, "round_id": round_data["id"],
                                                     "current": current}

    by_item: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for vote in votes:
        by_item[(vote["round_id"], vote["item_id"])].append(vote)

    rows = []
    for key, item in items.items():
        item_votes = by_item.get(key, [])
        counts = {label: 0 for label in LABELS}
        for vote in item_votes:
            counts[vote["label"]] = counts.get(vote["label"], 0) + 1
        n = sum(counts.values())
        maj = majority(counts)
        consensus = (max(counts.values()) / n) if n else None
        rows.append({
            "round_id": item["round_id"],
            "item_id": item["id"],
            "headline": item["headline"],
            "kicker": item.get("kicker") or "",
            "portal_name": item.get("portal_name") or item.get("portal"),
            "date": item.get("date"),
            "date_label": item.get("date_label"),
            "classifier": item["classifier"],
            "classifier_raw": item.get("classifier_raw"),
            "theme": item.get("theme"),
            "n": n,
            "neg": counts["neg"],
            "neu": counts["neu"],
            "pos": counts["pos"],
            "majority": maj,
            "consensus": consensus,
            "current": item["current"],
            "agrees": (maj == item["classifier"]) if maj and maj != "tie" else None,
            "votes": item_votes,
        })

    rounds_in_export = {round_data["id"] for round_data in rounds}
    rows = [row for row in rows if row["round_id"] in rounds_in_export]
    rated = [row for row in rows if row["n"] > 0]
    stale = [row for row in rated if not row["current"]]
    with_majority = [row for row in rows if row["majority"] in LABELS and row["current"]]
    disagreements = sorted(
        [row for row in with_majority if not row["agrees"]],
        key=lambda row: (-row["n"], row["consensus"] if row["consensus"] is not None else 1),
    )
    low_consensus = sorted(
        [row for row in rated if row["n"] >= 2 and row["consensus"] is not None and row["consensus"] <= 0.6],
        key=lambda row: (row["consensus"], -row["n"]),
    )
    ties = [row for row in rated if row["majority"] == "tie"]

    alpha = krippendorff_alpha([[vote["label"] for vote in row["votes"]] for row in rows])
    pairs = [(row["classifier"], row["majority"]) for row in with_majority]
    kappa = cohen_kappa(pairs)
    concordance = (sum(1 for row in with_majority if row["agrees"]) / len(with_majority)
                   if with_majority else None)

    matrix = {classifier: {label: 0 for label in (*LABELS, "tie")} for classifier in LABELS}
    for row in rated:
        if row["current"] and row["majority"] in matrix.get(row["classifier"], {}):
            matrix[row["classifier"]][row["majority"]] += 1

    per_class = {}
    for classifier in LABELS:
        subset = [row for row in with_majority if row["classifier"] == classifier]
        per_class[classifier] = {
            "n": len(subset),
            "same": sum(1 for row in subset if row["agrees"]),
            "rate": (sum(1 for row in subset if row["agrees"]) / len(subset)) if subset else None,
            "ties": sum(1 for row in rated if row["current"] and row["classifier"] == classifier
                        and row["majority"] == "tie"),
        }

    by_voter: dict[str, list[dict]] = collections.defaultdict(list)
    for vote in votes:
        by_voter[vote["voter_id"]].append(vote)
    voter_rows = []
    for voter_id, voter_votes in by_voter.items():
        counts = collections.Counter(vote["label"] for vote in voter_votes)
        durations = [vote["duration_ms"] for vote in voter_votes if isinstance(vote.get("duration_ms"), (int, float))]
        voter_rows.append({
            "id": voter_id,
            "name": next((vote.get("voter_name") for vote in voter_votes if vote.get("voter_name")), None),
            "n": len(voter_votes),
            "neg": counts["neg"],
            "neu": counts["neu"],
            "pos": counts["pos"],
            "median_s": (statistics.median(durations) / 1000) if durations else None,
        })
    voter_rows.sort(key=lambda row: (-row["n"], row["name"] or row["id"]))

    durations = [vote["duration_ms"] for vote in votes if isinstance(vote.get("duration_ms"), (int, float))]
    median_seconds = (statistics.median(durations) / 1000) if durations else None
    fast = sum(1 for duration in durations if duration < 1500)

    coverage = collections.Counter(
        "0" if row["n"] == 0 else "1" if row["n"] == 1 else "2" if row["n"] == 2 else "3+"
        for row in rows
    )

    out = args.out or args.export.with_name("report.md")
    csv_out = args.csv or args.export.with_name("items.csv")
    json_out = args.json_out or args.export.with_name("report.json")

    lines = []
    add = lines.append
    add("# Calibration report")
    add("")
    add(f"Pool: {', '.join(sorted(rounds_in_export))}")
    add(f"Export: `{args.export.name}`")
    add(f"Votes: **{len(votes)}** from **{len(by_voter)}** people; "
        f"{len(rated)} of {len(rows)} headlines have at least one rating.")
    add("")
    add("**This is a calibration review, not an accuracy metric.** There is no ground truth: "
        "the people's reading and the classifier are two readings of the same headline. "
        "The pool is every eligible government story in the label table, deduplicated by story; it is not a probability sample.")
    add("")
    add("## Coverage")
    add("")
    add("| Ratings per headline | Headlines |")
    add("|---|---:|")
    for bucket in ("0", "1", "2", "3+"):
        add(f"| {bucket} | {coverage.get(bucket, 0)} |")
    add("")
    add(f"Median time per rating: **{fmt(median_seconds, 1)} s**; "
        f"{fast} rating(s) under 1.5 s.")
    add("")
    add("## Agreement between people")
    add("")
    add(f"- Krippendorff's alpha (nominal, headlines with 2+ ratings): **{fmt(alpha)}**")
    add(f"- Headlines with a strict majority: **{len(with_majority)}** of {len(rated)} rated")
    add(f"- Ties: **{len(ties)}**")
    add(f"- Headlines with only one rating: **{coverage.get('1', 0)}** "
        "(a majority of one is one person's reading, not a consensus)")
    add("")
    if alpha is None:
        add("Alpha needs at least two ratings on the same headline; with one rating per headline "
            "only the classifier comparison below is meaningful.")
        add("")
    add("## Classifier against the majority")
    add("")
    add(f"- Concordance with the majority: **{pct(concordance)}** "
        f"({sum(1 for row in with_majority if row['agrees'])} of {len(with_majority)})")
    add(f"- Cohen's kappa (classifier vs majority): **{fmt(kappa)}**")
    if stale:
        add(f"- Left out: **{len(stale)}** rated headline(s) whose label is from an older codebook "
            "(they left the draw when the pool was rebuilt and no current label confirmed them)")
    add("")
    add("| Classifier | Human negative | Human neutral | Human positive | Ties | Same-class rate |")
    add("|---|---:|---:|---:|---:|---:|")
    for classifier in LABELS:
        row = matrix[classifier]
        add(f"| {LABEL_NAMES[classifier]} | {row['neg']} | {row['neu']} | {row['pos']} | {row['tie']} | "
            f"{pct(per_class[classifier]['rate'])} ({per_class[classifier]['same']}/{per_class[classifier]['n']}) |")
    add("")
    add("Rows are the classifier label; columns are the majority human label. Ties are outside "
        "the kappa and the same-class rate.")
    add("")
    add("## Disagreements")
    add("")
    if not disagreements:
        add("No headline has a strict human majority different from the classifier.")
    else:
        add("| Headline | Classifier | Human majority | n | Counts (neg/neu/pos) | Consensus |")
        add("|---|---|---|---:|---:|---:|")
        for row in disagreements[:15]:
            add(f"| {row['headline']} | {LABEL_NAMES[row['classifier']]} | "
                f"{LABEL_NAMES[row['majority']]} | {row['n']} | {row['neg']}/{row['neu']}/{row['pos']} | "
                f"{pct(row['consensus'])} |")
    add("")
    add("## Low consensus")
    add("")
    if not low_consensus:
        add("No headline with 2+ ratings has a consensus of 60% or less.")
    else:
        add("| Headline | n | Counts (neg/neu/pos) | Consensus | Classifier |")
        add("|---|---:|---:|---:|---|")
        for row in low_consensus[:15]:
            add(f"| {row['headline']} | {row['n']} | {row['neg']}/{row['neu']}/{row['pos']} | "
                f"{pct(row['consensus'])} | {LABEL_NAMES[row['classifier']]} |")
    add("")
    if ties:
        add("## Ties")
        add("")
        for row in ties:
            add(f"- {row['headline']} ({row['neg']}/{row['neu']}/{row['pos']})")
        add("")
    # Since 23 Oct the site's invite brings people who may have just read the
    # classifier's labels on the site; their ratings are counted apart.
    by_origin: dict[str, list[bool]] = collections.defaultdict(list)
    for vote in votes:
        item = items.get((vote["round_id"], vote["item_id"]))
        if item and item["current"]:
            by_origin[vote.get("origin") or "panel"].append(vote["label"] == item["classifier"])
    if set(by_origin) - {"panel"}:
        add("## By origin")
        add("")
        add("Per rating, against the classifier label. `site` is a batch started from the invite on "
            "the Pulso da Capa site, whose reader may have seen the classifier's labels there.")
        add("")
        add("| Origin | Ratings | Same as classifier |")
        add("|---|---:|---:|")
        for origin, same in sorted(by_origin.items()):
            add(f"| {origin} | {len(same)} | {pct(sum(same) / len(same))} ({sum(same)}/{len(same)}) |")
        add("")
    add("## Per person")
    add("")
    add("| Person | Ratings | Neg | Neu | Pos | Median time |")
    add("|---|---:|---:|---:|---:|---:|")
    for row in voter_rows:
        name = row["name"] or f"anonymous ({row['id'][:8]})"
        add(f"| {name} | {row['n']} | {row['neg']} | {row['neu']} | {row['pos']} | "
            f"{fmt(row['median_s'], 1)} s |")
    add("")
    add("## Notes")
    add("")
    add("- The classifier label is the codebook-4 label of the headline instance, not a verdict on the story.")
    add("- A disagreement is a candidate for the review queue, not proof that either side is wrong.")
    add("- The pool is deduplicated by story; it is not a balanced sample of the week's news.")
    add("")

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with open(csv_out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "round_id", "item_id", "headline", "kicker", "portal", "date", "classifier",
            "theme", "n", "neg", "neu", "pos", "majority", "consensus", "agrees",
        ])
        for row in rows:
            writer.writerow([
                row["round_id"], row["item_id"], row["headline"], row["kicker"],
                row["portal_name"], row["date"], row["classifier"], row["theme"],
                row["n"], row["neg"], row["neu"], row["pos"], row["majority"],
                "" if row["consensus"] is None else f"{row['consensus']:.3f}",
                "" if row["agrees"] is None else int(row["agrees"]),
            ])

    summary = {
        "export": str(args.export),
        "votes": len(votes),
        "voters": len(by_voter),
        "headlines": len(rows),
        "rated": len(rated),
        "with_majority": len(with_majority),
        "ties": len(ties),
        "alpha": alpha,
        "kappa": kappa,
        "concordance": concordance,
        "per_class": per_class,
        "matrix": matrix,
        "median_seconds": median_seconds,
        "fast_ratings": fast,
        "coverage": dict(coverage),
    }
    json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    print(f"wrote {out}")
    print(f"wrote {csv_out}")
    print(f"wrote {json_out}")
    print(f"votes {len(votes)} from {len(by_voter)} people; "
          f"concordance {pct(concordance)}; alpha {fmt(alpha)}; kappa {fmt(kappa)}")


if __name__ == "__main__":
    main()
