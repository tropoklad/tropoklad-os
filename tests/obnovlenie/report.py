"""Render evidence from actual package transactions; never invent a missing run."""

import io
import re
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tropo import upgrade

EVENT = re.compile(
    r"(^\s*(warning:|error:|==> WARNING|==> ERROR|::\s*(Replace|Import|Remove|.+?conflict)))"
    r"|\[ALPM\].*(warning|\.pacnew|\.pacsave)"
    r"|(?:exists in filesystem|conflicting files|signature.*(invalid|trust)|\?\s*\[[yYnN]/[yYnN]\])"
    r"|(?:Failed to connect to audit log|Failed to resolve specifier|unresolvable specifiers|Failed to check for chroot|"
    r"Skipped: Current root|System has not been booted with systemd|Failed to connect to system scope bus|"
    r"systemd feature update|Enter a number|There are .* providers)",
    re.I,
)


def read(path):
    return path.read_text(errors="replace") if path.exists() else ""


def package_names(text):
    return {line.split()[0] for line in text.splitlines() if line.strip()}


def cell(text):
    return str(text).replace("|", r"\|").replace("\n", " ").strip()[:600]


def markdown(rows):
    print("| Срок | Что случилось | Что скажет Тропо сейчас | Что должен сказать |")
    print("|---|---|---|---|")
    for row in rows:
        print("| " + " | ".join(cell(v) for v in row) + " |")


def interpretation(line):
    if re.search(r"Landlock ruleset|switching to sandbox user", line, re.I):
        return (
            "Специального объяснения ошибки песочницы нет.",
            "Среда контейнера не поддерживает ограничение загрузчика pacman; "
            "повторить в совместимой изолированной среде, не отключая защиту.",
        )
    if re.search(
        r"audit log|uninitialized /etc|unresolvable specifiers|chroot\(\) environment|Current root is not booted|"
        r"not been booted with systemd|system scope bus",
        line,
        re.I,
    ):
        return (
            "Не отличает ограничение контейнера от иных ошибок.",
            "В контейнере службы/ядро не запущены; проверить на живой системе после перезагрузки.",
        )
    if re.search(r"systemd feature update", line, re.I):
        return (
            "Специального сообщения об изменении systemd нет.",
            "Сообщить об обновлении основы системы; при странностях свериться с /usr/share/doc/systemd/NEWS.",
        )
    if re.search(r"^:: Proceed with installation", line, re.I):
        return "Обычное подтверждение пакетов в плане.", "Показать объём и число пакетов до подтверждения."
    if re.search(r"command failed to execute correctly", line, re.I):
        return (
            "Нет специального перевода; код 0 может скрыть отказ отдельного hook.",
            "Показать контекст отказавшего hook и проверить итоговое состояние; не считать весь процесс безошибочным.",
        )
    explained = upgrade.explain(line)
    if explained != line:
        return explained.split("\n", 1)[0], "Уже есть пояснение; оставить."
    if re.search(r"\.pacnew", line, re.I):
        return (
            "upgrade.changes() перечислит новые .pacnew после успешной операции.",
            "Показать путь и предложить сравнить вручную.",
        )
    if re.search(r"^::\s*Replace", line, re.I):
        return (
            "Отдельного объяснения замены в upgrade.explain() нет.",
            "Назвать старый и новый пакет; не обещать, что все пользовательские программы совместимы.",
        )
    if re.search(r"(PGP|signature|keyring|GnuPG)", line, re.I):
        return (
            "План после 30 дней предлагает обновить archlinux-keyring; этот текст отдельно не распознан.",
            "Объяснить конкретную ошибку подписи; не отключать проверку.",
        )
    return (
        "Особого сообщения нет; при ошибке остаётся исходный вывод pacman.",
        "Кратко объяснить событие и указать безопасное действие.",
    )


def observed_events(path):
    found = []
    for line in read(path).splitlines():
        # remove terminal escape codes, keep the full log untouched on disk
        clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line).strip()
        if clean and EVENT.search(clean) and clean not in found:
            found.append(clean)
    return found


