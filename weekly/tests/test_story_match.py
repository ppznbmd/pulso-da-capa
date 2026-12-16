"""Story matching: tokens, rare-token candidates, grouping and the group check."""

from __future__ import annotations

import datetime as dt
import re
import unittest

from weekly import story_match as S

UTC = dt.timezone.utc
DAY = "2026-10-20"


def copy_row(portal="folha", url="https://folha.com/a", headline="Manchete", kicker=None,
             hours=1.0, kind="main", rank=1, tone="bad", theme="economy", stamp=None,
             government=True, weight=1.0):
    stamp = stamp or dt.datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
    return {
        "stamp": stamp, "portal": portal, "device": "desktop", "slot": rank, "url": url,
        "headline": headline, "kicker": kicker, "kind": kind, "main_rank": rank,
        "weight": weight, "hours": hours, "weighted_hours": weight * hours,
        "government": government, "label_tone": tone, "label_theme": theme,
        "label_ministry": None, "label_role": "subject" if government else "absent",
        "label_agreed": 1,
    }


class FakeChat:
    """Answers the pair and the group prompts from the text, and counts the calls."""

    def __init__(self, same_when=("bolsa",), outlier_word=None):
        self.same_when = same_when
        self.outlier_word = outlier_word
        self.calls = 0
        self.pair_calls = 0
        self.check_calls = 0

    def __call__(self, messages):
        self.calls += 1
        system, user = messages[0]["content"], messages[1]["content"]
        if system == S.JUDGE_SYSTEM:
            self.pair_calls += 1
            text = user.lower()
            relation = "same" if all(word in text for word in self.same_when) else "different"
            return {"text": '{"relation": "%s", "fact": "Fato", "why": "porque"}' % relation,
                    "prompt_tokens": 100, "output_tokens": 20}
        if system == S.CHECK_SYSTEM:
            self.check_calls += 1
            lines = [line for line in user.splitlines() if re.match(r"^\d+\. ", line)]
            outliers = [n for n, line in enumerate(lines, 1)
                        if self.outlier_word and self.outlier_word in line.lower()]
            return {"text": '{"one_fact": %s, "outliers": %s, "fact": "Governo fez o fato X", '
                            '"why": "mesma decisão"}' % (str(not outliers).lower(), outliers),
                    "prompt_tokens": 100, "output_tokens": 20}
        raise AssertionError("unexpected system prompt")


class TokensTest(unittest.TestCase):
    def test_accents_case_and_stopwords(self):
        self.assertEqual(S.tokens("PEC da Tarifa Zero, em análise"),
                         {"pec", "tarifa", "zero", "analise"})
        self.assertEqual(S.tokens("Lula diz que vai falar"), {"lula", "falar"})

    def test_numbers_survive(self):
        self.assertIn("52", S.tokens("Flávio tem 52% dos votos"))
        self.assertNotIn("5", S.tokens("a 5 dias da eleição"))


class CandidatesTest(unittest.TestCase):
    def item(self, headline, hours=1.0, portal="x"):
        return {"headline": headline, "kicker": None, "hours": hours, "portal": portal,
                "tok": S.tokens(headline)}

    def test_rare_token_pairs_two_reworded_headlines(self):
        items = [self.item("Governo acusa Milei de interferir nas eleições"),
                 self.item("Milei insinua que Lula poderia roubar eleição"),
                 self.item("Chefes das campanhas discutem estratégia"),
                 self.item("Governo Lula admite falta de recursos")]
        self.assertIn((0, 1), S.candidate_pairs(items))

    def test_common_token_alone_is_not_a_pair(self):
        items = [self.item(f"Governo Lula anuncia medida número {n}") for n in range(20)]
        # "governo" and "lula" are in every headline, so neither is rare.
        self.assertEqual(S.candidate_pairs(items), [])

    def test_two_semi_rare_tokens_are_enough(self):
        # 20 instances: "raros" limit is 2, "comuns" limit is 4.
        words = ["bolsa família"] * 2 + ["bolsa"] * 1 + ["família"] * 1
        items = []
        for n in range(20):
            headline = words[n] if n < len(words) else f"assunto {n} especifico"
            items.append({"headline": headline, "kicker": None, "hours": 1.0, "portal": "x",
                          "tok": S.tokens(headline)})
        self.assertIn((0, 1), S.candidate_pairs(items))

    def test_rare_limit(self):
        self.assertEqual(S.rare_limit(10), 2)
        self.assertEqual(S.rare_limit(200), 10)


