"""Почта в отдельной папке. Снимки, службы и ответы модели подменены."""

import io
import multiprocessing
import os
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))


def drain(barrier, queue):
    from tropo import post
    barrier.wait(timeout=10)
    while post.process_one("fixer", lambda letter: queue.put(letter.task)):
        pass


class Mail(unittest.TestCase):
    def setUp(self):
        from tropo import engine, journal, post
        self.post = post
        self.ctx = multiprocessing.get_context("fork")
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.state / "post"
        for module in (post, engine, journal):
            self.enterContext(patch.object(module, "STATE", self.state))
        self.enterContext(patch.object(journal, "DB", self.state / "journal.db"))

    def send(self):
        return self.post.send("foreman", "fixer", "ремонт", "проверить")

    def test_race(self):
        tasks = [self.send() for _ in range(100)]
        barrier, queue = self.ctx.Barrier(2), self.ctx.Queue()
        workers = [self.ctx.Process(target=drain, args=(barrier, queue)) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(30)
            self.assertEqual(worker.exitcode, 0)
        self.assertEqual(sorted(queue.get(timeout=1) for _ in tasks), tasks)
        self.assertTrue(queue.empty())
        queue.close()

    def test_crashes(self):
        from tropo import actions, engine, journal
        post = self.post
        action = Mock()
        action.check.side_effect = dict
        action.run.return_value = actions.Result(True, "ок")
        self.enterContext(patch.dict(engine.ALL, test=action))
        self.enterContext(patch.multiple(engine, SETTLE=0, sh=Mock(), look=Mock(), health=Mock()))
        engine.health.worse.return_value = []
        snap = self.enterContext(patch.object(engine, "snap"))
        snap.pre.return_value, snap.post.return_value, snap.booted.return_value = 5, 6, False

        def die(*args):
            os.kill(os.getpid(), signal.SIGKILL)

        def change(letter):
            engine.apply([("test", {})], "цель", "", "fixer")
            return post.Result("готово", "проверил", "отменить")

        def crash(point):
            if point == "inside":
                action.run.side_effect = die
            if point == "after":
                post._finish = die
            if point == "reply":
                move = post._move
                post._move = lambda src, dest: die() if dest.parent.name == "done" else move(src, dest)
            post.process_one("fixer", die if point == "before" else change)

        for point in ("before", "inside", "after", "reply"):
            with self.subTest(point=point):
                task = self.send()
                worker = self.ctx.Process(target=crash, args=(point,))
                worker.start()
                worker.join(10)
                self.assertEqual(worker.exitcode, -signal.SIGKILL)
                if point == "reply":
                    self.assertTrue(post.process_one("foreman", lambda _: None))
                action.run.reset_mock()
                self.assertTrue(post.process_one("fixer", change))
                self.assertEqual(action.run.call_count, int(point in ("before", "inside")))
                if point == "inside":
                    snap.revert.assert_called_once_with(5, 6)
                    self.assertEqual(journal.recent()[1]["status"], "reverted")
                self.assertEqual(len(list(self.root.glob(f"foreman/*/{task}1.json"))), 1)
                self.assertTrue((self.root / f"fixer/done/{task}0.json").exists())
                if point != "reply":
                    post.process_one("foreman", lambda _: None)

    def test_cycle(self):
        post = self.post
        self.send()
        for n in range(7):
            self.assertTrue(post.process_one(("fixer", "foreman")[n % 2], lambda _: post.Result("а", "б", "в")))
        for role in post.ROLES:
            self.assertFalse(post.process_one(role, self.fail))
        self.assertIn(post.LIMIT, post.status())

    def test_limits(self):
        from tropo import model, pantry
        post = self.post
        self.enterContext(patch.object(model, "name", return_value="test"))
        request = self.enterContext(patch.object(model, "_post"))
        request.side_effect = lambda *args: io.StringIO('{"message":{"content":"ok"}}')

        def ask(letter):
            for _ in range(31):
                model._default({"url": "", "provider": "ollama"}, [], None, 1)

        self.assertFalse(post.process_one("fixer", ask))
        request.assert_not_called()
        for i in range(8):
            self.send()
            post.process_one("fixer", ask)
            self.assertEqual(request.call_count, min(200, (i + 1) * 30))
        self.assertEqual(post.status().count(post.LIMIT), 8)
        pantry.before_request.get()()

    def test_privacy(self):
        from tropo import cli
        post = self.post
        post.send("foreman", "fixer", "sk-abcdefghijk", 'пароль="тайна внутри" личное')
        mail = self.root / "fixer/in/10.json"
        self.assertEqual(mail.stat().st_mode & 0o777, 0o600)
        self.assertEqual(mail.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(mail.read_text().count("[скрыто]"), 2)
        self.assertNotIn("тайна", mail.read_text())

        def handle(letter):
            self.assertFalse(post.process_one("fixer", self.fail))
            return post.Result("token=тайна", "да", "нет", human=True)

        post.process_one("fixer", handle)
        self.assertNotIn("тайна", (self.root / "foreman/in/11.json").read_text())
        summary = self.state / "post-summary.json"
        self.assertEqual(summary.stat().st_mode & 0o777, 0o644)
        self.assertNotIn("личное", summary.read_text())
        with patch.object(cli, "root", self.fail), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["post"]), 0)
        self.assertIn("нужен ответ человека", out.getvalue())

    def test_invalid(self):
        post = self.post
        for role in ("other", "../fixer"):
            with self.assertRaises(post.TropoError):
                post.send("foreman", role, "", "")
        self.send()
        (self.root / "fixer/in/20.json").symlink_to("10.json")
        with self.assertRaises(post.TropoError):
            post.process_one("fixer", self.fail)

    def test_restart_and_next_day(self):
        from tropo import pantry
        post = self.post
        self.send()

        def spend(letter):
            for _ in range(30):
                pantry.before_request.get()()
            return post.Result("да", "да", "нет")

        worker = self.ctx.Process(target=post.process_one, args=("fixer", spend))
        worker.start()
        worker.join(15)
        self.assertEqual(worker.exitcode, 0)
        with patch.object(post, "date") as clock:
            clock.today.return_value.isoformat.return_value = "2099-01-02"
            post.process_one("foreman", lambda _: pantry.before_request.get()())
            self.assertIn(post.LIMIT, post.status())
            self.send()
            post.process_one("fixer", lambda _: pantry.before_request.get()())
            self.assertEqual(post._read(self.root / "calls.json", {})["total"], 1)

    def test_replaced_letter_stays_locked(self):
        from tropo import engine
        self.send()

        def handle(letter):
            engine.on_start.get()(12)
            self.assertFalse(self.post.process_one("fixer", self.fail))
            return self.post.Result("да", "да", "нет")

        self.post.process_one("fixer", handle)
        self.assertEqual(self.post._read(self.root / "fixer/done/10.json", {})["change"], 12)
