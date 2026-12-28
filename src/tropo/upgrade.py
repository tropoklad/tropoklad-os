"""Подготовка полного обновления Arch и сообщения для человека."""

import os
import re
import shutil
import stat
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


_HOOK_HEADER = re.compile(r'\(\s*(\d+)\s*/\s*(\d+)\s*\)\s+(.+)')
_HOOK_ERROR = re.compile(r'^(?:error:\s*)?(?:command failed to execute correctly|command terminated by signal \d+|'
                         r'unable to run hook\b)', re.I)
_BOOT_HOOK = re.compile(r'\b(?:initcpios?|mkinitcpio|initramfs|boot[ -]?loader|grub(?:-mkconfig|-install)?|'
                        r'systemd-boot|bootctl|dracut)\b', re.I)
_DKMS_HOOK = re.compile(r'\bdkms\b', re.I)
_DKMS_INSTALL = '70-dkms-install.hook'  # имя из пакета dkms Arch, а не произвольное описание шага
_DKMS_COMPONENT = r'[A-Za-z0-9][A-Za-z0-9_.+~-]*'
_DKMS_PAIR = rf'({_DKMS_COMPONENT})/({_DKMS_COMPONENT})'
_DKMS_COMMAND = re.compile(rf'^==> dkms install --no-depmod {_DKMS_PAIR} -k ({_DKMS_COMPONENT})$')
_DKMS_EXIT = re.compile(rf"^==> WARNING: `dkms install --no-depmod {_DKMS_PAIR} -k ({_DKMS_COMPONENT})' exited ([1-9]\d*)$")
_DKMS_MISSING = re.compile(rf'^==> ERROR: Missing ({_DKMS_COMPONENT}) kernel (?:headers|modules tree) for module {_DKMS_PAIR}\.$')
_DKMS_DEPENDENCY = re.compile(rf'^==> ERROR: Missing dependencies to install module {_DKMS_PAIR}'
                              rf' for kernel ({_DKMS_COMPONENT})\.$')
_DKMS_STATUS = re.compile(rf'^{_DKMS_PAIR}, ({_DKMS_COMPONENT}), ({_DKMS_COMPONENT}): installed(?: \(Original modules exist\))?$')
_MODULE_HOOK = re.compile(r'\b(?:kernel modules|modules of the kernel|depmod)\b', re.I)
_LOG_RECORD = re.compile(r'^\[[^\]\n]+\] \[(PACMAN|ALPM|ALPM-SCRIPTLET)\] (.*)$')
_LOG_HOOK = re.compile(r"running '([^'\n]+\.hook)'\.\.\.$")


def _hook_line(text):
    # Терминальная раскраска не участвует в сопоставлении журнала и вывода.
    text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', text)
    return ''.join(char for char in text if char.isprintable() or char == '\t').strip()


def hook_log_start(args):
    """Запомнить конец именно того журнала pacman, который он будет писать."""
    config = ('--config', args[args.index('--config') + 1]) if '--config' in args else ()
    result = sh('pacman-conf', *config, 'LogFile', errors=False)
    if not result.ok or not result.out.strip().startswith('/') or '\n' in result.out.strip():
        return None
    path = Path(result.out.strip())
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            return None
        return path, (info.st_dev, info.st_ino), info.st_size
    except FileNotFoundError:
        return path, None, 0
    except OSError:
        return None


def hook_log_end(start):
    """Только добавленные записи, не прежние обновления и не другой файл после ротации."""
    if start is None:
        return ''
    path, inode, offset = start
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as file:
            info = os.fstat(file.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size < offset
                    or (inode is not None and inode != (info.st_dev, info.st_ino))):
                return ''
            file.seek(offset)
            data = file.read(8 * 1024 * 1024 + 1)
        return data.decode(errors='replace') if len(data) <= 8 * 1024 * 1024 else ''
    except OSError:
        return ''


def _hook_records(log):
    """libalpm записывает имя hook от [ALPM], а вывод его процесса от [ALPM-SCRIPTLET]."""
    groups = {'pre': [], 'post': []}
    phase, commands, active = 'pre', 0, None
    for raw in log.split('\n'):
        if not (record := _LOG_RECORD.fullmatch(raw)):
            continue
        actor, line = record.groups()
        if actor == 'PACMAN' and line.startswith('Running '):
            commands += 1
        if actor == 'ALPM':
            if line == 'transaction started':
                phase, active = 'transaction', None
            elif line == 'transaction completed':
                phase, active = 'post', None
            elif phase in groups and (match := _LOG_HOOK.fullmatch(line)):
                active = (match[1], [])
                groups[phase].append(active)
        elif actor == 'ALPM-SCRIPTLET' and active is not None:
            # subprocess в base.sh преобразует CRLF и одиночный CR в LF, а libalpm
            # сохраняет CR в одной записи. Сопоставляем именно те же строки в том же порядке.
            active[1].extend(_hook_line(part) for part in line.removesuffix('\r').split('\r'))
    return groups if commands == 1 else None


