"""Event judge: stars, the day's result, keeping a day and applying events to groups."""

from __future__ import annotations

import unittest

from weekly import event_match as E


def member(portal, url, hours, headline="Manchete"):
    return {"portal": portal, "portal_name": portal.upper(), "url": url, "headline": headline,
            "kicker": None, "hours": hours}


def groups():
    return {"date": "2026-10-24", "facts": [
        {"id": "2026-10-24-01", "fact": "Debate na Globo", "members": [member("g1", "https://g1/debate", 10.0)]},
        {"id": "2026-10-24-02", "fact": "Atos de encerramento", "members": [member("uol", "https://uol/atos", 8.0)]},
        {"id": "2026-10-24-03", "fact": "Colunistas avaliam o debate",
         "members": [member("folha", "https://folha/coluna", 3.0)]},
        {"id": "2026-10-24-04", "fact": "Lula ataca Flávio no ato", "members": [member("r7", "https://r7/ato", 2.0)]},
    ]}


class FakeJev:
    """same_event for the pairs listed, different for the rest; counts requests."""

    def __init__(self, same=(), fail=()):
        self.same = {frozenset(pair) for pair in same}
        self.fail = {frozenset(pair) for pair in fail}
        self.calls = 0
        self.order = []

    def __call__(self, state, questions):
        self.calls += 1
        a, b = state["fact_a"]["sentence"], state["fact_b"]["sentence"]
        self.order.append((a, b))
        if frozenset((a, b)) in self.fail:
            raise E.JevError("boom")
        hit = frozenset((a, b)) in self.same
        probabilities = {"same_event": 0.9 if hit else 0.05, "consequence": 0.02,
                         "same_topic": 0.03, "different": 0.05 if hit else 0.9}
        return {"model": E.MODEL, "answers": {"relation": {
            "type": "choice", "choice": "same_event" if hit else "different",
            "confidence": 0.9, "probabilities": probabilities}}, "usage": {"input_tokens": 1000}}


def fake_chat(messages):
    return {"text": '{"event": "Flávio e Lula debatem na Globo"}', "prompt_tokens": 100, "output_tokens": 10}


class StarsTest(unittest.TestCase):
    def test_a_fact_joins_the_lead_and_never_chains(self):
        same = {("a", "b"): 0.9, ("b", "c"): 0.9, ("a", "c"): 0.1}
        self.assertEqual(E.stars(["a", "b", "c"], same), [["a", "b"], ["c"]])

    def test_the_threshold_is_inclusive(self):
        self.assertEqual(E.stars(["a", "b"], {("a", "b"): E.SAME_EVENT_MIN}), [["a", "b"]])
        self.assertEqual(E.stars(["a", "b"], {("a", "b"): E.SAME_EVENT_MIN - 0.01}), [["a"], ["b"]])


