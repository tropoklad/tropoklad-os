#!/usr/bin/python3 -I
"""Unprivileged installation wizard. All changes go through the validated offline installer."""

import json
import os
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

STYLE = b"""
* { font:14px 'Noto Sans'; color:#def9ed; }
window,viewport,scrolledwindow {background:#081b16;}
#brand {color:#81f3bb;font-size:12px;font-weight:bold;letter-spacing:2px;}
#step {font-size:23px;font-weight:bold;letter-spacing:-0.6px;}
#caption {font-size:12px;color:#a6c5b9;}
#sub {font-weight:600;}
#value {color:#83f0bc;font-weight:bold;}
#notice {color:#ffc99f;font-size:13px;}
#warning {background:#452d26;border-radius:8px;padding:12px;color:#ffceab;}
#panel {background:#0d2820;border-radius:9px;padding:13px;}
#parts {font:12px 'JetBrainsMono Nerd Font';color:#b4d2c4;}
button, entry, spinbutton, menu {background:#102e24;border:1px solid #295444;border-radius:7px;box-shadow:none;padding:6px 12px;}
combobox button {padding:8px 11px;}
button:hover,menuitem:hover {background:#163c30;}
button#primary {background:#78ecb8;border:none;padding:10px 24px;}
button#primary label {color:#072117;font-weight:bold;}
button#primary:disabled {background:#325545;}
button#primary:disabled label {color:#91ae9e;}
entry:focus {border-color:#79ebba;}
menuitem {padding:6px 12px;}
scale trough {background:#245042;}
scale highlight,progressbar progress {background:#6ce4b0;}
scale slider {background:#b4fddd;border:none;box-shadow:none;}
progressbar trough {background:#194334;border-radius:4px;}
progressbar trough,progressbar progress {min-height:8px;}
"""


def label(text, name="", lines=72):
    w = Gtk.Label(label=text, xalign=0)
    w.set_max_width_chars(lines)
    w.set_line_wrap(True)
    w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if name:
        w.set_name(name)
    return w


def box(vertical=True, gap=9):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=gap)


def add(b, w, flex=False):
    b.pack_start(w, flex, flex, 0)
    return w


def button(text, action, name=""):
    w = Gtk.Button.new_with_label(text)
    w.connect("clicked", lambda *_: action())
    if name:
        w.set_name(name)
    return w


def send(**req):
    print(json.dumps(req, ensure_ascii=False), flush=True)


