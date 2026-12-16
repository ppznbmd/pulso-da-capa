"""Headline table: one row per story as one portal showed it, plus the keyword filter.

    uv run --with "pyarrow" python articles/headlines.py 2026-10-19..2026-10-20 --local
    uv run --with "pyarrow,boto3[crt]" python articles/headlines.py 2026-10-19..2026-10-20 --upload

The pulse reads the headline, not the article (decided 20 Oct): the portal's
choice of words on the homepage is what the site measures. A story can appear
with more than one headline in a day, and across days, so the unit here is
`(portal, url, headline, kicker)` and not the URL alone. The labeler attaches a
label to each unit and the exposure job joins on the same four fields.

The keyword filter answers one question: could this headline be about the
federal government? It is deliberately generous (high recall), because the model
decides afterwards whether the government is the subject of the main fact
(decision 7.4). It matches, in the headline and kicker:

- the roster of people in office on that date (`config/roster.json`, with
  `inicio`/`fim`; a minister who left is not matched after the date he left);
- the generic government terms: "governo federal", "governo Lula", "Planalto",
  "ministério da/do/das/dos", "ministro(a) da/do", "presidente Lula";
- and it drops the generic ministry term when the text has the STF/TSE/STJ/TCU
  exception ("ministro do STF" is not a government minister).

Output, one row per unit:

    out/headlines/portal=<portal>/date=<date>/headlines.parquet
    silver/headlines/portal=<portal>/date=<date>/headlines.parquet   (with --upload)

`date` is the Brasília day the headline first appeared; `first_seen` is the UTC
stamp of that first copy; `copies` is how many copies of the day carried it,
`max_weight` the highest weight it had. `terms` lists what matched, so a false
positive can be traced to the word that let it in.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from articles.store import OUT, LocalSource, S3Source, parse_range, portals, read_slots  # noqa: E402

ROSTER_FILE = ROOT / "config" / "roster.json"

# Generic government terms, already normalized (no accents, single spaces).
GENERIC_TERMS = (
    "governo", "governo federal", "governo lula", "planalto", "palacio do planalto",
    "ministerio", "ministerio da", "ministerio do", "ministerio das", "ministerio dos",
    "ministro", "ministra", "ministros", "ministras",
    "ministros de lula", "ministro de lula", "ministra de lula",
    "presidente", "presidente lula", "presidencia da republica",
)
# Federal policies and agencies in the news often name neither the government nor
# a minister ("Receita Federal notifica...", "SUS começa a ofertar..."). They go in
# so the filter keeps its recall; the model decides whether the government is the
# subject of the main fact.
POLICY_TERMS = (
    "bolsa familia", "minha casa minha vida", "pe de meia", "farmacia popular",
    "vale gas", "auxilio brasil", "seguro desemprego", "sus", "inss",
    "receita federal", "novo pac",
)
EXCEPTED = (
    "ministro do stf", "ministra do stf", "ministro do supremo", "ministra do supremo",
    "ministro do tse", "ministro do stj", "ministro do tcu", "ministra do tcu",
)
PULSE_KINDS = {"main", "secondary", "editorial", "columnist"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", text or "")
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def _phrase(term: str) -> re.Pattern:
    return re.compile(r"\b" + re.escape(term).replace(r"\ ", r"\s+") + r"\b")


def person_terms(roster: dict, date: str) -> list[tuple[str, str]]:
    """(term, person name) for the people in office on `date`."""
    terms = []
    for person in roster["governo"]["pessoas"]:
        start = person.get("inicio")
        end = person.get("fim")
        if start and date < start:
            continue
        if end and date > end:
            continue
        names = {person["nome"], *(s.replace("-", " ") for s in person.get("slug", []))}
        for name in names:
            term = normalize(name)
            if len(term) >= 4:
                terms.append((term, person["nome"]))
    return terms


def match(text: str, roster: dict, date: str) -> list[str]:
    """The terms that put this headline in the candidate set."""
    found = []
    generic = [term for term in GENERIC_TERMS + POLICY_TERMS if _phrase(term).search(text)]
    if any(_phrase(term).search(text) for term in EXCEPTED):
        generic = []  # "ministro do STF" is not a government minister
    found.extend(generic)
    for term, _ in person_terms(roster, date):
        if _phrase(term).search(text):
            found.append(term)
    return sorted(set(found))


def build_day(source, portal: str, date: str, device: str, roster: dict) -> list[dict]:
    table = read_slots(source, portal, date, device,
                       columns=["stamp", "url", "headline", "kicker", "kind", "weight", "slot"])
    if table is None:
        return []
    units: dict[tuple[str, str, str], dict] = {}
    for row in table.to_pylist():
        if row["slot"] is None or not (row["weight"] or 0) > 0 or row["kind"] not in PULSE_KINDS:
            continue
        headline = " ".join((row["headline"] or "").split())
        kicker = " ".join((row["kicker"] or "").split())
        if not headline:
            continue
        key = (row["url"], normalize(headline), normalize(kicker))
        unit = units.get(key)
        if unit is None:
            units[key] = {
                "portal": portal,
                "date": date,
                "url": row["url"],
                "headline": headline,
                "kicker": kicker,
                "first_seen": row["stamp"],
                "copies": 1,
                "kinds": row["kind"],
                "max_weight": float(row["weight"]),
            }
        else:
            unit["first_seen"] = min(unit["first_seen"], row["stamp"])
            unit["copies"] += 1
            unit["max_weight"] = max(unit["max_weight"], float(row["weight"]))
            if row["kind"] not in unit["kinds"].split(","):
                unit["kinds"] += "," + row["kind"]

    rows = []
    for unit in units.values():
        text = normalize(unit["headline"] + " " + unit["kicker"])
        terms = match(text, roster, date)
        unit["passes"] = bool(terms)
        unit["terms"] = "; ".join(terms)
        rows.append(unit)
    return rows


def write_parquet(rows: list[dict], path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("portal", pa.string()),
        ("date", pa.string()),
        ("url", pa.string()),
        ("headline", pa.string()),
        ("kicker", pa.string()),
        ("first_seen", pa.timestamp("us", tz="UTC")),
        ("copies", pa.int32()),
        ("kinds", pa.string()),
        ("max_weight", pa.float64()),
        ("passes", pa.bool_()),
        ("terms", pa.string()),
    ])
    table = pa.Table.from_pylist(rows, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def main(argv: list[str]) -> None:
    upload = "--upload" in argv
    local = "--local" in argv
    wanted = [a.split("=", 1)[1].split(",") for a in argv if a.startswith("--portals=")]
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        raise SystemExit(__doc__)
    days = parse_range(args[0])
    device = ([a.split("=", 1)[1] for a in argv if a.startswith("--device=")] or ["desktop"])[0]

    roster = json.loads(ROSTER_FILE.read_text())
    source = LocalSource() if local else S3Source()
    order = portals()
    if wanted:
        order = [p for p in order if p in wanted[0]]

    total = passed = 0
    per_portal: dict[str, list[int]] = {}
    for date in days:
        for portal in order:
            rows = build_day(source, portal, date, device, roster)
            if not rows:
                continue
            path = OUT / "headlines" / f"portal={portal}" / f"date={date}" / "headlines.parquet"
            write_parquet(rows, path)
            if upload:
                source.put(path, f"silver/headlines/portal={portal}/date={date}/headlines.parquet")
            ok = sum(1 for r in rows if r["passes"])
            total += len(rows)
            passed += ok
            per_portal.setdefault(portal, [0, 0])
            per_portal[portal][0] += len(rows)
            per_portal[portal][1] += ok

    share = (passed / total * 100) if total else 0
    print(json.dumps({
        "days": days,
        "headline_units": total,
        "passing_filter": passed,
        "share_pct": round(share, 1),
        "per_portal": {p: {"units": v[0], "passing": v[1]} for p, v in per_portal.items()},
        "uploads": int(upload),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
