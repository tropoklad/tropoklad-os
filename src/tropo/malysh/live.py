"""Сходство с примерами простых просьб. Для подтверждения сохраняем только имя из словаря."""

import json
import re
import time
from functools import cache, lru_cache
from pathlib import Path


@cache
def catalog(file='live.json'):
    return json.loads(Path(__file__).with_name(file).read_text(encoding='utf-8'))


def confirm(key):
    from . import desk
    if key == 'undo':  # У отмены свой вопрос с описанием изменения и проверкой прав.
        return desk.do([('undo', {})], '')
    desk._store('pending.json', {'local': key, 'until': time.time() + desk.PATIENCE})
    return desk.Result(catalog()[key]['ask'], ask=True)


def accept(key):
    from . import desk
    return desk.do([tuple(catalog()[key]['call'])], '')


@cache
def vocabulary():
    text = ' '.join(p for row in catalog().values() for p in row['examples'])
    return set(re.findall('[а-я]+', text.lower().replace('ё', 'е'))) | set(' '.join(catalog('subjects.json')).split())


@lru_cache(2048)
def correct(w):
    if len(w) < 5 or w in vocabulary():
        return w
    hits = set()
    for i in range(len(w) + 1):
        a, b = w[:i], w[i:]
        edits = [a + b[1:], a + b[:2][::-1] + b[2:]]
        edits.extend(a + c + tail for c in 'абвгдежзийклмнопрстуфхцчшщъыьэюя' for tail in (b, b[1:]))
        hits.update(vocabulary().intersection(edits))
    return hits.pop() if len(hits) == 1 else w


def words(text):
    return re.findall('[а-я]+', re.sub(r'\b(?:дружок|дружище|слышь|будь добра?|пожалуйста|сынок|тропо|малыш)\b', '', text))


@cache
def index():
    result = {}
    for key, row in catalog().items():
        if key in ('nelzya', 'reminders_cancel'):
            continue
        samples = [set(words(p.lower().replace('ё', 'е'))) - FILLERS for p in row['examples']]
        # В длинных примерах встречаются посторонние слова из предыстории просьбы.
        known = set().union(*(sample for sample in samples if len(sample) <= 5))
        result[key] = known, samples
    return result


MORE = re.compile(r'\b(?:потом|затем|заодно|а еще)\b|\bи (?!(?:все )?(?:тайм|напом|отсчет))\w+|[,;] *(?:открой|включи|проверь) ')
DENY = re.compile(r'\b(?:не|ни|если|вчера|у меня игра|вроде|походу|или|уже|тоже|только|некоторые|был[аио]?|вернулся|зависла)\b')
COMMAND = r'\b(?:открой|включи|выключи|поставь|сделай|проверь|покажи|удали|отмени|верни|перейди|дай|запусти|сними)\b'
MODE = r'(?:мут|(?:режим )?без звука(?: режим)?|беззвучный(?: режим)?)'
ON = r'включи(?:ть)?|вруби(?:ть)?|поставь|поставить'
OFF = r'убери|убрать|выключи(?:ть)?|отключи(?:ть)?|сними|снять'
SWITCH = re.compile(rf'\b(?:(?:{ON}|{OFF}) (?:мне )?(?:на )?{MODE}|{MODE} (?:{ON}|{OFF}))\b')
CANCEL = re.compile(r'\b(?:отмени|сними|убери|удали|сотри|сбрось|очисти|отключи|выключи|обнули|останови|отменяй|снеси|погаси)\b')
ALL = re.compile(r'\b(?:все|весь (?:мой )?список)\b')
PLURAL = re.compile(r'\b(?:напоминания|напоминаний|напоминалки|напоминалок|таймеры|таймеров|отсчеты|отсчетов)\b')
REMAINDER = re.compile(rf'{CANCEL.pattern}|{PLURAL.pattern}|все|весь|список|из|и|с|мне|мои|мой|моих|разом|сразу|полностью')


def parse(low):
    if m := SWITCH.fullmatch(low):
        return [('volume', {'mute': bool(re.search(ON, m[0]))})]
    if re.fullmatch(r'(?:звук|громкость) на половину', low):
        return [('volume', {'to': 50})]
    if m := re.fullmatch(r'(?:сделай )?(?:(?:по)?(громче|тише) на |(прибавь|убавь) (?:на )?)([0-9]{1,3}) ?%?', low):
        return [('volume', {'by': int(m[3]) * (-1 if m[1] == 'тише' or m[2] == 'убавь' else 1)})]

    if not re.fullmatch('[а-я ,!-]{1,110}', low) or DENY.search(low) or MORE.search(low):
        return []
    fixed = re.sub('[а-я]{5,}', lambda m: correct(m[0]), low)
    if len(re.findall(COMMAND, fixed)) > 1:
        return []
    return match(fixed, fixed == low)


QUESTION = {'как', 'что', 'почему', 'где', 'когда', 'зачем',
            'можно', 'я', 'он', 'она', 'мы', 'ты', 'они', 'у', 'сколько', 'кто', 'если'}
FILLERS = {'мне', 'давай', 'плиз', 'пж', 'чуть', 'чуток', 'немного', 'малость', 'слегка', 'сейчас', 'сразу'}


def match(low, exact):
    tokens = words(low)
    if not tokens or tokens[0] in QUESTION:
        return []
    if CANCEL.search(low) and PLURAL.search(low):
        if ALL.search(low) and all(REMAINDER.fullmatch(w) for w in tokens):
            return [('confirm', {'key': 'reminders_cancel'})]
        return []
    if m := SWITCH.fullmatch(' '.join(tokens)):
        return [('confirm', {'key': 'mute' if re.search(ON, m[0]) else 'unmute'})]
    request = set(tokens) - FILLERS
    if len(request) < 2:
        return []
    if re.fullmatch(r'(?:(?:перейти|перейди|переключи|открой|покажи) (?:на )?(?:соседний |следующий )?|соседний )'
                    r'(?:рабочий стол|десктоп)(?: слева| перед этим)?', ' '.join(tokens)):
        side = 'previous' if tokens[-1] in ('слева', 'этим') else 'next'
        return [('confirm', {'key': 'desktop_' + side})]
    scores = []
    for key, (known, samples) in index().items():
        if request not in samples:
            if not request <= known:
                continue
            row = catalog()[key]
            groups = [tuple(row[field].split()) for field in ('roots', 'context') if field in row]
            if not all(any(w.startswith(group) for w in request) for group in groups):
                continue
        score = max(2 * len(request & sample) / (len(request) + len(sample)) for sample in samples)
        if score >= .5:
            scores.append((score, key))
    scores.sort(reverse=True)
    if not scores or (len(scores) > 1 and scores[0][0] - scores[1][0] < .05):
        return []
    _, key = scores[0]
    if exact and low in catalog()[key]['examples'] and key not in ('undo', 'folder_trash'):
        return [tuple(catalog()[key]['call'])]
    return [('confirm', {'key': key})]
