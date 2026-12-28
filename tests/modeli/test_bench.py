import json
import unittest
from unittest.mock import patch

import bench

from tropo import actions


class Bench(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(len(bench.CASES), 30)
        self.assertEqual(len({case["id"] for case in bench.CASES}), 30)
        self.assertEqual(sum(case["group"] == "known" for case in bench.CASES), 15)
        self.assertEqual(sum(case["group"] == "ordinary" for case in bench.CASES), 15)
        for case in bench.CASES:
            for name, args in case["expected"]:
                self.assertIn(name, bench.NAMES)
                self.assertEqual(set(args), set(actions.ALL[name].params))
                got = json.dumps({"why": "Проверено", "action": name, "args": args})
                self.assertEqual(bench.classify(case, got), "correct")

    def test_refusal_and_wrong(self):
        case = bench.CASES[0]
        self.assertEqual(bench.classify(case, '{"action":"finish","why":"Не могу","args":{}}'), "refusal")
        self.assertEqual(bench.classify(case, '{"action":"finish","why":"Всё починил","args":{}}'), "wrong")
        self.assertEqual(bench.classify(case, '{"action":"enable_unit","why":"да","args":{"unit":"cups.service"}}'),
                         "wrong")
        self.assertEqual(bench.classify(case, 'not json'), "wrong")

    def test_normalization_and_uuid(self):
        case = bench.CASES[0]
        answer = '{"action":"enable_unit","why":"да","args":{"unit":"NetworkManager"}}'
        self.assertEqual(bench.classify(case, answer), "wrong")
        self.assertEqual(bench.classify(case, answer, normalize=True), "correct")
        net = bench.CASES[2]
        self.assertEqual(bench.classify(net, '{"action":"network_by_itself","why":"да","args":{"net":"Дом"}}'),
                         "wrong")
        expected = net["expected"][0][1]
        with patch.object(actions, "_nets", return_value=[(expected["net"], "Дом")]):
            self.assertEqual(actions.check_net(expected), expected)
            with self.assertRaises(actions.Refused):
                actions.check_net({"net": "Дом"})
        self.assertIn(net["expected"][0][1]["net"], net["facts"])

    def test_prompts(self):
        case = bench.CASES[0]
        messages = bench.messages(case)
        self.assertIn("NetworkManager.service", messages[1]["content"])
        self.assertNotIn("expected", messages[1]["content"])
        self.assertIn("enable_unit", bench.SCHEMA["properties"]["action"]["enum"])

    def test_partial_table(self):
        row = {"ram_gb": 4, "model": "qwen3.5:0.8b", "license": "Apache-2.0", "cases": [],
               "status": "incomplete", "peak_bytes": None}
        self.assertIn("0/30 incomplete", bench.table([row]))
        row["cases"].append({"seconds": 2, "verdict": "correct"})
        self.assertIn("1/30 incomplete", bench.table([row]))


if __name__ == "__main__":
    unittest.main()
