import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from tropo.malysh import desk, live, memory, talk


class Volume(unittest.TestCase):
    def test_relative(self):
        for phrase, delta in [('сделай громче на 5', 5), ('прибавь 20', 20), ('тише на 7%', -7), ('убавь 15', -15)]:
            with self.subTest(phrase=phrase):
                self.assertEqual(desk.quick(phrase), [('volume', {'by': delta})])

    def test_absolute(self):
        self.assertEqual(desk.quick('громкость 40'), [('volume', {'to': 40})])
        self.assertEqual(desk.quick('звук на половину'), [('volume', {'to': 50})])


class Local(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enterContext(patch.object(memory, 'home', return_value=Path(home.name)))
        self.enterContext(patch.object(talk, '_think', side_effect=AssertionError('Вызвана модель')))
        self.enterContext(patch.object(talk, '_remember'))
        self.volume = Mock(return_value=desk.Result('Готово'))
        self.enterContext(patch.dict(desk.HANDS, volume=self.volume))

    def ask(self):
        reply = talk.answer('прибавь мне немного звука')
        self.assertTrue(reply.ask)
        self.assertEqual(reply.say, 'Сделать громче?')
        self.volume.assert_not_called()

    def test_yes_once(self):
        self.ask()
        self.assertEqual(talk.answer('Да!').say, 'Готово')
        self.assertFalse(desk.decide(True).ok)
        self.volume.assert_called_once_with(by=10)

    def test_no_and_expiry(self):
        self.ask()
        talk.answer('Нет')
        self.assertFalse(desk.pending())
        self.ask()
        with patch.object(live.time, 'time', return_value=live.time.time() + desk.PATIENCE + 1):
            self.assertFalse(desk.decide(True).ok)
        self.volume.assert_not_called()

    def test_sensitive(self):
        for phrase, key in [('сними все напоминалки', 'reminders_cancel'), ('покажи мне корзину на компе', 'folder_trash'),
                            ('откати последнее действие', 'undo')]:
            with self.subTest(phrase=phrase):
                calls = desk.quick(phrase)
                self.assertEqual(calls, [('confirm', {'key': key})])
                desk._store('last.json', {'id': 8, 'said': 'установил пакет'})
                with patch.object(desk, 'mine', return_value=True), patch.object(desk, 'sh', return_value=(0, '')):
                    self.assertTrue(desk.do(calls, phrase).ask)
                self.assertTrue(desk.pending())
                desk.decide(False)

    def test_refuse(self):
        for phrase in ('открыла папку с фото', 'не прибавь 20', 'прибавь 20?', 'сделай громче, поставь на паузу',
                       'открой документы и таймеры', 'расскажи как открыть загрузки',
                       'открой мои документы, музыку'):
            with self.subTest(phrase=phrase):
                self.assertEqual(desk.quick(phrase), [])

    def test_other_subjects(self):
        for phrase in ('снизь яркость монитора', 'убери мут в скайпе', 'включи звук в браузере',
                       'прибавь громкость в приложении', 'открой папку с музыкой в телефоне',
                       'отключи все напоминания в приложении', 'проверь звук и переключи стол',
                       'сделай тише микрофон', 'сделай громче в новом мессенджере'):
            with self.subTest(phrase=phrase):
                self.assertEqual(desk.quick(phrase), [])

    def test_unmute(self):
        for phrase in ('Отключи мут', 'убери беззвучный', 'убери беззвучный режим', 'сними мут'):
            self.assertEqual(desk.quick(phrase), [('volume', {'mute': False})])
        self.assertEqual(desk.quick('включи мут'), [('volume', {'mute': True})])
        self.assertEqual(desk.quick('Дружок, отключи мут'), [('confirm', {'key': 'unmute'})])

    def test_cancel_all(self):
        for phrase in ('убери весь список напоминаний', 'сними все мои таймеры',
                       'очисти весь список моих напоминаний', 'отключи все таймеры и напоминания'):
            cancel = Mock(return_value=desk.Result('Готово'))
            with self.subTest(phrase=phrase), patch.dict(desk.HANDS, reminders=cancel):
                reply = talk.answer(phrase)
                self.assertTrue(reply.ask)
                self.assertEqual(reply.say, 'Отменить все напоминания?')
                talk.answer('Нет')
                self.assertTrue(talk.answer(phrase).ask)
                cancel.assert_not_called()
                self.assertFalse(talk.answer('Да').ask)
                cancel.assert_called_once_with(do='cancel')

    def test_cancel_scope(self):
        self.assertEqual(desk.quick('отмени напоминание'), [('reminders', {'do': 'one'})])
        self.assertEqual(desk.quick('отмени напоминания'), [('reminders', {'do': 'cancel'})])
        for phrase in ('сними одно напоминание', 'убери таймер на чай',
                       'отмени все напоминания на завтра', 'не убирай все напоминания', 'удали все напоминания?',
                       'сними все таймеры и сделай погромче', 'отключи одно из всех напоминаний'):
            with self.subTest(phrase=phrase):
                self.assertEqual(desk.quick(phrase), [])

    def test_single_edit(self):
        for raw, expected in [('интрнет', 'интернет'), ('карзина', 'корзина'), ('интерннет', 'интернет'),
                              ('интренет', 'интернет'), ('аткрой', 'открой'), ('корзиня', 'корзиня'),
                              ('звук', 'звук'), ('кинотеатре', 'кинотеатре'), ('кинотеатреа', 'кинотеатре'),
                              ('дискрде', 'дискорде'), ('интт', 'интт')]:
            with self.subTest(raw=raw):
                self.assertEqual(live.correct(raw), expected)
        # Три замены последней буквы дают «корзина», «корзину», «корзине».
        self.assertTrue({'корзина', 'корзину', 'корзине'} <= live.vocabulary())
        self.assertEqual(desk.quick('включи звук в дискрде'), [])
        self.assertEqual(desk.quick('не аткрой загрузки'), [])
        self.assertEqual(desk.quick('проверь интрнет и открой загрузки'), [])

    def test_corrected_requests_wait(self):
        self.assertEqual(desk.quick('аткрой загрузки'), [('open_folder', {'name': 'downloads'})])
        self.assertEqual(desk.quick('открой карзину'), [('open_folder', {'name': 'trash'})])
        for phrase, key in [('проверь интрнет', 'check_check_internet'), ('проверь интренет', 'check_check_internet'),
                            ('проверь интерннет', 'check_check_internet')]:
            with self.subTest(phrase=phrase):
                self.assertEqual(desk.quick(phrase), [('confirm', {'key': key})])
        self.assertTrue(talk.answer('сделай грромче').ask)
        self.volume.assert_not_called()
        talk.answer('да')
        self.volume.assert_called_once_with(by=10)
        self.assertEqual(desk.quick('напомни через полчаса позвонить внуку')[0][1]['text'], 'позвонить внуку')

    def test_corrected_app_opens(self):
        launch = Mock(return_value=desk.Result('Готово'))
        with patch.object(desk, 'find_app', return_value=[Mock()]), patch.dict(desk.HANDS, open_app=launch):
            talk.answer('аткрой браузер')
            launch.assert_called_once_with(name='браузер')

    def test_desktop_direction(self):
        for phrase, side in [('перейти на рабочий стол', 'next'), ('переключи десктоп', 'next'),
                             ('перейди на прошлый рабочий стол', 'previous'), ('переключи на десктоп перед этим', 'previous'),
                             ('соседний десктоп слева', 'previous'),
                             ('открой следующий десктоп', 'next'), ('покажи соседний рабочий стол', 'next')]:
            with self.subTest(phrase=phrase):
                self.assertEqual(desk.quick(phrase), [('confirm', {'key': 'desktop_' + side})])
        self.assertEqual(desk.quick('открой папку рабочий стол'), [('open_folder', {'name': 'desktop'})])
        self.assertEqual(desk.quick('переключи десктоп в браузере'), [])

    def test_silent_mode(self):
        for verb in ('включи', 'вруби', 'поставь', 'включить', 'убери', 'сними', 'отключи', 'снять'):
            mute = verb in ('включи', 'вруби', 'поставь', 'включить')
            for mode in ('без звука', 'беззвучный режим', 'режим без звука', 'без звука режим'):
                for phrase in (f'{verb} {mode}', f'{mode} {verb}'):
                    with self.subTest(phrase=phrase):
                        self.assertEqual(desk.quick(phrase), [('volume', {'mute': mute})])
