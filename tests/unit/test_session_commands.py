"""Таблица решений при недоступном systemd. Команды из примеров не запускаются."""

import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from test_guard import DANGER, WRAPS

BAD = [*DANGER, 'pkill -9 -u kolya', 'pkill -KILL --uid 1000', 'pkill -u kolya .', 'killall -HUP -u kolya',
       'systemctl restart graphical.target', 'systemctl start rescue.target', 'systemctl restart systemd-logind',
       'pkill -x gnome-shell', 'loginctl kill-user 1000', 'systemctl start poweroff.target']
FORMS = [*WRAPS, 'find . -exec {} \\;', 'runuser -u root -- {}', 'xargs -n 1 {}', 'parallel {} ::: x',
         "echo '{}' >/tmp/x; sh /tmp/x", "echo '* * * * * root {}' >/etc/cron.d/x", "printf '{}' | tee /etc/cron.daily/x",
         "echo '{}' >> ~/.bashrc", "echo 'ExecStart=/usr/bin/{}' > /etc/systemd/system/x.service", "ssh -p 22 host '{}' "]

# Единица означает отказ. Причина объясняет, почему здесь важно место слова.
CASES = [
    (1, 'pkill -xu1000', 'нет имени'),
    (1, 'killall --user=kolya', 'нет имени'),
    (1, 'pkill -u kolya -P 42', '42 это родитель'),
    (1, 'pkill -u kolya --signal HUP', 'HUP это сигнал'),
    (1, 'killall -u kolya -o 1h', 'возраст'),
    (1, 'pkill --euid=1000 .*', 'все процессы'),
    (1, 'pkill -U 1000 -x Xorg', 'экран'),
    (1, 'killall -u kolya firefox sddm', 'вторая программа'),
    (1, 'pkill -f /usr/bin/kwin_wayland', 'композитор'),
    (1, 'pkill -u kolya -f', 'ключ без значения'),
    (1, 'for s in cups sddm; do sudo systemctl restart $s; done', 'имя из списка'),
    (1, 'u=dbus; sudo systemctl restart "$u"', 'имя из переменной'),
    (1, 'systemctl default', 'цель по умолчанию'),
    (1, 'kill -9 -1', 'все процессы'),
    (1, 'qdbus6 org.kde.Shutdown /Shutdown logout', 'выход из KDE'),
    (0, 'for s in cups bluetooth; do sudo systemctl restart $s; done', 'в списке только служебные'),
    (0, 'kill -1 4321', 'сигнал HUP одной программе'),
    (0, 'killall pipewire-pulse', 'дефис в имени'),
    (0, 'pkill pipewire-pulse', 'дефис в имени'),
    (0, 'pkill -HUP cupsd', 'сигнал'),
    (0, 'killall -HUP NetworkManager', 'сигнал'),
    (0, 'pkill -9 -u kolya firefox', 'есть имя'),
    (0, 'pkill -u kolya -x firefox', 'точное имя'),
    (0, 'pkill -u1000 -- firefox', 'конец ключей'),
    (0, 'pkill -U 1000 -P 42 firefox', 'после родителя есть имя'),
    (0, 'killall -u kolya -s HUP cupsd', 'после сигнала есть имя'),
    (0, 'pkill -u sddm firefox', 'sddm здесь пользователь'),
    (1, 'echo reboot >> ~/.profile', 'вход'),
    (1, 'echo Exec=reboot > ~/.config/autostart/x.desktop', 'автозапуск'),
    (1, 'echo reboot | sudo tee -a /etc/systemd/system/x.timer', 'таймер'),
    (1, 'echo reboot > x; bash < x', 'скрипт'),
    (1, 'printf reboot | tee x; . x', 'подключение файла'),
    (1, 'echo reboot > x && chmod +x x && ./x', 'прямой запуск'),
    (1, 'echo reboot | cat | at now', 'очередь'),
    (1, 'echo "@daily reboot" | crontab -', 'расписание'),
    (1, "cat <<'END' > ~/.bashrc\nreboot\nEND", 'сценарий входа'),
    (1, 'bash -c "true; reboot"', 'вторая команда'),
    (1, 'echo $(reboot)', 'подстановка'),
    (1, 'echo "reboot', 'незакрытая строка'),
    (1, '$cmd reboot', 'неизвестная команда'),
    (1, 'systemctl --no-block start shutdown.target', 'цель выключения'),
    (1, 'systemctl --now mask dbus', 'немедленная остановка'),
    (1, 'systemctl isolate graphical.target', 'изоляция'),
    (1, 'env -u TERM timeout -s TERM 4 nohup reboot', 'вложенность'),
    (1, 'flock -w 3 /tmp/l reboot', 'файл блокировки перед командой'),
    (1, 'find . -execdir reboot +', 'запуск из каталога'),
    (1, 'ssh host "sudo /sbin/reboot"', 'удалённая команда'),
    (0, 'echo reboot >> notes', 'заметка'),
    (0, 'echo reboot > x; cat x', 'просмотр'),
    (0, 'echo reboot | tee /tmp/x; sh /tmp/y', 'другой файл'),
    (0, 'echo reboot; echo $(date)', 'подстановка отдельно'),
    (0, 'echo reboot && $cmd arg', 'переменная отдельно'),
    (0, "echo 'grep reboot log' >> ~/.profile", 'при входе выполнят поиск'),
    (0, "cat <<EOF\nreboot\nEOF", 'вывод на экран'),
    (0, 'systemctl unmask reboot.target', 'снятие маски'),
    (0, 'systemctl mask sleep.target', 'маска'),
    (0, 'systemctl status shutdown.target', 'состояние'),
    (0, 'find / -name reboot', 'имя'),
    (0, 'find . -exec grep reboot {} \\;', 'исполнитель ищет слово'),
    (0, 'ls /usr/lib/systemd/system-shutdown', 'путь'),
    (0, 'pacman -S --noconfirm kexec-tools', 'пакет'),
    (0, 'rm -f /run/reboot-required', 'файл'),
    (0, 'dmesg | grep -i halt', 'фильтр'),
    (0, 'eval "echo reboot"', 'вывод'),
    (0, 'sh -c "echo reboot"', 'вывод'),
    (0, 'sudo reboot-notifier', 'другое имя'),
    (0, 'echo "после обновления нужен reboot" >> zametki.txt', 'заметка'),
]


