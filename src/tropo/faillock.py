"""Подсказка человеку перед запросом пароля. Не проверяет права доступа и не меняет PAM."""

from __future__ import annotations

import calendar
import json
import os
import pwd
import re
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Policy:
    deny: int = 3
    fail_interval: int = 900
    unlock_time: int = 600


@dataclass(frozen=True)
class LockState:
    """Число актуальных ошибок; locked_until — первая секунда, когда срок блокировки уже прошёл, либо None."""

    failures: int
    deny: int
    unlock_time: int
    locked_until: int | None


PAM_DIRS = (Path('/etc/pam.d'), Path('/usr/lib/pam.d'))
CONF = Path('/etc/security/faillock.conf')
PASSWD = Path('/etc/passwd')
TALLY = Path('/run/faillock')
FAILLOCK = '/usr/bin/faillock'
LIMIT = 64 * 1024
# Штатный Arch pambase 20260616-1. Незнакомы PAM-стек или аргументы модуля — не делаем выводов о блокировке.
POLKIT_AUTH = ('auth include system-auth',)
SYSTEM_AUTH = (
    'auth required pam_faillock.so preauth',
    '-auth [success=2 default=ignore] pam_systemd_home.so',
    'auth [success=1 default=bad] pam_unix.so try_first_pass nullok',
    'auth [default=die] pam_faillock.so authfail',
    'auth optional pam_permit.so',
    'auth required pam_env.so',
    'auth required pam_faillock.so authsucc',
)


def _lines(text: str):
    for raw in text.splitlines():
        if line := raw.partition('#')[0].strip():
            yield line


def _read(path: Path) -> str:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError('not a root-owned configuration')
    with path.open(encoding='utf-8') as file:
        text = file.read(LIMIT + 1)
    if len(text) > LIMIT:
        raise ValueError('configuration too large')
    return text


def _auth(name: str) -> tuple[str, ...]:
    for directory in PAM_DIRS:
        try:
            text = _read(directory / name)
        except FileNotFoundError:
            continue
        return tuple(' '.join(line.split()) for line in _lines(text) if line.split()[0] in ('auth', '-auth'))
    raise FileNotFoundError(name)


def parse_policy(text: str) -> Policy | None:
    values: dict[str, int] = {}
    for line in _lines(text):
        if line.partition('=')[0].strip() == 'dir' and line.partition('=')[2].strip() == str(TALLY):
            continue
        match = re.fullmatch(r'(deny|fail_interval|unlock_time)\s*=\s*([0-9]{1,9})', line)
        if not match or match[1] in values:
            return None
        value = int(match[2])
        if not 0 < value <= (65535 if match[1] == 'deny' else 604800):
            return None
        values[match[1]] = value
    return Policy(**values)