class Wizard:
    def __init__(self):
        if not os.getuid():
            raise RuntimeError("The installer UI must be unprivileged.")
        css = Gtk.CssProvider()
        css.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 800)
        self.w = Gtk.Window(title="Установка Тропоклад OS")
        self.w.set_default_size(920, 580)
        self.w.connect("delete-event", self.close)
        self.w.connect("destroy", lambda *_: Gtk.main_quit())
        root = box(True, 10)
        root.set_border_width(20)
        self.w.add(root)
        row = add(root, box(False, 8))
        self.brand = add(row, label("Т Р О П О К Л А Д    /    PC", "brand"), True)
        self.step = add(row, label("", "caption"))
        self.heading = add(root, label("Проверяю диски…", "step"))
        self.scroll = add(root, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_propagate_natural_height(False)
        self.scroll.set_min_content_height(100)
        self.body = box(True, 10)
        self.scroll.add(self.body)
        self.notice = add(root, label("", "notice", 82))
        self.notice.set_width_chars(55)
        self.bottom = add(root, box(False, 10))
        self.loading = self.locked = False
        self.view = {}
        self.page = 0
        self.w.show_all()
        threading.Thread(target=self.worker, daemon=True).start()

    def close(self, *_):
        if self.locked:
            return True
        send(op="quit")
        return False

    def worker(self):
        for line in sys.stdin:
            try:
                GLib.idle_add(self.receive, json.loads(line))
            except ValueError:
                break
        GLib.idle_add(self.closed)

    def closed(self):
        if self.w.get_visible():
            self.locked = False
            self.notice.set_text("Установщик завершил работу. Подробности в терминале.")

    def receive(self, msg):
        if "view" in msg:
            self.view = msg["view"]
            self.brand.set_text(
                "Т Р О П О К Л А Д    /    "
                + self.view["edition"].upper()
                + ("    •    UEFI" if self.view["uefi"] else "    •    BIOS")
            )
            self.start()
        elif "plan" in msg:
            self.preview(msg)
        elif "error" in msg:
            self.notice.set_text(msg["error"])
            self.next.set_sensitive(True)
        elif "start" in msg:
            self.locked = True
            self.reset(3, "Идёт установка")
            self.progress = add(self.body, Gtk.ProgressBar())
            self.current = add(self.body, label("Начинаю…", "sub"))
            add(self.body, label("Не выключайте компьютер и не извлекайте флешку. Журнал доступен в терминале.", "caption"))
            self.w.show_all()
            GLib.timeout_add(200, self.pulse)
        elif "progress" in msg:
            self.current.set_text(msg["progress"])
        elif "done" in msg or "failed" in msg:
            self.locked = False
            self.reset(3, "Система установлена" if msg.get("done") else "Установка остановлена")
            if msg.get("done"):
                add(
                    self.body,
                    label(
                        "После выключения извлеките флешку. Выберите Tropoklad OS в UEFI и войдите как tropo.",
                        "sub",
                    ),
                )
            else:
                add(self.body, label(msg["failed"] + "\nПроверьте журнал в терминале.", "warning"))
            add(self.bottom, button("Закрыть", self.w.close, "primary"))
            self.w.show_all()
        return False

    def pulse(self):
        if self.locked:
            self.progress.pulse()
        return self.locked

    def reset(self, page, heading):
        for c in (self.body, self.bottom):
            for w in c.get_children():
                w.destroy()
        self.page = page
        self.heading.set_text(heading)
        self.step.set_text(f"{page}   /   3")
        self.notice.set_text("")
        self.scroll.get_vadjustment().set_value(0)

    def start(self):
        self.reset(1, "Где установить систему?")
        self.loading = True
        row = add(self.body, box(False))
        add(row, label("Диск", "sub"), True)
        add(row, button("Обновить список", lambda: send(op="refresh")))
        self.disk = add(self.body, Gtk.ComboBoxText())
        self.devices = [d for d in self.view["disks"] if not d["reason"]]
        for d in self.devices:
            self.disk.append(d["device"], d["title"])
        self.disk.set_active(0)
        self.disk.connect("changed", lambda *_: self.populate())
        self.parts = add(self.body, label("", "parts", 87))
        self.map = add(self.body, Gtk.DrawingArea())
        self.map.connect("draw", self.draw_map)
        self.map.set_tooltip_text("Синим показаны существующие разделы, зелёным — свободное место.")
        self.map.set_size_request(-1, 15)
        self.mode = add(self.body, Gtk.ComboBoxText())
        for k, v in [
            ("alongside", "Установить рядом · только неразмеченное место"),
        ]:
            self.mode.append(k, v)
        self.mode.set_active(0)
        self.mode.connect("changed", lambda *_: self.populate())
        self.selection = add(self.body, box(True, 7))
        self.esp = self.combo("Загрузчик EFI", self.selection)
        self.area = self.combo("Участок диска", self.selection)
        self.esp.connect("changed", lambda *_: self.update_size())
        self.area.connect("changed", lambda *_: self.update_size())
        self.dim = add(self.selection, box(False))
        add(self.dim, label("Размер системы в ГиБ", "sub"))
        self.scale = add(self.dim, Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1), True)
        self.scale.set_draw_value(False)
        self.size = add(self.dim, Gtk.SpinButton.new_with_range(1, 100, 1))
        self.size.set_numeric(True)
        self.scale.set_adjustment(self.size.get_adjustment())
        self.size.connect("value-changed", lambda *_: self.size_note())
        self.hint = add(self.selection, label("", "value"))
        add(self.bottom, button("Выйти", self.w.close))
        note = add(self.bottom, label("Запись начнётся только после подтверждения.", "caption"), True)
        note.set_line_wrap(False)
        self.next = add(self.bottom, button("Проверить план  →", self.plan, "primary"))
        self.w.show_all()
        self.loading = False
        self.populate()

    def combo(self, title, parent):
        line = add(parent, box(False))
        name = add(line, label(title, "sub"))
        name.set_size_request(146, -1)
        return add(line, Gtk.ComboBoxText(), True)

    def populate(self):
        if self.loading:
            return
        self.next.set_sensitive(False)
        self.selection.hide()
        if not self.devices:
            self.parts.set_text("\n".join(d["title"] for d in self.view["disks"]))
            self.notice.set_text("Нет доступного диска от 20 ГиБ. Занятые или отключённые устройства недоступны.")
            self.mode.set_sensitive(False)
            return
        self.device = self.devices[self.disk.get_active()]
        self.parts.set_text(
            ("\n".join(self.device["parts"]) or "Пустой диск")
            + ("\nСиний  •  разделы       Зелёный  •  свободное место" if self.device.get("map") else "")
        )
        self.method = self.mode.get_active_id()
        self.conf = self.device["methods"][self.method]
        self.render_map()
        if self.conf.get("reason"):
            self.notice.set_text(self.conf["reason"])
            return
        self.notice.set_text("Сохраните копию данных и ключ восстановления BitLocker на другом носителе.")
        self.loading = True
        self.esp.remove_all()
        self.area.remove_all()
        for i, (_path, name) in enumerate(self.conf["efi"]):
            self.esp.append(str(i), name)
        for area in self.conf["areas"]:
            self.area.append(area["id"], area["name"])
        self.esp.set_active(0)
        self.area.set_active(0)
        self.selection.show_all()
        self.loading = False
        self.update_size()

    def render_map(self):
        self.map.queue_draw()

    def draw_map(self, widget, cr):
        if not hasattr(self, "device"):
            return False
        segments = self.device.get("map", [])
        width = widget.get_allocated_width()
        end = 0.0
        for index, part in enumerate(segments):
            start = round(end)
            end += part["fraction"] * width
            stop = round(end) if index + 1 < len(segments) else width
            rgb = bytes.fromhex(part["color"][1:])
            cr.set_source_rgb(*(v / 255.0 for v in rgb))
            cr.rectangle(start, 0, max(1, stop - start - 2), 14)
            cr.fill()
        return False

    def update_size(self):
        if self.loading:
            return
        area = self.conf["areas"][self.area.get_active()]
        esp = self.conf["efi"][self.esp.get_active()][0]
        self.max = area["limit"] if esp else area["own"]
        minimum = self.view["min"]
        self.next.set_sensitive(self.max >= minimum)
        self.size.set_range(minimum, max(minimum, self.max))
        self.size.set_value(min(64, self.max))
        self.dim.set_sensitive(self.max > minimum)
        self.size_note()

    def size_note(self):
        remaining = self.max - self.size.get_value_as_int()
        self.hint.set_text(
            f"В выбранной области останется {remaining} ГиБ неразмеченного места."
            if remaining >= 0
            else "Не хватает места для системы и EFI."
        )

    def plan(self):
        self.next.set_sensitive(False)
        send(
            op="plan",
            disk=self.device["device"],
            tag=self.device["tag"],
            mode=self.method,
            esp=self.conf["efi"][self.esp.get_active()][0],
            area=self.area.get_active_id(),
            gib=self.size.get_value_as_int(),
        )

    def preview(self, msg):
        self.reset(2, "Проверьте изменения")
        panel = add(self.body, box(True, 4))
        panel.set_name("panel")
        for text in msg["plan"]:
            add(panel, label(text, "parts" if not text.startswith("ВНИМАНИЕ") else "warning", 84))
        add(self.body, label("Пароль пользователя tropo для входа в систему", "sub"))
        row = add(self.body, box(False))

        def secret(hint):
            field = add(row, Gtk.Entry(), True)
            field.set_visibility(False)
            field.set_max_length(96)
            field.set_placeholder_text(hint)
            field.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            return field

        self.password = secret("От 12 символов")
        self.repeat = secret("Повторите пароль")
        self.wifi = add(self.body, Gtk.CheckButton.new_with_label("Перенести настройки сети, включая пароли Wi-Fi"))
        self.guard = msg["confirmation"]
        add(self.body, label("Для записи введите   " + self.guard, "value"))
        self.answer = add(self.body, Gtk.Entry())
        self.answer.set_placeholder_text("Подтверждение на английской раскладке")
        self.answer.connect("changed", lambda w: self.next.set_sensitive(w.get_text() == self.guard))
        add(self.bottom, button("←  Назад", self.start))
        add(self.bottom, box(), True)
        self.next = add(self.bottom, button("Установить систему", self.apply, "primary"))
        self.next.set_sensitive(False)
        self.w.show_all()
        self.wifi.set_visible(self.view["network"])
        self.password.grab_focus()

    def apply(self):
        if self.password.get_text() != self.repeat.get_text():
            self.notice.set_text("Пароли не совпадают.")
            return
        if self.answer.get_text() != self.guard:
            return
        self.next.set_sensitive(False)
        send(op="apply", confirmation=self.answer.get_text(), password=self.password.get_text(), network=self.wifi.get_active())
        self.password.set_text("")
        self.repeat.set_text("")


if __name__ == "__main__":
    wizard = Wizard()
    Gtk.main()
