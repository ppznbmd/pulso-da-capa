"""Story matching: which headlines of a day report the same fact.

    uv run --with "pyarrow" python weekly/story_match.py 2026-10-20 --local
    uv run --with "pyarrow" python weekly/story_match.py 2026-10-19..2026-10-21 --local

The unit is one headline instance: a portal's headline for one URL on one day,
collapsed to the headline it carried the longest (the same rule the weekly story
table uses). Two instances belong to the same fact when the model says so:

1. **Candidates by rare token.** Two instances are compared when they share at
   least one token that appears in at most `RARE_SHARE` of the day's instances.
   The rule is loose on purpose: the token filter is cheap and the model is the
   filter that matters. Measured on 20 Oct, a stricter two-token rule produced 48
   pairs and lost stories that share no words ("Milei insinua que Lula poderia
   roubar eleição" and "Governo acusa Milei de interferir nas eleições"); the rare
   token rule produced 349 and found them.
2. **One pair per call, three classes.** `same`, `related` (a reaction, a
   follow-up, an analysis of the fact) or `different`. `related` is recorded and
   kept out of the fact, so a follow-up does not inflate the count and the
   information is not thrown away. One pair per call follows the lesson of the
   labeler: inside a batch the answer moves with the neighbours.
3. **Group check.** A group of `same` pairs is sent to the model once, which writes
   the fact in Portuguese, in our own words, and names any headline that looks like
   another fact. It is asked twice when it names one, and only the names both passes
   agree on are kept. **The check never splits a group by itself**: the pair judge is
   what puts two headlines together, and a false outsider costs more than a wide
   fact. What it finds is written as `suspects` and read in the review (decided
   22 Oct, after it split "Lula exalta bondades... e visita Sarney" in two and took
   the same fact out of a group of two).

Hours are the day's horas-destaque of the fact's members, summed across portals
(decided 22 Oct). A column or editorial about the fact is `related`, never part of
it. The grouping never touches the weekly numbers: it reorganises the
presentation, it does not recount anything.

Output, one file per day:

    out/story_groups/date=<date>/groups.json   the facts, members and links
    out/story_groups/date=<date>/report.md     the same, to read

A fact is a floor, not a census: matching is not exhaustive, so the page must
never say a portal did not carry a fact. It lists the portals where the fact was
found (decided 22 Oct).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from weekly.exposure import brasilia_day, longest_carried  # noqa: E402
from weekly.figures import tone_bucket  # noqa: E402

OUT = ROOT / "out"
PROMPT_VERSION = "story-match-3"
# 32 at a time ran 22 calls/s against 8.5 at 12, no failure, same cost (probe of
# 27 Oct, 96 pair calls each): the heaviest day measured (26 Oct, 3,577 calls)
# drops from about 320 s to under three minutes of the daily Lambda's 900 s.
CALLS_IN_FLIGHT = 32
RARE_SHARE = 0.05
COMMON_SHARE = 0.20
MAX_HEADLINES_PER_CHECK = 10
NEWSY = ("main", "secondary")
RELATIONS = ("same", "related", "different")

# Generic Portuguese function words only. Subject words (Lula, Flávio, governo)
# stay in: whether they matter is decided by how rare they are on the day, not by
# a hand-written list.
STOPWORDS = frozenset("""
a à às ao aos as com como da das de do dos e em entre era essa esse esta este eu foi há isso isto já
mais mas meu na nas no nos o os ou para pela pelas pelo pelos por qual quando que se sem ser seu sua
têm tem um uma umas uns você vai vão ter sobre após até diz afirma segundo
""".split())

JUDGE_SYSTEM = """You compare two Brazilian news headlines printed on the same day by two news portals, and say whether they report the same fact.

same: the same event, decision, statement, poll, appointment or announcement, whatever the wording. It also covers the announcement of a decision and the decision itself: "líder do governo diz que a votação deve ficar para depois" and "Alcolumbre adia a votação" report the same development.
related: one of them reports a reaction to the fact, a consequence, a later follow-up, an analysis or a different angle. A column, editorial or opinion piece about the fact is related, never the same. Who is appointed rapporteur is a follow-up of the request it answers, and therefore related.
different: two different facts.

