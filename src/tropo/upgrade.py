"""Подготовка полного обновления Arch и сообщения для человека."""

import os
import re
import shutil
import time
import xml.etree.ElementTree as ET
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime
from email.utils import parsedate_to_datetime
from fnmatch import fnmatchcase
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

from . import base
from .base import TropoError, sh

progress = ContextVar("progress", default=lambda text: None)
LOCK = Path('/var/lib/pacman/db.lck')
PROC = Path('/proc')
LOG = Path('/var/log/pacman.log')
MODULES = Path('/usr/lib/modules')
ETC = Path('/etc')
NET = Path('/sys/class/net')
SCREEN = Path('/dev/tty0')
MONTH = 30 * 86400
BUSY = 'Уже работает pacman или магазин программ. Дождись окончания и повтори обновление.'
WAITS = 'NetworkManager-wait-online.service'     # падает и тогда, когда просто нет Wi-Fi


def mark(name='after-update'):
    """Метка для службы при загрузке. after-update лежит, пока обновление не проверено после перезагрузки,
    unfinished, пока идёт любое изменение: осталась после загрузки, значит его оборвало питание.
    С номером внутри: оборвалась отмена этого изменения."""
    from . import journal

    return journal.STATE / name


def begin(undoing=''):
    """Положить unfinished и дождаться диска: без fsync после рывка от метки остаётся пустой файл или ничего."""
    with mark('unfinished').open('w') as file:
        file.write(str(undoing))
        file.flush()
        os.fsync(file.fileno())
    return mark('unfinished')


def explain(output):
    # Это шум systemd, а не причина отказа pacman. Остальные строки по-прежнему проверяем.
    errors = '\n'.join(line for line in output.splitlines()
                       if not re.search(r'failed to connect to (?:audit log|system scope bus)', line, re.I))
    for pattern, message in (
        (r'unknown (public )?key|unknown trust|key .* is not known|key .* (is unknown|could not be looked up|is not in keyring)',
         'Неизвестный ключ подписи. Проверь дату и обнови ключи archlinux-keyring перед полным обновлением.'),
        (r'exists in filesystem|file exists|conflicting files',
         'Файл уже существует. Проверь его владельца через pacman -Qo и сохрани копию перед заменой.'),
        (r'breaks dependency|could not satisfy dependencies|unable to satisfy dependency|cannot resolve|conflicting dependencies',
         'Зависимости пакетов не сходятся. Проверь отложенные пакеты IgnorePkg и повтори полное обновление.'),
        (r'no space left|not enough free (disk )?space|too full|insufficient disk space',
         'Кончилось место. Освободи место на системном разделе и повтори.'),
        (r'network is unreachable|operation too slow|connection reset|transfer closed|could not resolve host|'
         r'failure when receiving|partial file|connection was reset',
         'Прервалась связь. Проверь интернет и повтори.'),
        (r'timed out|timeout|failed to connect(?! to (?:audit log|system scope bus))|'
         r'could not connect|returned error: (404|5\d\d)|connection refused',
         'Зеркало Arch не отвечает. Повтори позже или выбери другое зеркало.'),
        (r'unable to lock database', BUSY),
    ):
        if re.search(pattern, errors, re.I):
            return message + '\n' + output
    return output


def holds(process):
    """Держит ли программа замок. Магазины зовут не pacman, а его библиотеку: она не закрывает замок, пока работает."""
    for handle in (process / 'fd').iterdir():
        try:
            if handle.readlink() == LOCK:
                return True
        except FileNotFoundError:
            continue
    return False


def idle(clean=False):
    try:
        lock = LOCK.lstat()
    except FileNotFoundError:
        lock = None
    for directory in PROC.iterdir():
        if not directory.name.isdigit():
            continue
        entry = directory / "comm"
        try:
            if entry.read_bytes().strip() == b'pacman' or (clean and lock and holds(directory)):
                raise TropoError(BUSY)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as error:
            raise TropoError('Не удалось проверить, работает ли pacman. Замок оставлен.') from error
    if clean and lock:
        if LOCK.lstat() != lock:
            raise TropoError(BUSY)
        LOCK.unlink()