class DayItemsTest(unittest.TestCase):
    def test_one_item_per_portal_and_url(self):
        rows = [
            copy_row(headline="Primeira manchete", hours=1.0),
            copy_row(headline="Segunda manchete", hours=3.0,
                     stamp=dt.datetime(2026, 10, 20, 13, 0, tzinfo=UTC)),
            copy_row(portal="uol", url="https://uol.com/b", headline="Outra", hours=2.0),
            copy_row(portal="uol", url="https://uol.com/c", headline="Não é governo", government=False),
            copy_row(portal="g1", url="https://g1.com/d", headline="Outro dia",
                     stamp=dt.datetime(2026, 10, 21, 12, 0, tzinfo=UTC)),
        ]
        items = S.day_items(rows, DAY)
        self.assertEqual(len(items), 2)
        folha = next(item for item in items if item["portal"] == "folha")
        self.assertEqual(folha["headline"], "Segunda manchete")  # carried the longest
        self.assertEqual(folha["hours"], 4.0)
        self.assertEqual(items[0]["portal"], "folha")  # biggest first

    def test_kind_follows_the_hours_not_the_longest_row(self):
        # Metrópoles, 5 Nov: 4 hours as a main headline, 4 in the columnists' strip.
        url = "https://metropoles.com/colunas/x/lula-pede-ajuda"
        rows = [copy_row(portal="metropoles", url=url, kind="main", weight=1.0,
                         stamp=dt.datetime(2026, 10, 20, h, 0, tzinfo=UTC)) for h in (10, 11, 12, 13)]
        rows += [copy_row(portal="metropoles", url=url, kind="columnist", weight=0.1, rank=None,
                          stamp=dt.datetime(2026, 10, 20, h, 0, tzinfo=UTC)) for h in (14, 15, 16, 17)]
        (item,) = S.day_items(rows, DAY)
        self.assertEqual(item["kind"], "main")
        self.assertTrue(S.newsy(item))

    def test_a_column_stays_a_column(self):
        rows = [copy_row(kind="columnist", weight=0.1, rank=None,
                         stamp=dt.datetime(2026, 10, 20, h, 0, tzinfo=UTC)) for h in (10, 11)]
        (item,) = S.day_items(rows, DAY)
        self.assertEqual(item["kind"], "columnist")

    def test_column_is_not_newsy(self):
        self.assertFalse(S.newsy({"kind": "columnist"}))
        self.assertTrue(S.newsy({"kind": "main"}))