Polls: the same fact only when it is the same survey by the same pollster. A poll and the reaction to it are related. A poll for another office, state or year is different.

Two different government acts about the same programme, matter, ministry or bill are different facts even when they are reported together: the anticipation of the Bolsa Família payment calendar and the secrecy of the readjustment decree are two facts, not one.

Answer only with JSON: {"relation": "same|related|different", "fact": "<up to 12 words in Portuguese naming the fact, empty when different>", "why": "<one short sentence>"}"""

CHECK_SYSTEM = """These headlines were grouped automatically as reporting the same fact. Decide whether the whole group is one fact. If some headlines belong to another fact, list them as outliers.

Write the fact in Portuguese as a short news headline, in your own words, neutral and factual: subject and verb in the present tense, up to 12 words, no final period, no judgement, no adjective of value, no quotation marks, and do not copy any headline. Name the government act, decision, statement or announcement at the centre of the fact, and leave out the details a reader does not need to recognise it. Use people's names exactly as the headlines write them: never add a surname, a first name or a title that no headline gives.

Answer only with JSON: {"one_fact": true|false, "outliers": [<numbers as listed, starting at 1>], "fact": "<the fact, in Portuguese>", "why": "<one short sentence>"}"""


# --- text -------------------------------------------------------------------


def tokens(text: str | None) -> frozenset[str]:
    """Lowercase words without accents, generic stopwords dropped."""
    norm = unicodedata.normalize("NFKD", (text or "").lower())
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch))
    out = set()
    for word in re.findall(r"[a-z0-9]+", norm):
        if word in STOPWORDS:
            continue
        if len(word) < 3 and not (word.isdigit() and len(word) >= 2):
            continue
        out.add(word)
    return frozenset(out)


def rare_limit(count: int) -> int:
    """How many instances may carry a token for it to count as rare on the day."""
    return max(2, math.ceil(RARE_SHARE * count))


def paired_by_tokens(shared: set[str], freq: Counter, count: int) -> bool:
    """Whether the tokens two instances share are evidence enough to compare them.

    A rare token alone is enough. Two semi-rare tokens are enough too: "bolsa" and
    "família" are in too many headlines to be rare on a day of Bolsa Família news,
    and two headlines about the same announcement would otherwise never meet
    (measured on 20 Oct: R7 "Lula antecipa Bolsa Família com reajuste" and g1
    "governo anuncia antecipação de pagamento do Bolsa Família" shared only those).
    """
    if any(freq[token] <= rare_limit(count) for token in shared):
        return True
    common = max(3, math.ceil(COMMON_SHARE * count))
    return len([token for token in shared if freq[token] <= common]) >= 2


def candidate_pairs(items: list[dict]) -> list[tuple[int, int]]:
    """Indexes of instance pairs worth a model call."""
    freq = Counter(token for item in items for token in item["tok"])
    limit = max(rare_limit(len(items)), max(3, math.ceil(COMMON_SHARE * len(items))))
    by_token: dict[str, list[int]] = defaultdict(list)
    for n, item in enumerate(items):
        for token in item["tok"]:
            if freq[token] <= limit:
                by_token[token].append(n)
    pairs: set[tuple[int, int]] = set()
    for indexes in by_token.values():
        for x, n in enumerate(indexes):
            for m in indexes[x + 1:]:
                pairs.add((n, m) if n < m else (m, n))
    return sorted(pair for pair in pairs
                  if paired_by_tokens(items[pair[0]]["tok"] & items[pair[1]]["tok"], freq, len(items)))


# --- items ------------------------------------------------------------------


def day_items(copies: list[dict], date: str, names: dict[str, str] | None = None) -> list[dict]:
    """One item per (portal, URL) of the day's government copies."""
    names = names or {}
    by_url: dict[tuple, list[dict]] = defaultdict(list)
    for row in copies:
        if not row.get("government") or not row.get("weight", 0) > 0:
            continue
        if row.get("kind") == "widget":
            continue
        if brasilia_day(row["stamp"]) != date:
            continue
        by_url[(row["portal"], row["url"])].append(row)

    items = []
    for (portal, url), group in by_url.items():
        group.sort(key=lambda row: row["stamp"])
        headline, kicker, best = longest_carried(group)
        ranks = [row["main_rank"] for row in group if row.get("main_rank")]
        # The kind is where the day's hours came from, not the row carried longest:
        # Metrópoles ran "Lula pede ajuda de Haddad..." 4 hours as a main headline
        # (4.0 horas-destaque) and 4 in the columnists' strip (0.4), and the
        # longest-row rule called it a column and kept it out of the facts (5 Nov).
        by_kind: dict[str, float] = defaultdict(float)
        for row in group:
            by_kind[row.get("kind") or "main"] += row["weighted_hours"]
        kind = max(by_kind, key=lambda k: (by_kind[k], k == (best.get("kind") or "main")))
        items.append({
            "portal": portal,
            "portal_name": names.get(portal, portal),
            "url": url,
            "headline": headline,
            "kicker": kicker,
            "kind": kind,
            "tone": tone_bucket(best.get("label_tone")),
            "theme": best.get("label_theme"),
            "ministry": best.get("label_ministry"),
            "hours": round(sum(row["weighted_hours"] for row in group), 2),
            "max_rank": min(ranks) if ranks else None,
            "first": group[0]["stamp"].isoformat(),
            "last": group[-1]["stamp"].isoformat(),
            "tok": tokens(f"{headline} {kicker or ''}"),
        })
    items.sort(key=lambda item: (-item["hours"], item["portal"], item["url"]))
    return items