def check(needed=0, clean=False):
    from . import crew

    if crew.on_battery():
        for supply in crew.POWER.glob('*'):
            try:
                if (supply / 'type').read_text().strip() != 'Battery':
                    continue
                if (supply / 'scope').exists() and (supply / 'scope').read_text().strip() == 'Device':
                    continue
                if (supply / 'present').exists() and (supply / 'present').read_text().strip() == '0':
                    continue
                if int((supply / 'capacity').read_text()) < 30:
                    raise TropoError('Заряд батареи ниже 30 %. Подключи питание и повтори обновление.')
            except (OSError, ValueError):
                continue
    free = shutil.disk_usage('/').free
    if free < needed + 1e9:
        raise TropoError(f'Мало места. Свободно {free/1e9:.2f} ГБ, нужно с запасом {(needed+1e9)/1e9:.2f} ГБ. Освободи место.')
    idle(clean)


def last_update():
    from . import journal

    rows = journal.upgrades()
    last = max((r['ended'] for r in rows if r['status'] == 'done'), default=0)
    discarded = [(int(r['at']), r['ended'] or time.time()) for r in rows if r['status'] != 'done']
    pending = False
    try:
        with LOG.open(errors='replace') as lines:
            for line in lines:
                if '[PACMAN] Running ' in line:
                    pending = False
                    # Систему ставили из свежих пакетов: первая запись журнала и есть первое полное обновление.
                    last = last or datetime.fromisoformat(line[1:line.index(']')]).timestamp()
                elif '[PACMAN] starting full system upgrade' in line:
                    pending = True
                elif pending and '[ALPM] transaction completed' in line:
                    pending = False
                    stamp = datetime.fromisoformat(line[1:line.index(']')]).timestamp()
                    if stamp > last and not any(a <= stamp <= b for a, b in discarded):
                        last = stamp
    except (OSError, ValueError):
        pass
    return last


def news(since):
    found = []
    try:
        with urlopen('https://archlinux.org/feeds/news/', timeout=5) as response:
            feed = ET.fromstring(response.read(1024 * 1024))
    except (OSError, ValueError, ET.ParseError, LookupError, HTTPException):
        return ''
    installed = set(sh('pacman', '-Qq', errors=False).out.split())
    known = installed | set(sh('pacman', '-Slq', errors=False).out.split())
    for item in feed.iter('item'):
        title = ' '.join(item.findtext('title', '').split())
        link = item.findtext('link', '').strip()
        if not re.search(r'\bmanual intervention\b', title, re.I) or not link.startswith('https://archlinux.org/'):
            continue
        about = known.intersection(re.findall(r'[a-z0-9][\w.+@-]*', title.lower()))
        if about and not about & installed:          # о программе, которой здесь нет
            continue
        try:
            if parsedate_to_datetime(item.findtext('pubDate', '')).timestamp() > since:
                found.append(f'{title}\n{link}')
        except (TypeError, ValueError, OverflowError):
            continue
    return '\n'.join(['Arch предупреждает о ручных действиях:', *found]) if found else ''


