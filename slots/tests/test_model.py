"""The exposure model itself: page order is not main rank."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from slots.common import Slot, canonical_url, finalize

WEIGHTS_FILE = Path(__file__).resolve().parents[2] / "config" / "weights.json"


def make(slot: int, kind: str = "main", main_rank: int | None = None) -> Slot:
    return Slot(slot=slot, url=f"https://example.com/{slot}", headline=f"story {slot}",
                kind=kind, main_rank=main_rank)


class ModelTest(unittest.TestCase):
    def test_weights_file(self):
        weights = json.loads(WEIGHTS_FILE.read_text())
        self.assertEqual(weights["main_top3"], 1.0)
        self.assertEqual(weights["main_top10"], 0.5)
        self.assertEqual(weights["secondary"], 0.2)
        self.assertEqual(weights["editorial"], 0.3)
        self.assertGreater(weights["editorial"], weights["columnist"])
        self.assertLess(weights["editorial"], weights["main_top10"])
        self.assertEqual(weights["columnist"], 0.1)

    def test_main_rank_and_weights(self):
        rows = [make(i) for i in range(1, 13)]
        rows += [make(19, "editorial"), make(20, "secondary"), make(21, "columnist")]
        rows += [Slot(slot=None, url="https://example.com/w", headline="widget", kind="widget")]
        finalize(rows)
        mains = [r for r in rows if r.kind == "main"]
        self.assertEqual([r.main_rank for r in mains], list(range(1, 13)))
        self.assertTrue(all(r.weight == 1.0 for r in mains[:3]))
        self.assertTrue(all(r.weight == 0.5 for r in mains[3:10]))
        self.assertTrue(all(r.weight == 0.0 for r in mains[10:]))
        self.assertEqual(rows[12].weight, 0.3)
        self.assertEqual(rows[13].weight, 0.2)
        self.assertEqual(rows[14].weight, 0.1)
        self.assertEqual(rows[15].weight, 0.0)

    def test_a_band_is_counted_whole(self):
        # A row of cards the reader sees as one line: if one card counts, the
        # others weigh the same even when they fall past rank 10.
        rows = [make(i) for i in range(1, 15)]
        for row in rows[9:13]:  # ranks 10, 11, 12, 13
            row.band = "franja"
        for row in rows[13:]:
            row.band = "later"
        finalize(rows)
        self.assertEqual([r.weight for r in rows[9:13]], [0.5, 0.5, 0.5, 0.5])
        self.assertEqual([r.weight for r in rows[13:]], [0.0])

    def test_explicit_rank_lifts_a_story_without_moving_the_row(self):
        rows = [make(i) for i in range(1, 10)]
        rows.append(make(10, main_rank=4))  # a big-image story, row 10, rank 4
        finalize(rows)
        lifted = rows[-1]
        self.assertEqual(lifted.slot, 10)
        self.assertEqual(lifted.main_rank, 4)
        self.assertEqual(lifted.weight, 0.5)
        # The first three rows keep ranks 1-3; the rest fill around the lift.
        self.assertEqual([r.main_rank for r in rows[:3]], [1, 2, 3])
        self.assertEqual(sorted(r.main_rank for r in rows), list(range(1, 11)))

    def test_canonical_url_malformed_host(self):
        # Estadão, 8 Nov: a photo caption pasted into the href after the host.
        href = ("https://www.estadao.com.brTradicionalmente, a colomba é preparada com levain, "
                "o fermento natural. Foto: Alex Silva/Estadão")
        self.assertIsNone(canonical_url(href, "https://www.estadao.com.br/"))
        self.assertEqual(canonical_url("https://www.estadao.com.br:8080/a/", "https://www.estadao.com.br/"),
                         "https://estadao.com.br:8080/a")


if __name__ == "__main__":
    unittest.main()