def parse_tally(text: str, user: str) -> list[int] | None:
    lines = text.splitlines()
    if len(lines) < 2 or lines[0] != f'{user}:' or lines[1].split() != ['When', 'Type', 'Source', 'Valid']:
        return None
    times = []
    if len(lines) > 1026:
        return None
    for line in lines[2:]:
        row = re.fullmatch(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+(?:SVC|TTY|RHOST)\s+.*?\s+([VI])\s*', line)
        if not row:
            return None
        try:
            stamp = calendar.timegm(datetime.strptime(row[1], '%Y-%m-%d %H:%M:%S').timetuple())
        except (ValueError, OverflowError):
            return None
        if row[2] == 'V':
            times.append(stamp)
    return times


def calculate(times: list[int], policy: Policy, now: int) -> LockState | None:
    if any(t < 0 or t > now for t in times):
        return None
    failures, until = 0, None
    if times:
        latest = max(times)
        # Как в pam_faillock 1.7.4 check_tally: сначала считаются записи в окне относительно последней.
        locked_count = sum(latest - t < policy.fail_interval for t in times)
        if locked_count >= policy.deny:
            # В последнюю секунду срока PAM всё ещё отказывает. После срока прежняя серия не считается.
            if now <= latest + policy.unlock_time:
                failures, until = locked_count, latest + policy.unlock_time + 1
        else:
            # Для следующей ошибки старые записи уже могут выпасть из окна write_tally.
            failures = sum(now - t < policy.fail_interval for t in times)
    return LockState(failures, policy.deny, policy.unlock_time, until)


def state() -> LockState | None:
    """Состояние только собственного обычного пользователя; None — не знаем. Один вызов faillock, без --reset."""
    try:
        uid = os.getuid()
        if uid == 0 or uid != os.geteuid():
            return None
        user = pwd.getpwuid(uid).pw_name
        if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', user) is None:
            return None
        if not any(len(parts) == 7 and parts[0] == user and parts[2] == str(uid)
                   for parts in (line.split(':') for line in _read(PASSWD).splitlines())):
            return None  # не предполагаем, как работает централизованная учётная запись
        if _auth('polkit-1') != POLKIT_AUTH or _auth('system-auth') != SYSTEM_AUTH:
            return None
        policy = parse_policy(_read(CONF))
        if policy is None:
            return None
        directory = TALLY.lstat()
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != 0 or directory.st_mode & 0o022:
            return None
        try:
            info = (TALLY / user).lstat()
        except FileNotFoundError:
            # Утилита даже при чтении может создать отсутствующий файл. Не зовём её без необходимости.
            return calculate([], policy, int(time.time()))
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_gid != 0
                or stat.S_IMODE(info.st_mode) != 0o660):
            return None
        out = subprocess.run([FAILLOCK, '--user', user], env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'},
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1, check=False)
        if out.returncode != 0 or out.stderr or len(out.stdout) > LIMIT:
            return None
        times = parse_tally(out.stdout, user)
        return None if times is None else calculate(times, policy, int(time.time()))
    except (OSError, KeyError, ValueError, UnicodeError, subprocess.SubprocessError):
        return None


def _quantity(n: int, words: tuple[str, str, str]) -> str:
    return f'{n} {words[0 if n % 10 == 1 and n % 100 != 11 else 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2]}'


def _duration(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    return ' '.join(filter(None, (_quantity(minutes, ('минуту', 'минуты', 'минут')) if minutes else '',
                                 _quantity(rest, ('секунду', 'секунды', 'секунд')) if rest else '')))


def warning(status: LockState | None, *, after=False) -> str:
    if status is None:
        return ''
    if status.locked_until is not None:
        # Округление вверх: не предлагаем пробовать до истечения срока. Показываем местное время.
        until = datetime.fromtimestamp((status.locked_until + 59) // 60 * 60)
        clock = until.strftime('%H:%M' if until.date() == datetime.now().date() else '%d.%m %H:%M')
        n = status.failures
        single = n % 10 == 1 and n % 100 != 11
        few = 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14
        count = 'три' if n == 3 else str(n)
        phrase = (f'была {count} отмена или ошибка' if single else
                  f'было {count} отмены или ошибки' if few else f'было {count} отмен или ошибок')
        return (f'Пароль закрыт до {clock}: {phrase}. Даже верный сейчас не подойдёт. '
                'Подожди и не блокируй экран: он откроется тем же паролем.')
    if not after and status.failures == status.deny - 1:
        return ('Осталась одна попытка. Ещё одна отмена или ошибка, и пароль закроется на '
                f'{_duration(status.unlock_time)}.')
    return ''


def main() -> None:
    # Запускается обычным пользователем из window, без CLI/без прав. JSON никогда не содержит пароль или имя.
    if len(sys.argv) not in (2, 3) or sys.argv[1] not in ('before', 'after'):
        return
    after = sys.argv[1] == 'after'
    if not after and (len(sys.argv) != 3 or not re.fullmatch(r'[0-9]+-[0-9]+', sys.argv[2])):
        return
    if text := warning(state(), after=after):
        print(json.dumps({'auth_locked': text} if after else {'auth_warning': text, 'auth_token': sys.argv[2]},
                         ensure_ascii=False))


if __name__ == '__main__':
    main()