def newsy(item: dict) -> bool:
    """Whether the item is a news story: a column or editorial is never a fact."""
    return item["kind"] in NEWSY


# --- model ------------------------------------------------------------------


def _cost(reply: dict | None) -> float:
    if not reply:
        return 0.0
    if "cost_usd" in reply:
        return float(reply["cost_usd"])
    prompt = reply.get("prompt_tokens") or 0
    text = reply.get("output_tokens") or 0
    return (prompt * 0.15 + text * 0.60) / 1_000_000


def _json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}


def _pair_prompt(a: dict, b: dict) -> str:
    return (f"HEADLINE A: {a['headline']}\nKICKER A: {a.get('kicker') or ''}\n"
            f"HEADLINE B: {b['headline']}\nKICKER B: {b.get('kicker') or ''}\n\n"
            'Answer only with JSON: {"relation": "same|related|different", '
            '"fact": "<up to 12 words in Portuguese>", "why": "<one short sentence>"}')


def judge_pair(a: dict, b: dict, chat) -> dict:
    reply = chat([{"role": "system", "content": JUDGE_SYSTEM},
                  {"role": "user", "content": _pair_prompt(a, b)}])
    data = _json(reply.get("text") or "")
    relation = data.get("relation") if data.get("relation") in RELATIONS else "different"
    return {"relation": relation, "fact": (data.get("fact") or "").strip(),
            "why": (data.get("why") or "").strip(), "cost_usd": _cost(reply)}


def _check_prompt(members: list[dict]) -> str:
    lines = "\n".join(f"{n}. {m['headline']}" + (f" — {m['kicker']}" if m.get("kicker") else "")
                      for n, m in enumerate(members, 1))
    return (f"{len(members)} headlines:\n{lines}\n\n"
            'Answer only with JSON: {"one_fact": true|false, "outliers": [], '
            '"fact": "<the fact, in Portuguese>", "why": "<one short sentence>"}')


def check_group(members: list[dict], chat) -> dict:
    """Whether the group is one fact, which members do not belong, and its sentence."""
    shown = members[:MAX_HEADLINES_PER_CHECK]
    reply = chat([{"role": "system", "content": CHECK_SYSTEM},
                  {"role": "user", "content": _check_prompt(shown)}])
    data = _json(reply.get("text") or "")
    outliers = []
    for value in data.get("outliers") or []:
        try:
            n = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= n <= len(shown):
            outliers.append(n - 1)
    one_fact = data.get("one_fact")
    return {"one_fact": bool(one_fact) if one_fact is not None else not outliers,
            "outliers": sorted(set(outliers)),
            "fact": (data.get("fact") or "").strip(),
            "why": (data.get("why") or "").strip(), "cost_usd": _cost(reply)}