def advisories(since):
    """Важные новости для отчёта, а не повод остановить обновление."""
    try:
        # Нужны именно установленные версии, не версии из свежей базы.
        query = sh('pacman', '-Q', errors=False)
        if not query.ok or not query.out.strip():
            return ''
        installed = {}
        for line in query.out.splitlines():
            if len(parts := line.split()) == 2:
                installed[parts[0]] = parts[1]
        with urlopen('https://archlinux.org/feeds/news/', timeout=5) as response:
            feed = ET.fromstring(response.read(1024 * 1024))
    except (OSError, ValueError, ET.ParseError, LookupError, HTTPException):
        return ''
    notes = []
    foreign = None
    for item in feed.iter('item'):
        title = ' '.join(item.findtext('title', '')[:300].split())
        link = item.findtext('link', '').strip()
        if not link.startswith('https://archlinux.org/') or re.search(r'\bmanual intervention\b', title, re.I):
            continue
        if re.search(r'\bgcc-libs\b.*\b(?:replaced|split)\b', title, re.I):
            try:
                if parsedate_to_datetime(item.findtext('pubDate', '')).timestamp() <= since:
                    continue
                if foreign is None:
                    result = sh('pacman', '-Qm', errors=False)
                    foreign = result.ok and any(line.split()[0] not in {'tropoklad', 'tropoklad-voice'}
                                                for line in result.out.splitlines() if line.strip())
            except (OSError, TypeError, ValueError, OverflowError):
                continue
            if foreign:
                notes.append('Arch меняет gcc-libs. Проверь обновления пакетов, установленных не из репозиториев.\n' + link)
        elif re.search(r'\b(?:security|vulnerabilit\w*|CVE-\d+|prevent|attack\w*|remote code execution)\b', title, re.I):
            # Сверяем границу версии из заголовка; даже давняя новость важна, если пакет отложили в IgnorePkg.
            for package, version in re.findall(r'([a-z0-9][a-z0-9_.+@-]*)\s*(?:≥|>=)\s*([0-9][\w.+:~-]*)', title, re.I):
                current = installed.get(package.lower())
                if current is None:
                    continue
                try:
                    cmp = sh('vercmp', current, version, errors=False)
                except (OSError, ValueError):
                    continue
                if cmp.ok and cmp.out.strip() == '-1':
                    what = ('закрывает дыру в сертификатах' if package.lower() == 'ca-certificates-mozilla'
                            else 'устраняет уязвимость')
                    notes.append(f'Обновление {package} до {version} или новее {what}.\n{link}')
    return '\n'.join(dict.fromkeys(notes))


def hook_failures(output):
    """Код pacman 0 не значит, что каждый шаг настройки прошёл."""
    steps = []
    boot = False
    modules = False
    step = ''
    for line in output.splitlines():
        # Убираем управляющие коды терминала, но сохраняем имя шага.
        line = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', line).strip()
        if line.startswith((':: Running ', ':: Processing ', ':: Starting ')):
            step = ''
        if match := re.match(r'\(\s*\d+\s*/\s*\d+\s*\)\s+(.+)', line):
            step = match[1].removesuffix('...').strip()
        if re.match(r'^(?:error:\s*)?command failed to execute correctly', line, re.I):
            what = step or 'неизвестный шаг'
            if re.search(r'\b(?:initcpios?|mkinitcpio|initramfs|boot[ -]?loader|grub(?:-mkconfig|-install)?|'
                         r'systemd-boot|bootctl|dracut)\b', what, re.I):
                boot = True
            if re.search(r'\b(?:kernel modules|modules of the kernel)\b', what, re.I):
                modules = True
                if what == 'Loading new kernel modules':
                    what = 'загрузка новых модулей ядра (Loading new kernel modules)'
            if what not in steps:
                steps.append(what)
    if not steps:
        return False, ''
    details = 'Не завершились шаги настройки: ' + '; '.join(steps) + '.'
    if boot:
        # Не утверждаем, что отменили: engine сообщает об этом только после успешного возврата.
        return True, 'Образ загрузки не собрался. ' + details
    if modules:
        details += ' Перезагрузи компьютер, затем проверь, всё ли работает.'
    else:
        details += ' Проверь, всё ли работает.'
    return False, details


def ignored():
    result = sh('pacman-conf', 'IgnorePkg')
    if not result.ok:
        raise TropoError('Не удалось проверить IgnorePkg. Проверь pacman.conf.')
    return result.out.split()


