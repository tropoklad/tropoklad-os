. /run/test/lib.sh
say "--- рабочий стол"
sh_ok "установка запомнила ответы" 'grep -q "mode = \"auto\"" /etc/tropo/agent.toml && [[ $(readlink /etc/localtime) == */Asia/Yekaterinburg ]] && [[ $(cat /etc/hostname) == tropoklad ]]'
wait_for 90 'systemctl is-active plasmalogin' ; ok "экран входа работает" systemctl is-active plasmalogin
shot login 25
say "type tropa-1\\"
if wait_for 90 'pgrep -u kolya plasmashell'; then say "ок    вход в Plasma"; else bad=1; say "FAIL  вход в Plasma"; fi
shot desktop 40
sh_ok "открылось знакомство" 'pgrep -u kolya -f window/welcome.qml'
sh_ok "ярлык первого входа ждёт, пока «Знакомство» не закроют" 'test -e /home/kolya/.config/autostart/tropo-first-login.desktop'
sh_ok "обои наши" 'grep -rq Tropoklad /home/kolya/.config/plasma-org.kde.plasma.desktop-appletsrc'
sh_ok "цвета наши" 'grep -qs "^ColorScheme=Tropoklad" /home/kolya/.config/{kdedefaults/,}kdeglobals'   # тема хранит своё в kdedefaults
desk=$(runuser -u kolya -- env HOME=/home/kolya LANG=ru_RU.UTF-8 xdg-user-dir DESKTOP)
sh_ok "ярлыки на рабочем столе: $desk" "test -e '$desk/tropo.desktop' && test -e '$desk/tropo-catalog.desktop' && ! test -e '$desk/tropo-guides.desktop'"
way=$(cd /run/user/1000 && find . -maxdepth 1 -name "wayland-?" -printf "%f\n" | head -1)
as_kolya() { runuser -u kolya -- env HOME=/home/kolya LANG=ru_RU.UTF-8 XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=$way \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus XDG_CURRENT_DESKTOP=KDE KDE_SESSION_VERSION=6 "$@"; }
as_kolya timeout 30 /usr/lib/tropo/window welcome
sh_ok "второе «Знакомство» не открывается" '[[ $(pgrep -c -u kolya -f window/welcome.qml) == 1 ]]'
say "type ^"; sleep 5
sh_ok "закрытое «Знакомство» больше не придёт" \
    '! pgrep -u kolya -f window/welcome.qml && ! test -e /home/kolya/.config/autostart/tropo-first-login.desktop'
pkill -u kolya -f window/welcome.qml
# «Знакомство» из автозапуска это служба. Закрылась служба, и всё, что она открыла, systemd убивает.
as_kolya systemd-run --user --quiet --wait /usr/lib/tropo/window open main --first; sleep 5
sh_ok "окно «Тропо» переживает «Знакомство»" "pgrep -u kolya -f window/main.qml"
unit=$(sed 's#.*/##' "/proc/$(pgrep -u kolya -f window/main.qml | head -1)/cgroup")
kind=$(as_kolya systemctl --user show "$unit" -p ExitType)
sh_ok "разговор переживает окно «Тропо»" "[[ '$kind' == ExitType=cgroup ]]"
pkill -u kolya -f window/main.qml; sleep 2; shot ikony 2
as_kolya kioclient exec "$desk/tropo-catalog.desktop" >/dev/null 2>&1 &
if wait_for 60 'pgrep -u kolya firefox'; then say "ок    ярлык НейроКаталог открывает браузер"; else bad=1; say "FAIL  ярлык НейроКаталог"; fi
shot catalog 35
sh_ok "упавших служб нет" '[[ -z $(systemctl --failed --no-legend) ]]'
free -m; df -h /
finish