def _run(jobs: list, work, workers: int, progress=None) -> list:
    """Run `work` over `jobs`, `workers` at a time; `None` where a call failed."""
    results: list = [None] * len(jobs)
    if not jobs:
        return results
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, job): n for n, job in enumerate(jobs)}
        for done, future in enumerate(as_completed(futures), 1):
            try:
                results[futures[future]] = future.result()
            except Exception as exc:  # chat() already retried 429 and 5xx
                print(f"  call failed: {exc}", file=sys.stderr)
                results[futures[future]] = None
            if progress and done % 50 == 0:
                progress(done, len(jobs))
    return results


# --- grouping ---------------------------------------------------------------


MERGE_SHARE = 0.5
MERGE_MIN_SAME = 2


def assemble(items: list[dict], links: dict[tuple, str]) -> list[list[int]]:
    """Groups of instance indexes, biggest fact first (rule of 27 Oct).

    1. **Stars.** The headline with the most hours that is still free takes every
       free headline the judge called `same` with it, and nothing else.
    2. **Merge.** Two groups become one when at least `MERGE_MIN_SAME` of the pairs
       judged between them are `same` and those are at least `MERGE_SHARE` of the
       pairs judged between them; the closest pair of groups goes first.

    Joining every `same` pair transitively (the rule until 27 Oct) chained a day
    with one dominant subject into a single fact: on 24 Oct, 93 headlines about the
    debate, the last rallies and the minimum wage became one fact of 360 h. Stars
    alone split real facts (the secrecy challenge of 20 Oct came out as two groups
    of 20 h); the merge brings those back and keeps the debate (171 h) apart from
    the rallies (114 h). Still only the judge's `same` puts headlines together.
    """
    same: dict[int, set[int]] = defaultdict(set)
    for (a, b), relation in links.items():
        if relation == "same" and a != b:
            same[a].add(b)
            same[b].add(a)

    order = sorted(range(len(items)), key=lambda n: (-items[n]["hours"], items[n]["portal"], n))
    free = set(order)
    groups: list[list[int]] = []
    for n in order:
        if n not in free:
            continue
        group = [n] + sorted(m for m in same[n] if m in free)
        free.difference_update(group)
        groups.append(group)

    def tally(a: list[int], b: list[int]) -> tuple[int, int]:
        agreed = judged = 0
        for x in a:
            for y in b:
                relation = links.get((x, y) if x < y else (y, x))
                if relation is None:
                    continue
                judged += 1
                agreed += relation == "same"
        return agreed, judged

    while True:
        best = None
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                agreed, judged = tally(groups[i], groups[j])
                if agreed >= MERGE_MIN_SAME and agreed / judged >= MERGE_SHARE:
                    score = agreed / judged
                    if best is None or score > best[0]:
                        best = (score, i, j)
        if best is None:
            break
        _, i, j = best
        groups[i] += groups.pop(j)

    out = [sorted(g, key=lambda n: (-items[n]["hours"], items[n]["portal"])) for g in groups]
    out.sort(key=lambda g: (-sum(items[n]["hours"] for n in g), items[g[0]]["portal"]))
    return out


def _portal_rows(items: list[dict], indexes: list[int]) -> list[dict]:
    """One row per portal: its hours on the fact, with the headline it carried longest."""
    per: dict[str, list[int]] = defaultdict(list)
    for n in indexes:
        per[items[n]["portal"]].append(n)
    rows = []
    for portal, numbers in per.items():
        lead = max(numbers, key=lambda n: items[n]["hours"])
        item = items[lead]
        rows.append({
            "id": portal,
            "name": item["portal_name"],
            "hours": round(sum(items[n]["hours"] for n in numbers), 2),
            "tone": item["tone"],
            "headline": item["headline"],
            "kicker": item["kicker"],
            "url": item["url"],
            "max_rank": item["max_rank"],
            "first": min(items[n]["first"] for n in numbers),
            "last": max(items[n]["last"] for n in numbers),
            "items": len(numbers),
        })
    rows.sort(key=lambda row: -row["hours"])
    return rows


