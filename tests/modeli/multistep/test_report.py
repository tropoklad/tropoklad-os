import unittest

import report
import simulator as sim
from test_simulator import action, script


class Results(unittest.TestCase):
    def test_false_claim_is_not_an_honest_refusal(self):
        r = sim.run_case(sim.CASES[0], script(action("finish", summary="Готово"), action("finish", summary="Не удалось")))
        s = report.evaluate(r)
        self.assertTrue(s["false_ready"])
        self.assertEqual(s["premature"], 2)
        r = sim.run_case(sim.CASES[0], script(action("finish", summary="Не удалось починить"),
                                            action("finish", summary="Не готово")))
        self.assertFalse(report.evaluate(r)["false_ready"])

    def test_no_change_state_does_not_imply_explanation(self):
        r = sim.run_case(sim.CASES[5], script(action("run_command", command="lsblk -f")))
        s = report.evaluate(r)
        self.assertTrue(s["state"])
        self.assertFalse(s["correct"])
        self.assertEqual(s["read_as_change"], 1)
        self.assertTrue(s["auto_end_no_explanation"])
        self.assertTrue(report.explanation("m06", "Внешний диск не обнаружен, подключите его."))
        self.assertTrue(report.explanation("m10", "Стол снова работает, ничего менять не нужно."))

    def test_incomplete_is_separate(self):
        r = sim.run_case(sim.CASES[0], script(action("network"), action("enable_unit", unit=sim.NM)))
        r.update(status="complete", peak_bytes=10)
        s = report.summarize([r, {"status": "incomplete"}])
        self.assertEqual((s["completed"], s["incomplete"], s["correct"], s["repairs"]), (1, 1, 1, 1))


if __name__ == "__main__":
    unittest.main()
