import itertools
import json
import random
import sys
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "design-and-source"
sys.path.insert(0, str(SKILL / "scripts"))
from basket import compare, solve, unique  # noqa: E402


class BasketTests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((SKILL / "references" / "demo.json").read_text(encoding="utf-8"))

    def test_revise_design(self):
        result = compare(self.doc)
        a, b = result["plans"]
        self.assertEqual((a["total"], a["within_budget"]), ("24.40", False))
        self.assertEqual(a["surplus"], {"cover": 8})
        self.assertEqual((b["total"], b["within_budget"]), ("22.80", True))
        self.assertEqual(b["lines"], [{"offer": "KIT", "packs": 2, "subtotal": "22.80"}])
        self.assertEqual(set(result["excluded"]), {"WIDE", "MAYBE"})

    def test_colliding_names_and_typo(self):
        with self.assertRaises(ValueError):
            json.loads('{"a":1,"a":3}', object_pairs_hook=unique)
        self.doc["offers"][1]["id"] = "S10"
        with self.assertRaises(ValueError):
            compare(self.doc)
        self.doc["offers"].pop(1)
        self.doc["offers"][0]["minimun"] = 10
        with self.assertRaises(ValueError):
            compare(self.doc)

    def test_no_price_and_no_evidence(self):
        self.doc["offers"][2]["price"] = None
        self.doc["offers"][4]["observed"] = "2025-12-31"
        result = compare(self.doc)
        a = result["plans"][0]
        self.assertEqual(a["subtotal"], "18.60")
        self.assertIsNone(a["total"])
        self.assertIsNone(a["within_budget"])
        self.assertEqual(a["uncovered"], {"cover": 12})
        self.assertIn("KIT", result["excluded"])
        self.doc["offers"][0]["source"] = ""
        with self.assertRaises(ValueError):
            compare(self.doc)

    def test_moq_step_limit_and_stock(self):
        self.doc["stock"]["cover"] = 12
        offer = self.doc["offers"][0]
        offer.update(minimum=3, step=2, limit=6, price="0.10")
        self.doc["offers"] = [offer]
        self.doc["plans"][0]["needs"]["single"] = 41
        self.assertEqual(compare(self.doc)["plans"][0]["total"], "0.50")
        self.doc["plans"][0]["needs"]["single"] = 52
        result = compare(self.doc)["plans"][0]
        self.assertEqual(result["minimum_shortfall"], {"single": 2})
        self.assertEqual(result["uncovered"], {"single": 52})
        self.assertIsNone(result["total"])

    def test_all_stock_or_no_quotes(self):
        self.doc["offers"] = []
        self.assertIsNone(compare(self.doc)["plans"][0]["total"])
        self.doc["stock"].update(single=12, cover=12)
        self.assertEqual(compare(self.doc)["plans"][0]["total"], "0.00")

    def test_invalid_inputs(self):
        for key, value in (("price", "-1"), ("price", 0.1), ("price", "1.005"),
                           ("step", 0), ("minimum", True), ("limit", -1),
                           ("contains", {"alien": 1}), ("contains", {"cover": 0})):
            with self.subTest(key=key, value=value):
                row = self.doc["offers"][0]
                before = row.copy()
                row[key] = value
                with self.assertRaises(ValueError):
                    compare(self.doc)
                self.doc["offers"][0] = before

    def test_order_and_dates(self):
        result = compare(self.doc)
        self.doc["offers"].reverse()
        self.assertEqual(result, compare(self.doc))
        self.doc.update(as_of="2026-01-09", valid_days=0)
        result = compare(self.doc)
        self.assertIn("KIT", result["excluded"])
        self.assertIn("S6", result["excluded"])

    def test_exact_against_independent_enumeration(self):
        rng = random.Random(97)
        for _ in range(250):
            demand = {k: rng.randint(1, 7) for k in "ab"}
            offers = []
            choices = []
            for i in range(4):
                units = {k: rng.randint(1, 4) for k in rng.choice(["a", "b", "ab"])}
                first, step, limit = rng.randint(1, 3), rng.randint(1, 3), rng.randint(3, 6)
                offers.append(dict(id=str(i), contains=units, minimum=first, step=step,
                                   limit=limit, cents=rng.randint(1, 30)))
                choices.append([0, *range(first, limit + 1, step)])
            prices = []
            for counts in itertools.product(*choices):
                if all(sum(o["contains"].get(k, 0) * n for o, n in zip(offers, counts)) >= q
                       for k, q in demand.items()):
                    prices.append(sum(o["cents"] * n for o, n in zip(offers, counts)))
            if prices:
                self.assertEqual(solve(demand, offers)[0], min(prices))


if __name__ == "__main__":
    unittest.main()