def _failed_hooks(output, log):
    """Сверить упорядоченные строки с журналом; None означает, что источник не подтверждён.

    pacman callback.c печатает настоящую строку номера шага перед scriptlet_info и flush stdout.
    libalpm util.c пишет каждую строку дочернего процесса в ALPM-SCRIPTLET до callback;
    ALPM running ... из hook.c записывается перед началом шага. Ошибка выхода идёт отдельно (stderr).
    Поэтому после настоящего заголовка сначала потребляем все строки ребёнка, даже если они
    выглядят как заголовок или ошибка pacman. Только потом ищем ошибку самого pacman.
    """
    if (groups := _hook_records(log)) is None:
        return None
    lines = [_hook_line(line) for line in output.replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    cursor = 0
    failed = []
    accounted = 0
    markers = tuple(f':: Running {phase}-transaction hooks...' for phase in ('pre', 'post'))
    seen_markers = 0
    for phase, hooks in groups.items():
        if not hooks:
            continue
        marker = f':: Running {"pre" if phase == "pre" else "post"}-transaction hooks...'
        try:
            cursor = lines.index(marker, cursor) + 1
            seen_markers += 1
        except ValueError:
            return None
        for position, (name, scriptlet) in enumerate(hooks, 1):
            # Сверяем номер и число шагов с упорядоченным журналом, а не с текстом крючка.
            if cursor >= len(lines) or not (header := _HOOK_HEADER.fullmatch(lines[cursor])):
                return None
            if (int(header[1]), int(header[2])) != (position, len(hooks)):
                return None
            title = header[3].removesuffix('...').strip()
            cursor += 1
            if lines[cursor:cursor + len(scriptlet)] != scriptlet:
                return None
            cursor += len(scriptlet)
            accounted += sum(bool(_HOOK_ERROR.match(line)) for line in scriptlet)
            seen_markers += sum(line in markers for line in scriptlet)
            errors = []
            # После scriptlet остаются только сообщения самого pacman до следующего заголовка.
            while cursor < len(lines) and not _HOOK_HEADER.fullmatch(lines[cursor]):
                if lines[cursor].startswith(':: '):
                    break
                if _HOOK_ERROR.match(lines[cursor]):
                    errors.append(lines[cursor])
                    accounted += 1
                cursor += 1
            # Даже когда настоящий hook DKMS возвращает 0, вывод и итог сборки надо проверить.
            if errors or name == _DKMS_INSTALL:
                failed.append((name, title, scriptlet, errors))
    # Нет записей о hook, но сообщение есть: не доверять номеру из терминала.
    if accounted != sum(bool(_HOOK_ERROR.match(line)) for line in lines) or seen_markers != sum(
            line in markers for line in lines):
        return None
    return failed


def _dkms_attempts(scriptlet):
    """Пары модуль/версия/ядро, которые Arch hook действительно пытался установить.

    hook.sh из dkms 3.5.2 намеренно возвращает 0, печатает команду, её код и
    ошибки отсутствия заголовков/дерева/зависимостей. Не читаем вывод других hook.
    """
    pairs, errors = [], {}
    for line in scriptlet:
        pair = None
        if match := _DKMS_COMMAND.fullmatch(line):
            pair = match.groups()
        elif match := _DKMS_EXIT.fullmatch(line):
            pair = match.groups()[:3]
            errors[pair] = 'не собрался'
        elif match := _DKMS_MISSING.fullmatch(line):
            kernel, module, version = match.groups()
            pair = (module, version, kernel)
            errors[pair] = 'нет заголовков' if 'kernel headers' in line else 'нет каталога модулей'
        elif match := _DKMS_DEPENDENCY.fullmatch(line):
            pair = match.groups()
            errors[pair] = 'нет зависимости'
        if pair and pair not in pairs:
            pairs.append(pair)
    return pairs, errors


def _dkms_problems(scriptlet, verify):
    pairs, errors = _dkms_attempts(scriptlet)
    if verify and pairs:
        # Только чтение, один вызов на весь hook. Проверяем installed, не просто built/added.
        # Не строим команды из вывода программы и не требуем сборки исключённых BUILD_EXCLUSIVE_KERNEL.
        try:
            status = sh('dkms', 'status', timeout=30, errors=False)
        except OSError:
            status = None
        installed = set()
        if status and status.ok:
            installed = {m.groups()[:3] for line in status.out.splitlines()
                         if (m := _DKMS_STATUS.fullmatch(_hook_line(line))) and m[4] == os.uname().machine}
        for pair in pairs:
            if pair not in installed and pair not in errors:
                errors[pair] = 'установка не подтвердилась'
    return errors


def _dkms_message(module, kernel, reason):
    text = f'Драйвер {module} не готов для ядра {kernel}: {reason}.'
    if reason == 'нет заголовков':
        with suppress(OSError, UnicodeError):
            package = (MODULES / kernel / 'pkgbase').read_text().strip()
            if package in ('linux', 'linux-lts', 'linux-zen', 'linux-hardened'):
                return f'{text} Выполни sudo pacman -S {package}-headers.'
        return f'{text} Сначала поставь заголовки для этого ядра. Проверь через dkms status.'
    return f'{text} Чтобы отменить последнее изменение, выполни sudo tropo undo.'


def _dkms_messages(scriptlet, problems):
    # Исходные строки остаются в журнале pacman. Для прочих hook бывает только команда и код ошибки.
    if problems:
        return [_dkms_message(f'{m}/{v}', k, reason) for (m, v, k), reason in problems.items()]
    text = '\n'.join(scriptlet)
    reason = 'установка не подтвердилась'
    if 'Could not find module source directory' in text:
        reason = 'нет исходников'
    elif 'Bad return status for module build' in text:
        reason = 'не собрался'
    pairs, _ = _dkms_attempts(scriptlet)
    if pairs:
        return [_dkms_message(f'{m}/{v}', k, reason) for m, v, k in pairs]
    module = re.search(r'(?:dkms\s+install\s+(?:--[\w-]+\s+)*|/var/lib/dkms/)([\w.+-]+)[/ ]', text)
    kernel = re.search(r'(?:\s-k\s+|\bkernel(?: version)?[: ]\s*)([0-9][\w.+-]*)', text, re.I)
    return [_dkms_message(module[1] if module else '(имя неизвестно)', kernel[1] if kernel else '(версия неизвестна)', reason)]


@dataclass(frozen=True)
class HookReport:
    fatal: bool
    warning: str = ''
    reboot_safe: bool = True


def hook_failures(output, log='', *, verify_dkms=False):
    """Код pacman 0 не значит, что каждый шаг настройки прошёл."""
    if (failed := _failed_hooks(output, log)) is None:
        if any(_HOOK_ERROR.match(_hook_line(line)) for line in output.splitlines()):
            return HookReport(True, 'Не удалось определить, какой шаг настройки отказал: журнал pacman не совпал с выводом. '
                                    'Не перезагружай компьютер: безопасный результат обновления не подтверждён.', False)
        # При несверенном DKMS-выводе не называем его доказанной ошибкой конкретного модуля,
        # но и не советуем загрузить ядро с неподтверждённым драйвером.
        groups = _hook_records(log)
        if ((groups and any(name == _DKMS_INSTALL for name, _ in groups['post']))
                or any(_DKMS_EXIT.fullmatch(_hook_line(line)) or _DKMS_MISSING.fullmatch(_hook_line(line))
                       or _DKMS_DEPENDENCY.fullmatch(_hook_line(line)) for line in output.splitlines())):
            return HookReport(False, 'Не удалось сверить шаги DKMS с журналом pacman. Не перезагружай компьютер: '
                              'проверь драйверы командой dkms status.', False)
        return HookReport(False, 'Не удалось сверить шаги настройки с журналом pacman. Проверь, всё ли работает.')
    if not failed:
        return HookReport(False)
    steps, reasons, drivers = [], [], []
    boot, modules = False, False
    for name, title, scriptlet, errors in failed:
        problems = _dkms_problems(scriptlet, verify_dkms) if name == _DKMS_INSTALL else {}
        if not errors and not problems:
            continue
        identity = f'{name} {title}'
        critical = bool(_BOOT_HOOK.search(identity))
        boot |= critical
        modules |= bool(_MODULE_HOOK.search(identity))
        if _DKMS_HOOK.search(identity):
            drivers.extend(_dkms_messages(scriptlet, problems))
            continue
        steps.append(title or name)
        if critical:
            count = len(reasons)
            for line in scriptlet:
                if re.search(r'\b(?:error|failed|not found|cannot)\b', line, re.I) and line[:240] not in reasons:
                    reasons.append(line[:240])
            if len(reasons) == count:
                reasons.extend(errors[:1])
    if not steps and not drivers:
        return HookReport(False)
    details = 'Не завершились шаги настройки: ' + '; '.join(dict.fromkeys(steps)) + '.' if steps else ''
    if reasons:
        details += ' Причина: ' + '; '.join(reasons[:3])
        if not details.endswith(('.', '!', '?')):
            details += '.'
    if drivers:
        details = ' '.join(dict.fromkeys(drivers)) + ' Не перезагружай компьютер.' + (' ' + details if details else '')
    if boot:
        return HookReport(True, 'Образ загрузки не собрался. ' + details
                          + ' Проверь указанный модуль или настройку загрузки вручную: Тропо сам не правит '
                          'загрузочные настройки. '
                          'Повтори обновление после исправления.', False)
    if drivers:
        return HookReport(False, details, False)
    if modules:
        details += ' Перезагрузи компьютер, затем проверь, всё ли работает.'
    else:
        details += ' Проверь, всё ли работает.'
    return HookReport(False, details)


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


def changes(before, had_modules, *, reboot_safe=True):
    notes = []
    if had_modules and not modules():
        notes.append('Ядро обновилось, старые модули удалены. ' + (
            'Перезагрузи компьютер, иначе новая флешка может не открыться.' if reboot_safe else
            'Не перезагружай компьютер, пока не проверишь обновление или не отменишь его.'))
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