class JudgeDayTest(unittest.TestCase):
    def test_angles_join_and_get_a_sentence(self):
        ask = FakeJev(same=[("Debate na Globo", "Colunistas avaliam o debate"),
                            ("Atos de encerramento", "Lula ataca Flávio no ato")])
        result = E.judge_day(groups(), ask=ask, chat=fake_chat, workers=1)
        self.assertEqual(ask.calls, 6)  # four facts, every pair once
        self.assertEqual(result["calls"], 8)  # plus one sentence per joined event
        self.assertEqual(result["failed"], 0)
        self.assertEqual([e["facts"] for e in result["events"]],
                         [["2026-10-24-01", "2026-10-24-03"], ["2026-10-24-02", "2026-10-24-04"]])
        self.assertEqual(result["events"][0]["event"], "Flávio e Lula debatem na Globo")
        self.assertEqual(result["events"][0]["hours"], 13.0)

    def test_the_fact_with_more_hours_is_always_fact_a(self):
        ask = FakeJev()
        E.judge_day(groups(), ask=ask, chat=fake_chat, workers=1)
        hours = {f["fact"]: E.fact_hours(f) for f in groups()["facts"]}
        self.assertTrue(all(hours[a] >= hours[b] for a, b in ask.order))

    def test_only_the_top_facts_are_judged(self):
        many = {"date": "2026-10-24", "facts": [
            {"id": f"f{n:02d}", "fact": f"Fato {n}", "members": [member("g1", f"https://g1/{n}", 100 - n)]}
            for n in range(E.TOP_FACTS + 5)]}
        ask = FakeJev()
        result = E.judge_day(many, ask=ask, chat=fake_chat, workers=1)
        self.assertEqual(result["facts_judged"], E.TOP_FACTS)
        self.assertEqual(ask.calls, E.TOP_FACTS * (E.TOP_FACTS - 1) // 2)

    def test_a_failed_request_is_counted(self):
        ask = FakeJev(fail=[("Debate na Globo", "Colunistas avaliam o debate")])
        result = E.judge_day(groups(), ask=ask, chat=fake_chat, workers=1)
        self.assertEqual(result["failed"], 1)


class FakeGold:
    def __init__(self, files=None):
        self.files = dict(files or {})

    def read_json(self, key):
        return self.files.get(key)

    def write_json(self, key, data):
        self.files[key] = data


class EnsureDaysTest(unittest.TestCase):
    def test_a_day_is_judged_once_and_again_when_its_groups_change(self):
        gold = FakeGold({"story_groups/date=2026-10-24/groups.json": groups()})
        ask = FakeJev()
        status = E.ensure_days(gold, ["2026-10-24", "2026-10-25"], ask=ask, chat=fake_chat)
        self.assertTrue(status["2026-10-24"].startswith("judged"))
        self.assertEqual(status["2026-10-25"], "no groups")
        calls = ask.calls
        self.assertEqual(E.ensure_days(gold, ["2026-10-24"], ask=ask, chat=fake_chat)["2026-10-24"], "kept")
        self.assertEqual(ask.calls, calls)
        changed = groups()
        changed["facts"][0]["members"].append(member("cnn", "https://cnn/debate", 1.0))
        gold.files["story_groups/date=2026-10-24/groups.json"] = changed
        self.assertTrue(E.ensure_days(gold, ["2026-10-24"], ask=ask, chat=fake_chat)["2026-10-24"]
                        .startswith("judged"))

    def test_a_day_with_a_failed_call_is_not_stored(self):
        gold = FakeGold({"story_groups/date=2026-10-24/groups.json": groups()})
        ask = FakeJev(fail=[("Debate na Globo", "Atos de encerramento")])
        status = E.ensure_days(gold, ["2026-10-24"], ask=ask, chat=fake_chat)
        self.assertTrue(status["2026-10-24"].startswith("failed"))
        self.assertNotIn(E.gold_key("2026-10-24"), gold.files)


class ApplyTest(unittest.TestCase):
    def events(self):
        day = groups()
        return {"groups_mark": E.groups_mark(day), "events": [
            {"id": "2026-10-24-e01", "event": "Flávio e Lula debatem na Globo",
             "facts": ["2026-10-24-01", "2026-10-24-03"]}]}

    def test_an_event_becomes_one_fact_with_every_member(self):
        merged = E.apply(groups(), self.events())
        ids = [fact["id"] for fact in merged["facts"]]
        self.assertEqual(ids, ["2026-10-24-e01", "2026-10-24-02", "2026-10-24-04"])
        self.assertEqual(len(merged["facts"][0]["members"]), 2)
        self.assertEqual(merged["facts"][0]["fact"], "Flávio e Lula debatem na Globo")

    def test_events_from_older_groups_stop_the_publish(self):
        events = self.events()
        events["groups_mark"] = "old"
        with self.assertRaises(E.EventsMissing):
            E.apply(groups(), events)

    def test_facts_without_events_stop_the_publish(self):
        with self.assertRaises(E.EventsMissing):
            E.apply(groups(), None)

    def test_a_day_without_facts_needs_no_events(self):
        self.assertIsNone(E.apply(None, None))
        self.assertEqual(E.apply({"date": "2026-10-24", "facts": []}, None), {"date": "2026-10-24", "facts": []})

    def test_a_day_judged_with_no_event_keeps_its_facts(self):
        events = {"groups_mark": E.groups_mark(groups()), "events": []}
        self.assertEqual(E.apply(groups(), events)["facts"], groups()["facts"])


if __name__ == "__main__":
    unittest.main()