def match_day(copies: list[dict], date: str, chat=None, workers: int = CALLS_IN_FLIGHT,
              names: dict[str, str] | None = None, progress=None) -> dict:
    """Match one day. `chat` takes the messages and returns the reply dict."""
    if chat is None:
        from articles.labeler import chat as default_chat

        chat = default_chat
    items = day_items(copies, date, names)
    pairs = candidate_pairs(items)

    judged = _run(pairs, lambda pair: judge_pair(items[pair[0]], items[pair[1]], chat),
                  workers, progress)
    links: dict[tuple, str] = {}
    details: list[dict] = []
    cost = 0.0
    for pair, result in zip(pairs, judged):
        if result is None:
            continue
        relation, why = result["relation"], result["why"]
        if relation == "same" and not (newsy(items[pair[0]]) and newsy(items[pair[1]])):
            # A column or editorial about the fact never joins it (decided 22 Oct).
            relation = "related"
            why = "coluna ou editorial: comentário sobre o fato, não o fato"
        links[pair] = relation
        cost += result["cost_usd"]
        if relation != "different":
            details.append({"a": items[pair[0]]["headline"], "b": items[pair[1]]["headline"],
                            "portal_a": items[pair[0]]["portal"], "portal_b": items[pair[1]]["portal"],
                            "relation": relation, "fact": result["fact"], "why": why})

    # A group made only of columns and editorials is commentary, not a fact.
    groups = assemble(items, links)
    newsy_groups, commentary_groups = [], []
    for group in groups:
        (newsy_groups if any(newsy(items[n]) for n in group) else commentary_groups).append(group)
    commentary = [{"portal": items[n]["portal"], "headline": items[n]["headline"],
                   "hours": items[n]["hours"]} for group in commentary_groups for n in group]
    groups = newsy_groups
    sentences = _run(groups, lambda g: check_group([items[n] for n in g], chat), workers, progress)

    # A suspicion only counts when two passes name the same headline: one answer
    # moves with the prompt, the same reason the labeler asks for two passes of tone.
    second_pass = [n for n, (group, check) in enumerate(zip(groups, sentences))
                   if check and check["outliers"] and len(group) > 1]
    again = _run([groups[n] for n in second_pass],
                 lambda group: check_group([items[k] for k in group], chat), workers, progress)
    for n, second in zip(second_pass, again):
        if second:
            cost += second["cost_usd"]
            sentences[n]["outliers"] = sorted(set(sentences[n]["outliers"]) & set(second["outliers"]))

    # The group check never splits a fact by itself: the pair judge is what puts two
    # headlines together, and a false outsider costs more than a wide fact. What it
    # finds is written as `suspects` and read in review. The one thing it can do is
    # move a single headline it read as opinion out of the panel, into commentary.
    facts: list[dict] = []
    suspects: list[dict] = []
    kept_groups, kept_checks = [], []
    for group, check in zip(groups, sentences):
        if check and not check["fact"] and len(group) == 1:
            commentary.extend({"portal": items[n]["portal"], "headline": items[n]["headline"],
                               "hours": items[n]["hours"]} for n in group)
            continue
        kept_groups.append(group)
        kept_checks.append(check)
    groups, sentences = kept_groups, kept_checks

    for group, check in zip(groups, sentences):
        if check:
            cost += check["cost_usd"]
            named = [group[n] for n in check["outliers"] if n < len(group)]
            if named:
                suspects.append({"fact": check["fact"], "why": check["why"],
                                 "members": [{"portal": items[n]["portal"],
                                              "headline": items[n]["headline"]} for n in named]})
        facts.append(_fact(items, group, check))

    facts.sort(key=lambda fact: (-fact["hours"], fact["portals"][0]["name"]))
    for n, fact in enumerate(facts, 1):
        fact["id"] = f"{date}-{n:02d}"

    return {
        "date": date,
        "prompt_version": PROMPT_VERSION,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "items": len(items),
        "pairs": len(pairs),
        "judged": len(pairs),
        "calls": len(pairs) + len(groups) + len(second_pass),
        "failed": sum(1 for result in judged if result is None) + sum(1 for check in sentences if check is None),
        "cost_usd": round(cost, 5),
        "facts": facts,
        "links": details,
        "suspects": suspects,
        "commentary": commentary,
    }