class AssembleTest(unittest.TestCase):
    def items(self, n=3):
        return [{"hours": 1.0, "portal": p} for p in ["a", "b", "c"][:n]]

    def test_same_joins_and_related_does_not(self):
        groups = S.assemble(self.items(), {(0, 1): "same", (1, 2): "related"})
        self.assertEqual(sorted(len(g) for g in groups), [1, 2])

    def test_biggest_fact_first(self):
        items = [{"hours": h, "portal": "a"} for h in (5.0, 4.0, 1.0)]
        groups = S.assemble(items, {(0, 1): "same"})
        self.assertEqual(groups[0], [0, 1])


    def test_a_chain_does_not_make_one_fact(self):
        # debate ~ rally summary ~ rally: the ends were judged different.
        items = [{"hours": h, "portal": p} for h, p in ((5.0, "a"), (4.0, "b"), (3.0, "c"))]
        groups = S.assemble(items, {(0, 1): "same", (1, 2): "same", (0, 2): "different"})
        self.assertEqual(groups, [[0, 1], [2]])

    def test_two_stars_of_one_fact_merge(self):
        items = [{"hours": h, "portal": p} for h, p in ((5.0, "a"), (4.0, "b"), (3.0, "c"), (2.0, "d"))]
        # 0 takes 1 and 3; 2 is left over: related to 0, same with 1, different from 3.
        links = {(0, 1): "same", (0, 3): "same", (0, 2): "related", (1, 2): "same", (2, 3): "different"}
        self.assertEqual(S.assemble(items, links), [[0, 1, 3], [2]])
        # Same with 1 and with 3: two of the three pairs judged between the groups.
        links[(2, 3)] = "same"
        self.assertEqual(S.assemble(items, links), [[0, 1, 2, 3]])

    def test_merge_needs_two_same_pairs(self):
        items = [{"hours": h, "portal": p} for h, p in ((5.0, "a"), (4.0, "b"), (3.0, "c"), (2.0, "d"))]
        links = {(0, 1): "same", (2, 3): "same", (1, 2): "same", (0, 2): "different",
                 (1, 3): "different", (0, 3): "different"}
        self.assertEqual(S.assemble(items, links), [[0, 1], [2, 3]])


class MatchDayTest(unittest.TestCase):
    def rows(self):
        return [
            copy_row(url="https://folha.com/1", headline="Governo editou reajuste do Bolsa Família",
                     hours=4.0),
            copy_row(portal="estadao", url="https://estadao.com/1",
                     headline="Bolsa Família: governo editou aumento", hours=2.0),
            copy_row(portal="uol", url="https://uol.com/1",
                     headline="Milei insinua que Lula poderia roubar eleição", hours=1.0),
            # commentary: a column about the fact
            copy_row(portal="g1", url="https://g1.com/1", headline="Análise: o sigilo do reajuste",
                     hours=3.0, kind="columnist"),
        ]

    def test_groups_two_portals_and_sums_hours(self):
        chat = FakeChat(same_when=("bolsa",))
        result = S.match_day(self.rows(), DAY, chat=chat, workers=4)
        multi = [fact for fact in result["facts"] if len(fact["portals"]) > 1]
        self.assertEqual(len(multi), 1)
        fact = multi[0]
        self.assertEqual([row["id"] for row in fact["portals"]], ["folha", "estadao"])
        self.assertEqual(fact["hours"], 6.0)
        self.assertEqual(fact["fact"], "Governo fez o fato X")
        self.assertEqual(len(result["facts"]), 2)  # the Milei fact stands alone
        self.assertEqual([row["portal"] for row in result["commentary"]], ["g1"])

    def test_column_never_joins_the_fact_even_when_judged_same(self):
        chat = FakeChat(same_when=("bolsa",))
        result = S.match_day(self.rows(), DAY, chat=chat, workers=4)
        related = [link for link in result["links"] if link["relation"] == "related"]
        self.assertEqual([(link["portal_a"], link["portal_b"]) for link in related], [("folha", "g1")])
        self.assertIn("coluna", related[0]["why"])
        self.assertEqual(len(result["commentary"]), 1)

    def test_group_check_flags_a_suspect_and_keeps_the_group(self):
        rows = [
            copy_row(url="https://folha.com/1", headline="Governo editou reajuste do Bolsa Família",
                     hours=4.0),
            copy_row(portal="estadao", url="https://estadao.com/1",
                     headline="Bolsa Família: governo editou aumento", hours=2.0),
            copy_row(portal="oglobo", url="https://oglobo.com/1",
                     headline="Governo editou reajuste e relator será indicado", hours=1.0),
        ]
        chat = FakeChat(same_when=("bolsa",), outlier_word="relator")
        result = S.match_day(rows, DAY, chat=chat, workers=4)
        self.assertEqual([m["portal"] for row in result["suspects"] for m in row["members"]],
                         ["oglobo"])
        self.assertEqual(len(result["facts"]), 1)  # nothing was split
        self.assertEqual(len(result["facts"][0]["portals"]), 3)

    def test_no_copies_makes_no_calls(self):
        chat = FakeChat()
        result = S.match_day([], DAY, chat=chat, workers=2)
        self.assertEqual(result["facts"], [])
        self.assertEqual(chat.calls, 0)


