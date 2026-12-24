"""How the portals compare over every closed week: `data/standing.json`.

One week is too noisy to tell portals apart, so the comparison averages the
closed weeks since the series began. Each week, a portal's negative share is set
against the median of the other portals'. A portal is `above` or `below` when the
average gap is at least MIN_GAP and a t test over the weeks rejects "no gap" at
ALPHA split over the portals compared (Bonferroni).

It is derived from the published week files alone, so it reads no gold table and
is rebuilt on every run. The week in progress never counts.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from pathlib import Path

MIN_WEEKS = 8
MIN_GAP = 0.05
ALPHA = 0.05
TONES = ("neg", "neu", "pos")


def p_value(t: float, df: int, steps: int = 4000) -> float:
    """Two-sided p of Student's t, by Simpson's rule (the image has no scipy)."""
    t = abs(t)
    if math.isinf(t):
        return 0.0
    scale = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    width = t / steps
    total = sum((1 if i in (0, steps) else 4 if i % 2 else 2) * (1 + (i * width) ** 2 / df) ** (-(df + 1) / 2)
                for i in range(steps + 1))
    return max(0.0, 1 - 2 * scale * total * width / 3)


def shares(week: dict) -> dict[str, dict[str, float]]:
    """Each portal's split of its government hours, for the portals that had any."""
    out = {}
    for row in week.get("portals") or []:
        total = sum(row["gov"][tone] for tone in TONES)
        if total > 0:
            out[row["id"]] = {tone: row["gov"][tone] / total for tone in TONES}
    return out


def build(weeks: list[tuple[str, dict]]) -> dict:
    """The comparison over `weeks`, (Monday, week JSON) pairs of closed weeks."""
    weeks = sorted(weeks, key=lambda item: item[0])
    out = {"from": None, "to": None, "weeks": len(weeks), "min_weeks": MIN_WEEKS,
           "min_gap": MIN_GAP, "portals": []}
    if not weeks:
        return out
    out["from"] = weeks[0][0]
    out["to"] = (dt.date.fromisoformat(weeks[-1][0]) + dt.timedelta(days=6)).isoformat()

    names = {row["id"]: row["name"] for _, week in weeks for row in week.get("portals") or []}
    split = [shares(week) for _, week in weeks]
    found = []
    for portal, name in names.items():
        own, others = [], []
        for week in split:
            rest = [row["neg"] for other, row in week.items() if other != portal]
            if portal in week and rest:
                own.append(week[portal])
                others.append(statistics.median(rest))
        if len(own) >= MIN_WEEKS:
            found.append((portal, name, own, others))

    for portal, name, own, others in found:
        gaps = [row["neg"] - other for row, other in zip(own, others)]
        gap = statistics.fmean(gaps)
        error = statistics.stdev(gaps) / math.sqrt(len(gaps))
        t = gap / error if error else math.copysign(math.inf, gap) if gap else 0.0
        clear = abs(gap) >= MIN_GAP and p_value(t, len(gaps) - 1) < ALPHA / len(found)
        out["portals"].append({
            "id": portal, "name": name, "weeks": len(own),
            # Four decimals: the page rounds to a whole percent, and 36.47% must not become 37%.
            **{tone: round(statistics.fmean(row[tone] for row in own), 4) for tone in TONES},
            "others_neg": round(statistics.fmean(others), 4), "gap": round(gap, 4),
            "standing": ("above" if gap > 0 else "below") if clear else None,
        })
    out["portals"].sort(key=lambda row: (-row["neg"], row["id"]))
    return out


def write(data: Path) -> dict:
    """Read the closed weeks the index lists under `data` and write `standing.json`."""
    index = json.loads((data / "index.json").read_text(encoding="utf-8"))
    weeks = []
    for entry in index.get("weeks", []):
        if not entry.get("open") and entry.get("current_version"):
            path = data / entry["week"] / f"v{entry['current_version']}.json"
            weeks.append((entry["week"], json.loads(path.read_text(encoding="utf-8"))))
    out = build(weeks)
    (data / "standing.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out