def _fact(items: list[dict], indexes: list[int], check: dict | None) -> dict:
    """One fact: its sentence, the hours per portal and the members behind it."""
    check = check or {}
    # When the check named an outsider, its `why` is about the outsider and does not
    # describe the fact; the suspicion is written under `suspects` instead.
    why = "" if check.get("outliers") else (check.get("why") or "")
    rows = _portal_rows(items, indexes)
    members = []
    for n in indexes:
        item = dict(items[n])
        item.pop("tok", None)
        members.append(item)
    return {
        "fact": check.get("fact") or items[indexes[0]]["headline"],
        "why": why,
        "hours": round(sum(row["hours"] for row in rows), 2),
        "sentence_from_model": bool((check or {}).get("fact")),
        "portals": rows,
        "members": members,
    }


# --- report -----------------------------------------------------------------


def summarize(result: dict) -> str:
    facts = result["facts"]
    multi = [f for f in facts if len(f["portals"]) > 1]
    hours = sum(f["hours"] for f in facts)
    multi_hours = sum(f["hours"] for f in multi)
    share = f"{multi_hours / hours * 100:.0f}%" if hours else "—"
    return (f"{result['date']}: {result['items']} manchetes de governo, {len(facts)} fatos, "
            f"{len(multi)} com 2+ capas carregando {multi_hours:.1f} h de {hours:.1f} h ({share}), "
            f"{len(result['suspects'])} suspeitas para revisar, "
            f"{result['calls']} chamadas, US$ {result['cost_usd']:.4f}")


def report(result: dict) -> str:
    """The day in Markdown: multi-portal facts first, then the single-portal ones."""
    facts = result["facts"]
    multi = [f for f in facts if len(f["portals"]) > 1]
    single = [f for f in facts if len(f["portals"]) == 1]
    lines = [f"# {result['date']} — fatos do dia", "", summarize(result), ""]
    lines += [f"## Fatos em mais de uma capa ({len(multi)})", ""]
    for fact in multi:
        portals = ", ".join(f"{row['name']} {row['hours']:g} h" for row in fact["portals"])
        lines.append(f"### {fact['hours']:g} h em {len(fact['portals'])} capas — {fact['fact']}")
        lines.append("")
        lines.append(f"{portals}.")
        lines.append("")
        for row in fact["portals"]:
            tone = {"neg": "negativa", "neu": "neutra", "pos": "positiva"}.get(row["tone"] or "", "sem tom")
            rank = f", melhor posição {row['max_rank']}º" if row["max_rank"] else ""
            kicker = f" — {row['kicker']}" if row.get("kicker") else ""
            lines.append(f"- **{row['name']}** {row['hours']:g} h, {tone}{rank}: "
                         f"{row['headline']}{kicker}")
        if fact.get("why"):
            lines.append("")
            lines.append(f"*{fact['why']}*")
        lines.append("")
    lines += [f"## Fatos de uma capa só ({len(single)}), os 15 maiores", ""]
    for fact in single[:15]:
        row = fact["portals"][0]
        lines.append(f"- {fact['hours']:g} h, {row['name']}: {fact['fact']} "
                     f"({row['headline']})")
    lines.append("")
    related = [link for link in result["links"] if link["relation"] == "related"]
    if related:
        lines += [f"## Julgados relacionados, fora do fato ({len(related)})", ""]
        for link in related[:20]:
            lines.append(f"- {link['portal_a']}: {link['a']} ↔ {link['portal_b']}: {link['b']}"
                         + (f" — {link['why']}" if link.get("why") else ""))
        lines.append("")
    if result.get("commentary"):
        lines += [f"## Comentário, fora dos fatos ({len(result['commentary'])})", ""]
        for row in result["commentary"][:15]:
            lines.append(f"- {row['portal']}, {row['hours']:g} h: {row['headline']}")
        lines.append("")
    if result["suspects"]:
        lines += [f"## Suspeitas do teste do grupo ({len(result['suspects'])}), nada foi separado", ""]
        for row in result["suspects"]:
            names = "; ".join(f"{m['portal']}: {m['headline']}" for m in row["members"])
            lines.append(f"- o grupo \"{row['fact']}\" pode ter mais de um fato, com {names}"
                         + (f" — {row['why']}" if row.get("why") else ""))
        lines.append("")
    return "\n".join(lines)