class FakeGold:
    def __init__(self):
        self.files = {}

    def read_json(self, key):
        return self.files.get(key)

    def write_json(self, key, data):
        self.files[key] = data


class EnsureDaysTest(unittest.TestCase):
    rows = MatchDayTest.rows

    def test_a_day_is_matched_once_and_kept_after(self):
        gold, chat = FakeGold(), FakeChat(same_when=("bolsa",))
        status = S.ensure_days(gold, self.rows(), [DAY], chat=chat)
        self.assertTrue(status[DAY].startswith("matched"))
        stored = gold.files[S.gold_key(DAY)]
        self.assertEqual(stored["prompt_version"], S.PROMPT_VERSION)
        calls = chat.calls
        status = S.ensure_days(gold, self.rows(), [DAY], chat=chat)
        self.assertEqual(status[DAY], "kept")
        self.assertEqual(chat.calls, calls)

    def test_a_new_headline_matches_the_day_again(self):
        gold, chat = FakeGold(), FakeChat(same_when=("bolsa",))
        S.ensure_days(gold, self.rows(), [DAY], chat=chat)
        more = self.rows() + [copy_row(portal="r7", url="https://r7.com/1",
                                       headline="Lula antecipa Bolsa Família")]
        status = S.ensure_days(gold, more, [DAY], chat=chat)
        self.assertTrue(status[DAY].startswith("matched"))

    def test_days_past_the_cap_wait_for_the_next_run(self):
        gold, chat = FakeGold(), FakeChat(same_when=("bolsa",))
        rows = self.rows() + [dict(row, stamp=row["stamp"] + dt.timedelta(days=1)) for row in self.rows()]
        status = S.ensure_days(gold, rows, [DAY, "2026-10-21"], chat=chat, max_new=1)
        self.assertTrue(status[DAY].startswith("matched"))
        self.assertEqual(status["2026-10-21"], "later")
        status = S.ensure_days(gold, rows, [DAY, "2026-10-21"], chat=chat, max_new=1)
        self.assertEqual(status[DAY], "kept")
        self.assertTrue(status["2026-10-21"].startswith("matched"))

    def test_a_day_without_government_headlines_writes_nothing(self):
        gold, chat = FakeGold(), FakeChat()
        status = S.ensure_days(gold, [], [DAY], chat=chat)
        self.assertEqual(status[DAY], "empty")
        self.assertEqual(gold.files, {})

    def test_a_failure_is_reported_and_writes_nothing(self):
        def broken(messages):
            raise RuntimeError("timeout")
        gold = FakeGold()
        status = S.ensure_days(gold, self.rows(), [DAY], chat=broken)
        self.assertTrue(status[DAY].startswith("failed"))
        self.assertEqual(gold.files, {})


class ReportTest(unittest.TestCase):
    def test_report_lists_the_facts(self):
        chat = FakeChat(same_when=("bolsa",))
        rows = [copy_row(url="https://folha.com/1", headline="Bolsa Família sob sigilo", hours=4.0),
                copy_row(portal="estadao", url="https://estadao.com/1",
                         headline="Bolsa Família editado sob sigilo", hours=2.0)]
        result = S.match_day(rows, DAY, chat=chat, workers=2,
                             names={"folha": "Folha", "estadao": "Estadão"})
        text = S.report(result)
        self.assertIn("Governo fez o fato X", text)
        self.assertIn("6 h em 2 capas", text)
        self.assertIn("Estadão", text)


if __name__ == "__main__":
    unittest.main()