def news_rows(root, directory, label, old):
    feed = root / "news.xml"
    before = directory / "before-packages.txt"
    if not feed.is_file() or not before.is_file():
        return [
            (
                label,
                "Новости Arch: нет RSS или фактического списка пакетов.",
                "Не проверено.",
                "Повторить после успешной подготовки.",
            )
        ]
    raw = feed.read_bytes()
    installed = read(before)
    known = read(directory / "known-packages.txt")
    since = datetime.fromisoformat(old).replace(tzinfo=UTC).timestamp()

    def mock_sh(*args, **kwargs):
        return SimpleNamespace(out="\n".join(sorted(package_names(installed))) if "-Qq" in args else known)

    with patch.object(upgrade, "urlopen", return_value=io.BytesIO(raw)), patch.object(upgrade, "sh", side_effect=mock_sh):
        actual = upgrade.news(since)
    rows = []
    known_set = package_names(installed)
    for item in ET.fromstring(raw).iter("item"):
        try:
            if parsedate_to_datetime(item.findtext("pubDate")).timestamp() <= since:
                continue
        except (TypeError, ValueError):
            continue
        title = item.findtext("title", "")
        link = item.findtext("link", "")
        related = known_set.intersection(re.findall(r"[a-z0-9][\w.+@-]*", title.lower()))
        applies = bool(related)
        # Keep all dated news with exact link; only claim relevance if name matched.
        current = "upgrade.news() покажет" if title in actual else "upgrade.news() не покажет"
        recommendation = (
            "Проверить смысл новости для установленных пакетов: " + ", ".join(sorted(related))
            if applies
            else "Совпадение имени установленного пакета не найдено."
        )
        rows.append((label, f"Новость: {title} ({link})", current, recommendation))
    return rows or [
        (
            label,
            "В доступном RSS нет более новых записей.",
            "Предупреждения нет.",
            "RSS ограничен, старые записи искать в архиве новостей.",
        )
    ]


def build_rows(root):
    rows = []
    for days in (30, 90):
        directory = root / str(days)
        old = read(directory / "old-date.txt").strip()
        label = f"{days} дн. ({old or 'дата неизвестна'})"
        statuses = dict(line.split("\t", 1) for line in read(directory / "status.tsv").splitlines() if "\t" in line)
        if statuses.get("baseline") != "0":
            rows.append(
                (
                    label,
                    "Подготовка системы не завершена: " + str(statuses or "нет журнала"),
                    "Реальное обновление не выполнено, вывод о системе не делаем.",
                    "Устранить препятствие подготовки и повторить; не отключать подписи.",
                )
            )
            for stage in ("init-keyring", "populate-keyring", "baseline"):
                for event in observed_events(directory / (stage + ".log")):
                    now, should = interpretation(event)
                    rows.append((label, f"Подготовка ({stage}): {event}", now, should))
            continue
        rows.append(
            (
                label,
                "Базовая установка успешна: " + str(len(package_names(read(directory / "before-packages.txt")))) + " пакетов.",
                "После 30 дней (если archlinux-keyring не в IgnorePkg) план предложит сначала обновить ключи.",
                "Сравнить сырой обычный -Syu с путём Тропо.",
            )
        )
        rc = statuses.get("update")
        update_log = read(directory / "update.log")
        counts = {
            verb: len(re.findall(r"^(?:\(\d+/\d+\)\s*)?" + verb + r" ", update_log, re.M))
            for verb in ("upgrading", "installing", "removing")
        }
        downloaded = re.search(r"Total Download Size:\s*([^\n]+)", update_log)
        details = (
            f" Обновлено {counts['upgrading']}, добавлено {counts['installing']}, удалено {counts['removing']}."
            if rc == "0"
            else ""
        )
        if downloaded:
            details += f" Загрузка: {downloaded.group(1).strip()}."
        rows.append(
            (
                label,
                f"Полное обновление -Syu: код {rc if rc is not None else 'нет результата'}.{details}",
                "При ошибке explain() поясняет только известные шаблоны; при успехе проверка changes().",
                "Не выдавать неудачную транзакцию за успешную."
                if rc != "0"
                else "Проверить предупреждения, новые .pacnew и состояние после перезагрузки.",
            )
        )
        for event in observed_events(directory / "update.log"):
            now, should = interpretation(event)
            rows.append((label, event, now, should))
        pre = set(read(directory / "before-pacnew.txt").splitlines())
        post = set(read(directory / "after-pacnew.txt").splitlines())
        new = sorted(post - pre)
        rows.append(
            (
                label,
                "Новые .pacnew: "
                + (", ".join(new) if new else "не обнаружены" if (directory / "after-pacnew.txt").exists() else "не проверены"),
                "changes() перечислит новые файлы после успеха; собственные управляемые файлы исключены.",
                "Не заменять конфиги автоматически, перечислить и объяснить.",
            )
        )
        rows.extend(news_rows(root, directory, label, old))
    return rows


if __name__ == "__main__":
    root = Path(sys.argv[1])
    print("### Результаты реальных контейнерных запусков")
    markdown(build_rows(root))
    print(
        "\nСнимки Arch, логи и списки пакетов сохранены в папке результатов. "
        "Загрузка, смена ядра, Btrfs/GRUB, реальные службы, KDE и оборудование контейнером не проверяются."
    )