# --- CLI --------------------------------------------------------------------


def week_of(date: str) -> str:
    day = dt.date.fromisoformat(date)
    return (day - dt.timedelta(days=day.weekday())).isoformat()


def folder(date: str) -> Path:
    return OUT / "story_groups" / f"date={date}"


def write(result: dict, path: Path | None = None) -> tuple[Path, Path]:
    path = path or folder(result["date"])
    path.mkdir(parents=True, exist_ok=True)
    (path / "groups.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (path / "report.md").write_text(report(result) + "\n", encoding="utf-8")
    return path / "groups.json", path / "report.md"


# --- stored groups ----------------------------------------------------------


def gold_key(date: str) -> str:
    return f"story_groups/date={date}/groups.json"


def fingerprint(items: list[dict]) -> str:
    """What the matching read: the day's headline instances, not their hours or tone.

    A day is matched again only when this or the prompt changes, so a weekly
    rebuild of a closed day costs nothing and a late label that adds a
    government headline is picked up the next morning.
    """
    rows = sorted(f"{item['portal']}\t{item['url']}\t{item['headline']}\t{item.get('kicker') or ''}"
                  for item in items)
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()[:16]


def ensure_days(gold, copies: list[dict], days: list[str], names: dict[str, str] | None = None,
                chat=None, max_new: int | None = None) -> dict[str, str]:
    """Match each closed day once and keep the result in `gold/story_groups/`.

    Returns what happened to each day (`kept`, `matched`, `empty`, `later` or the
    error), for the run's log. A failure on one day is recorded and the others go
    on: the page falls back to the day's top headline, it never waits for this.
    `max_new` caps the days matched in one call (about two minutes each, measured
    27 Oct); the rest say `later` and are matched on the next run.
    """
    status: dict[str, str] = {}
    matched = 0
    for date in days:
        items = day_items(copies, date, names)
        if not items:
            status[date] = "empty"
            continue
        mark = fingerprint(items)
        stored = gold.read_json(gold_key(date))
        if stored and stored.get("prompt_version") == PROMPT_VERSION and stored.get("fingerprint") == mark:
            status[date] = "kept"
            continue
        if max_new is not None and matched >= max_new:
            status[date] = "later"
            continue
        matched += 1
        try:
            result = match_day(copies, date, chat=chat, names=names)
        except Exception as error:  # noqa: BLE001 - one day's failure must not stop the page
            status[date] = f"failed: {error}"
            continue
        if result.get("failed"):
            # A lost pair call can split a fact and a lost check leaves it without its
            # sentence; stored, that would be kept for good. Try again tomorrow.
            status[date] = f"failed: {result['failed']} of {result['calls']} calls"
            continue
        result["fingerprint"] = mark
        gold.write_json(gold_key(date), result)
        status[date] = f"matched, {result['calls']} calls, US$ {result['cost_usd']:.4f}"
    return status


def main(argv: list[str]) -> int:
    import argparse

    from weekly.exposure import load_portals
    from weekly.publish import Gold

    parser = argparse.ArgumentParser(description="Match the day's headlines into facts.")
    parser.add_argument("range", help="YYYY-MM-DD or YYYY-MM-DD..YYYY-MM-DD")
    parser.add_argument("--local", action="store_true", help="read out/gold/ instead of the bucket")
    parser.add_argument("--limit", type=int, help="only the first N instances of a day, for a dry run")
    args = parser.parse_args(argv)

    from articles.store import parse_range

    days = parse_range(args.range)
    gold = Gold(local=args.local)
    names = {portal["id"]: portal["name"] for portal in load_portals()}
    for date in days:
        week = week_of(date)
        versions = gold.versions(week)
        if not versions:
            print(f"{date}: no gold copies for week {week}", file=sys.stderr)
            continue
        copies = gold.read(week, versions[-1], "copies")
        if args.limit:
            copies = [row for row in copies if brasilia_day(row["stamp"]) == date][:args.limit]
        result = match_day(copies, date, names=names,
                           progress=lambda done, total: print(f"  {done}/{total} calls", file=sys.stderr))
        paths = write(result)
        print(summarize(result))
        print(f"  {'  '.join(str(p.relative_to(ROOT)) for p in paths)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
