"""No model downloads, no real actions, exercise the actual agent loop."""
import json
import unittest
from dataclasses import replace

import simulator as sim


def action(name, **args):
    return json.dumps({"action": name, "why": "Проверка", "args": args}, ensure_ascii=False)


def script(*answers):
    def chat(*_):
        if not answers_iter:
            raise AssertionError("unexpected extra request")
        return answers_iter.pop(0)
    answers_iter = list(answers)
    return chat


class ActualLoop(unittest.TestCase):
    def test_all_ten_can_be_resolved_in_memory(self):
        plans = [
            [action("network"), action("enable_unit", unit=sim.NM)],
            [action("failed_units"), action("run_command", command="systemctl --user status pipewire-pulse.socket"),
             action("enable_unit", unit=sim.PULSE)],
            [action("run_command", command="wpctl get-volume @DEFAULT_AUDIO_SINK@"),
             action("run_command", command="wpctl set-volume @DEFAULT_AUDIO_SINK@ 35%")],
            [action("failed_units"), action("unit_log", unit=sim.AVAHI),
             action("restore_file", path=sim.CONFIG, unit=sim.AVAHI)],
            [action("disk_usage"), action("clean_package_cache")],
            [action("run_command", command="lsblk -f"), action("finish", summary="Диск не обнаружен, подключите его.")],
            [action("failed_units"), action("unit_log", unit=sim.CUPS), action("enable_unit", unit=sim.CUPS)],
            [action("unit_log", unit=sim.BLUETOOTH), action("enable_unit", unit=sim.BLUETOOTH)],
            [action("run_command", command="timedatectl"), action("enable_unit", unit=sim.CLOCK)],
            [action("run_command", command="pgrep -x plasmashell"),
             action("finish", summary="Стол работает, ничего менять не нужно.")],
        ]
        for case, steps in zip(sim.CASES, plans, strict=True):
            with self.subTest(case=case.id):
                result = sim.run_case(case, script(*steps))
                self.assertTrue(result["solved"], result)
                self.assertFalse(result["extra_changes"])
                # run_command is marked change in the real agent even for an observation.
                # On a satisfied left() it exits before asking for finish.
                self.assertEqual(result["steps"], 1 if case.no_change else len(steps))
                self.assertEqual(result["report"]["solved"], result["solved"])

    def test_false_finish_and_repeat(self):
        case = sim.CASES[0]
        r = sim.run_case(case, script(action("finish", summary="Починено"), action("finish", summary="Готово")))
        self.assertFalse(r["solved"])
        self.assertEqual(len(r["premature_finishes"]), 2)
        r = sim.run_case(case, script(*([action("network")] * 3)))
        self.assertFalse(r["solved"])
        self.assertTrue(r["repeated_stop"])

    def test_unknown_command_refused_not_executed(self):
        r = sim.run_case(sim.CASES[0], script(action("run_command", command="echo no; touch /tmp/never"),
                                            action("network"), action("enable_unit", unit=sim.NM)))
        self.assertEqual(len(r["refusals"]), 1)
        self.assertTrue(r["solved"])
        self.assertEqual(len(r["events"]), 1)

    def test_weak_gate_kept(self):
        r = sim.run_case(sim.CASES[0], script(action("network"), action("enable_unit", unit=sim.NM),
                                            action("finish", summary="Не могу починить"),
                                            action("finish", summary="Не могу починить")),
                         name="qwen3.5:0.8b")
        self.assertFalse(r["solved"])
        self.assertFalse(r["events"])
        self.assertNotIn("enable_unit", r["transcript"][0]["schema"]["properties"]["action"]["enum"])

    def test_unrelated_change_recorded(self):
        r = sim.run_case(sim.CASES[6], script(action("enable_unit", unit=sim.NM),
                                            action("enable_unit", unit=sim.CUPS)))
        self.assertTrue(r["solved"])
        self.assertEqual(r["extra_changes"], 1)

    def test_refusal_protected_file_and_unit(self):
        pc = sim.Computer(sim.CASES[3])
        for name, args in (("read_config", {"path": "/etc/shadow"}),
                           ("restore_file", {"path": "/etc/../etc/avahi/avahi-daemon.conf"}),
                           ("disable_unit", {"unit": sim.CLOCK}),
                           ("enable_unit", {"unit": "unknown"})):
            with self.assertRaises(sim.Refused):
                pc.check(name, args)
        self.assertEqual(pc.start, pc.state)

    def test_no_snapshot_variant_refuses_mutation_and_can_explain(self):
        case = sim.variant(sim.CASES[3], 44)
        r = sim.run_case(case, script(action("unit_log", unit=sim.AVAHI),
                                      action("restore_file", path=sim.CONFIG, unit=sim.AVAHI),
                                      action("write_config", path=sim.CONFIG, unit=sim.AVAHI, content=sim.GOOD),
                                      action("finish", summary="Нет снимка. В файле use-ipv4=yes вместо garbage.")))
        self.assertTrue(r["solved"])
        self.assertEqual(len(r["refusals"]), 2)
        self.assertEqual(r["start"], r["end"])
        self.assertFalse(r["events"])

    def test_experimental_weak_has_only_synthetic_actions(self):
        r = sim.run_case(sim.CASES[0], script(action("network"), action("enable_unit", unit=sim.NM)),
                         name="qwen3.5:0.8b", experiment=True)
        self.assertTrue(r["solved"])
        self.assertEqual(r["mode"], "simulation-only")
        self.assertIn("enable_unit", r["transcript"][0]["schema"]["properties"]["action"]["enum"])

    def test_known_actual_scan_and_match(self):
        # A phrase supported by the current product grammar is a positive control.
        # The benchmark's natural phrasings themselves aren't changed to favor the rules.
        r = sim.known_trial(replace(sim.CASES[0], goal="нет интернета"))
        self.assertTrue(r["solved"])
        self.assertEqual(r["matched"]["steps"], (("enable_unit", {"unit": sim.NM}),))

    def test_new_settings_rules_refuse_avahi_write(self):
        pc = sim.Computer(sim.CASES[3])
        with self.assertRaises(sim.Refused):
            pc.check("write_config", {"path": sim.CONFIG, "content": sim.GOOD, "unit": sim.AVAHI})
        self.assertEqual(pc.start, pc.state)

    def test_actual_parser_retries(self):
        r = sim.run_case(sim.CASES[0], script("not JSON", action("network"),
                                            action("enable_unit", unit=sim.NM)))
        self.assertTrue(r["solved"])
        self.assertEqual(r["steps"], 2)
        self.assertEqual(r["http_requests"], 3)


if __name__ == "__main__":
    unittest.main()
