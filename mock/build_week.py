#!/usr/bin/env python3
"""Build mock/week.html: the week page in the proposed editorial direction.

Reads the open week's JSON (real numbers, not invented), keeps only the fields the
page draws, and inlines them into mock/week.template.html. The page is a layout
proposal; it is not the site and is never deployed.

    python3 mock/build_week.py [site/data/2026-10-19/open.json]
"""
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
src = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "site/data/2026-10-19/open.json"
d = json.loads(src.read_text())

cov = d["coverage"]
slim = {
    "generated_at": d["generated_at"],
    "week": d["week"],
    "codebook": d["inputs"]["codebook"],
    "totals": d["totals"],
    "coverage": {k: cov[k] for k in ("hours_expected", "hours_captured", "hours_pending", "gap_hours", "comparable")},
    "coveragePortals": [
        {k: p[k] for k in ("id", "in_series_from", "expected", "captured", "pending", "gap_hours")}
        for p in cov["portals"]
    ],
    "portals": [
        {k: p[k] for k in ("id", "name", "gov", "gov_weighted_hours", "gov_plain_hours", "neg_share", "neg_share_plain",
                           "inconclusive_hours", "stories", "days", "rankable")}
        for p in d["portals"]
    ],
    "ranking": d["ranking"],
    "themes": d["themes"],
    "ministries": d["ministries"],
    "stories": [
        {"t": s["t"], "tone": s["tone"], "tot": s["tot"], "tot_plain": s["tot_plain"], "theme": s["theme"],
         "eh": {k: v for k, v in s["eh"].items() if v}}
        for s in d["stories"]
    ],
    "days": [
        {"date": x["date"], "partial": x["partial"], "partial_reason": x["partial_reason"],
         "tone": x["totals"]["tone"], "hours_captured": x["coverage"]["hours_captured"],
         "hours_expected": x["coverage"]["hours_expected"]}
        for x in d["days"]
    ],
    "weights": json.loads((root / "config/weights.json").read_text()),
}
slim["weights"].pop("_comment", None)

tpl = (root / "mock/week.template.html").read_text()
out = tpl.replace("/*DATA*/null", json.dumps(slim, ensure_ascii=False, separators=(",", ":")))
(root / "mock/week.html").write_text(out)
print(f"mock/week.html written ({len(out) // 1024} KB) from {src.name}, generated_at {d['generated_at']}")
