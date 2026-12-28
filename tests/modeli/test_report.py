import json
import unittest

import report


def answer(case_id, action, args):
    return {"id": case_id, "group": "known", "verdict": "wrong", "seconds": 1.0,
            "answers": [json.dumps({"action": action, "args": args, "why": "Проверка"})]}


class Report(unittest.TestCase):
    def test_corrected_uuid_replaces_old_answer(self):
        old = {"cases": [answer("k01", "enable_unit", {"unit": "NetworkManager"}),
                         answer("k03", "network_by_itself", {"net": "Дом"})],
               "peak_bytes": 100}
        corrected = {"cases": [answer("k01", "network", {}),
                               answer("k03", "network_by_itself",
                                      {"net": "12345678-1234-4234-8234-123456789abc"})],
                     "peak_bytes": 90}
        result = report.summarize(old, corrected)
        self.assertEqual((result["n"], result["correct"], result["exact"]), (2, 2, 1))
        self.assertEqual(result["original_peak_bytes"], 100)
        self.assertEqual(result["repeat_peak_bytes"], 90)

    def test_missing_case_not_fabricated(self):
        old = {"cases": [answer("k03", "network_by_itself", {"net": "Дом"})], "peak_bytes": 100}
        result = report.summarize(old, None)
        self.assertEqual((result["n"], result["correct"]), (0, 0))
        self.assertIsNone(result["median"])

    def test_different_model_rejected(self):
        with self.assertRaises(ValueError):
            report.summarize({"digest": "a"}, {"digest": "b"})


if __name__ == "__main__":
    unittest.main()
