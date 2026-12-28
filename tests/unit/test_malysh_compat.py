import json
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tropo.malysh import desk, live

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / 'malysh_frazy.json').read_text(encoding='utf-8'))
EXPECTED = json.loads((HERE / 'malysh_otvety.json').read_text(encoding='utf-8'))
LABELS = ['нейрокаталог', 'телегу', 'просмотр документов', 'создание снимков экрана', 'панель выбора эмодзи',
          'календарь', 'корзинну', 'папочка с фото', 'список команд', 'следующий десктоп']
LABELS += [f'{a} {b}' for a in ('панель', 'просмотр', 'мастер', 'редактор', 'архив')
           for b in ('снимков', 'таймеров', 'служб', 'загрузок', 'картинок',
                     'ключей', 'паролей', 'напоминаний', 'писем', 'мелодий')]


def phrases():
    for file in ('frazy.json', 'spravka_voprosy.json'):
        for row in json.loads((HERE / file).read_text(encoding='utf-8')):
            yield row['text']
    for group in DATA['dela'].values():
        yield from group
    yield from DATA['nelzya']


def extra():
    for verb in ('открой', 'запусти', 'проверь'):
        for label in LABELS:
            yield f'{verb} {label}'
    for when in ('через час', 'завтра в 10:00', 'через 10 минут', 'послезавтра в 12:30', 'через полчаса'):
        for task in ('купить хлеб и молоко', 'забрать костюм и ботинки', 'проверить духовку и выключить свет',
                     'позвонить маме и папе', 'распечатать письмо и отнести на почту', 'убрать стол и помыть посуду'):
            yield f'напомни {when} {task}'
    yield 'напомни через час про обед, а потом открой папку с фото'
    for verb in ('удали', 'отмени', 'сними'):
        for item in ('таймеры', 'напоминания', 'таймер', 'напоминание', 'все таймеры', 'все напоминания'):
            yield f'{verb} {item}'
    for item in ('интернет', 'звук', 'сеть', 'вайфай'):
        yield f'почини {item}'
    yield from ('открой', 'открой сайт', 'переключи рабочий стол', 'перейди на рабочий стол')


class Compatibility(unittest.TestCase):
    def setUp(self):
        apps = {key: desk.App(key, name, name, {name}) for name, ids in desk.KNOWN.items() for key in ids}
        apps.update({name: desk.App(name, name, name, {name}) for name in LABELS})
        self.enterContext(patch.object(desk, 'apps', return_value=apps))
        self.enterContext(patch.object(desk, 'sh', return_value=(0, 'firefox.desktop')))
        self.enterContext(patch.object(desk, '_tropo', return_value=(None, SimpleNamespace(search=lambda _: []))))
        self.enterContext(patch.object(desk.time, 'time', return_value=datetime(2026, 1, 15, 12).timestamp()))

    def test_previous_answers(self):
        self.assertEqual(len(set(LABELS)), 60)
        self.assertGreaterEqual(len(set(extra())), 200)
        rows = [*phrases(), *extra()]
        self.assertTrue(EXPECTED['both'].keys() | EXPECTED['alone'].keys() <= set(rows))
        for name in LABELS:
            self.assertEqual(EXPECTED['both']['открой ' + name], ['open_app', {'name': name}])
        for phrase in rows:
            for alone in (False, True):
                calls = desk.quick(phrase, alone)
                answer = EXPECTED['both'].get(phrase) or (alone and EXPECTED['alone'].get(phrase))
                if answer and answer[0] == 'open_app' and calls != [tuple(answer)]:
                    # Без ярлыка разрешена подсказка. С ярлыком обязателен исходный ответ.
                    name = answer[1]['name']
                    self.assertTrue(alone and calls, phrase)
                    self.assertFalse(desk.find_app(name), phrase)
                    self.assertEqual(calls, desk.quick(phrase, False), phrase)
                    app = desk.App(name, name, name, {name})
                    with patch.dict(desk.apps.return_value, {name: app}):
                        self.assertEqual(desk.quick(phrase, alone), [tuple(answer)], phrase)
                elif answer:
                    self.assertEqual(calls, [tuple(answer)], (phrase, alone))

    def test_live(self):
        desk.apps.return_value = {}
        right = questions = 0
        for key, group in DATA['dela'].items():
            for phrase in group:
                calls = desk.quick(phrase)
                right += calls in ([('confirm', {'key': key})], [tuple(live.catalog()[key]['call'])])
        self.assertGreaterEqual(right, 363)  # 75% от 484
        for phrase in DATA['nelzya']:
            calls = desk.quick(phrase)
            if previous := EXPECTED['both'].get(phrase):
                self.assertEqual(calls, [tuple(previous)], phrase)
            elif calls:
                self.assertEqual(calls[0][0], 'confirm', phrase)
                questions += 1
        self.assertLessEqual(questions, len(DATA['nelzya']) * .02)

    def test_unrelated(self):
        for phrase in ('скачай фильм', 'отмени печать', 'останови службы', 'купи игру', 'переведи письмо',
                       'скачай папку загрузок', 'переведи на следующий рабочий стол', 'отмени пароль',
                       'покажи загрузки писем', 'проверь звук флейты', 'удали все таймеры машины'):
            self.assertEqual(desk.quick(phrase), [], phrase)