@dataclass(frozen=True)
class Plan:
    count: int
    download: int
    unpacked: float
    delta: float
    since: float
    skip: list[str]

    @property
    def keyring(self):
        return time.time() - self.since >= MONTH and not self.held('archlinux-keyring')

    def held(self, package):
        return any(fnmatchcase(package, pattern) for pattern in self.skip)

    def describe(self):
        disk = 'освободится' if self.delta < 0 else 'займёт ещё'
        text = (f'Пакетов: {self.count}. Скачать примерно {self.download / 1e6:.0f} МБ вместе с обновлением системы, '
                f'на диске {disk} около {abs(self.delta) / 1e6:.0f} МБ.')
        if self.skip:
            text += ' Пропущу по IgnorePkg: ' + ', '.join(self.skip) + '.'
        if self.keyring:
            text += ' Сначала обновлю ключи Arch.'
        return text

    def check(self, packages=(), clean=False):
        for name in packages:
            if self.held(name):
                raise TropoError(f'Пакет {name} отложен в IgnorePkg. Установку Steam не начал.')
        check(self.download + self.unpacked, clean)


def files():
    from . import pacnew

    return {p for p in ETC.rglob('*.pacnew') if p.parent != base.ETC or p.stem not in pacnew.FILES}


def modules():
    return (MODULES / os.uname().release / 'kernel').is_dir()


def changes(before, had_modules):
    notes = []
    if had_modules and not modules():
        notes.append('Ядро обновилось, старые модули удалены. Перезагрузи компьютер, иначе новая флешка может не открыться.')
    if new := sorted(files() - before):
        notes.append(f'Новых .pacnew: {len(new)}. Сравни вручную:\n' + '\n'.join(map(str, new)))
    return '\n'.join(notes)


def boot_id():
    return (PROC / 'sys/kernel/random/boot_id').read_text().strip()


def say(text):
    """Рабочего стола ещё нет: пишем прямо на экран и в журнал."""
    print(text)
    with suppress(OSError):
        SCREEN.write_text(f'\n\n  {text}\n\n')


def after_boot():
    from . import engine, snap

    if num := snap.came_back():
        try:
            engine.come_back(num)
        except (TropoError, OSError) as error:
            say(f'Вернуть систему сам не смог: {error}')
            sh('systemctl', 'start', '--no-block', 'graphical.target')      # дальше человек, ему нужен рабочий стол
            return
        say('Питание пропало посреди обновления. Система снова такая, какой была до него. Перезагружаюсь.')
        time.sleep(5)
        sh('systemctl', 'reboot')
        return
    if snap.booted():
        return                  # человек зашёл в снимок: возвращать файлы некуда, а судить надо обычную систему
    try:
        engine.recover_boot()
    except TropoError as error:
        print(error)            # метка остаётся: повторим при следующей загрузке, а tropo скажет, что не закончено
    if not mark().exists():
        return
    sh('systemctl', 'is-system-running', '--wait', timeout=300)      # служба может упасть и через минуту после входа
    review()


def latest():
    from . import journal

    return next(iter(journal.upgrades(latest_done=True)), None)


def review():
    """Сравнить систему с той, что была до последнего обновления. Пока хуже, повторяем при загрузке и в обходе:
    ложная тревога уйдёт сама."""
    from . import health, journal

    row = latest()
    if row is None or row['warning'] == '':
        mark().unlink(missing_ok=True)
        return
    if row['boot'] == boot_id():
        return
    after = health.probe()
    if not after.network and any((adapter / 'device').exists() for adapter in NET.glob('*')):
        # Сетевая карта на месте, просто нет связи: ноутбук унесли от своего Wi-Fi.
        after = replace(after, network=True, dns=True, failed=after.failed - {WAITS})
    bad = health.worse(health.restore(row['baseline']), after)
    journal.checked(row['id'], 'После обновления стало хуже: ' + ', '.join(bad) + '.' if bad else '')
    if not bad:
        mark().unlink(missing_ok=True)


def warning():
    row = latest()
    return dict(text=row['warning'], snapshot=row['pre']) if row and row['warning'] else None