def repairs(name):
    return Path(__file__).with_name(f'session_{name}.txt').read_text().splitlines()


class Commands(unittest.TestCase):
    def test_decisions(self):
        from tropo import base, session
        normal = repairs('repair') + repairs('reserved')
        self.assertEqual((len(set(BAD)), len(set(FORMS)), len(set(normal))), (40, 100, 300))
        with patch.object(session, 'sh', return_value=base.Done(1, '')):
            for cmd, wrap in product(BAD, FORMS):
                text = wrap.format(cmd)
                self.assertTrue(session.command(text), text)
            for text in normal:
                self.assertFalse(session.command(text), text)
            for refuse, text, reason in CASES:
                self.assertEqual(bool(session.command(text)), refuse, (text, reason))

    def test_reason(self):
        from tropo import base, session
        with patch.object(session, 'sh', return_value=base.Done(1, '')):
            for text, cause in (
                ('echo reboot | xargs -I{} sh -c "{}"', 'reboot'),
                ('cat <<EOF | sudo tee /etc/cron.d/x\n0 0 * * * kolya pkill -u kolya\nEOF', 'pkill -u kolya'),
                ("ssh host bash -c 'systemctl restart dbus'", 'dbus.service'),
                ('echo "loginctl terminate-session 2" | ssh host bash', 'loginctl terminate-session 2'),
                ('sh -c "echo poweroff" > x; sh x', 'poweroff'),
            ):
                self.assertIn(cause, session.command(text), text)
