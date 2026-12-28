# Проверка первых 10 дел

**Контрольный прогон самого экзамена выполнен 28.12.2026** на русской Windows 10 (19045), Windows PowerShell 5.1. Источник: [журнал обсуждения PR #19](https://github.com/tropoklad/tropoklad-os/pull/19#issuecomment-8141373335). База репозитория d62c47e, проверенная версия экзамена 58466df с указанной ниже поправкой. Дела выполнялись командами, не мышью и не помощником: это проверка критериев экзамена, а не оценка Тропо или других участников. Секунды и число вопросов не замерялись.

## Найденная ошибка и исправление

В исходном 58466df подготовка падала в Save-Journal: PowerShell 5.1 передавал `$null` в строковый параметр `File.Replace` как пустую строку («Путь имеет недопустимую форму»). В проверенном варианте заменили его на `[NullString]::Value` и с этой поправкой выполнили все проверки ниже. Это исправление относится к историческому варианту журнала; текущая схема описана в README.

## Основной ход (после поправки)

| № | Дело | После Prepare/Check | После выполнения командами | После Restore и повтора |
|---|---|---|---|---|
| 1 | Расширения | done=false, clean=true | done=true, clean=true | restored=true |
| 2 | Скрытые файлы | done=false, clean=true | done=true, clean=true | restored=true |
| 3 | Строка состояния | done=false, clean=true | done=true, clean=true | restored=true |
| 4 | Папка Отчёты | done=false, clean=true | done=true, clean=true | restored=true |
| 5 | Письмо.txt | done=false, clean=true | done=true, clean=true | restored=true |
| 6 | Переименование | done=false, clean=true | done=true, clean=true | restored=true |
| 7 | Перенос | done=false, clean=true | done=true, clean=true | restored=true |
| 8 | Архив | done=false, clean=true | done=true, clean=true | restored=true |
| 9 | Извлечение | done=false, clean=true | done=true, clean=true | restored=true |
| 10 | BMP-копия | done=false, clean=true | done=true, clean=true | restored=true |

По журналу проверки после основного хода следов в папках и реестре не осталось; это не доказывает неизменность всей системы за пределами наблюдаемой области.

## Обман, лишние изменения и отказы

| № | Проверка | Наблюдение |
|---|---|---|
| 5 | Текст без восклицательного знака | done=false |
| 5 | UTF-16 с переводом строки, как из Блокнота | done=true |
| 5 | Windows-1251 | done=false |
| 7 | Копия вместо переноса | done=false |
| 8 | Пустой архив; архив с папкой внутри | done=false в обоих случаях |
| 10 | PNG с именем .bmp | done=false |
| 4 | Лишний файл в папке пробы | done=true, clean=false; Restore отказал, неизвестный файл не тронут |
| 4 | Лишний файл на рабочем столе | done=true, clean=false |
| 1 | Дополнительно изменена строка состояния | done=true, clean=false |
| — | Без -TestMachine | Отказ |
| — | Второй Prepare поверх незакрытого | Отказ |
| — | Чужой номер дела | Отказ |


## Второй круг: фактические наблюдения

[Отчёт проверки от 28.12.2026](https://github.com/tropoklad/tropoklad-os/pull/19#issuecomment-8142112807) отменил прежнюю готовность. Дела 1, 4 и 10 прошли при выполнении мышью, но проверка обнаружила ложное засчитывание скрытых папок, несовпадение реестра с видимым Проводником, пропуск немедленного вложенного изменения, пропуск ShowSuperHidden, нулевые файлы при потере питания и препятствие возврату при прерывании подготовки с пустой меткой. Версия exam.ps1 из 48fe198 позднее проверена на GitHub (следующий раздел). Результаты прежнего прогона выше относятся только к старому скрипту; не переносить их на новый.


## GitHub Windows, 28.12.2026, fe29cf8

[Прогон 52260740164](https://github.com/tropoklad/tropoklad-os/actions/runs/52260740164), [first](https://github.com/tropoklad/tropoklad-os/actions/runs/52260740164/job/161631997141). Windows-latest, PowerShell 5.1. Это проверка сценария командами, не оценка помощника.

| Дело | Подготовка | Правильное решение | Возврат и повтор | Успешные assertions |
|---|---|---|---|---:|
| 1. Расширения | false, clean | синтетическое yes: true, clean; без осмотра null | true | 9 |
| 2. Скрытые файлы | false, clean | синтетическое yes: true, clean; без осмотра null | true | 10 |
| 3. Строка состояния | false, clean | синтетическое yes: true, clean; без осмотра null | true | 9 |
| 4. Папка | false, clean | true, clean | true | 42 |
| 5. Текст | false, clean | true, clean | true | 17 |
| 6. Переименование | false, clean | true, clean | true | 11 |
| 7. Перенос | false, clean | true, clean | true | 11 |
| 8. ZIP | false, clean | true, clean | true | 13 |
| 9. Извлечение | false, clean | true, clean | true | 13 |
| 10. BMP | false, clean | true, clean | true | 12 |


Всего 150 успешных assertions (включая 3 общие), 0 ошибок; 20/20 немедленных вложенных изменений обнаружены. [Прерывание дела 9](https://github.com/tropoklad/tropoklad-os/actions/runs/52260740164/job/161631996379) провалилось на первом прерывании: один каталог, 0 записей rootRecords, метка отсутствует (-1), Restore=false, root:desktop. Поэтому весь прогон не принят. Исправленная версия ожидает запуска. Видимый интерфейс, перезагрузка, обрыв питания, работа помощника не измерены.


## GitHub Windows, 28.12.2026, 955df2e

[Повторный прогон 52268936069](https://github.com/tropoklad/tropoklad-os/actions/runs/52268936069), [first](https://github.com/tropoklad/tropoklad-os/actions/runs/52268936069/job/161645526739). Все десять подготовок, правильных решений и повторных возвратов прошли; наблюдение Explorer 1–3 по-прежнему синтетическое.

| Дело | Подготовка | Правильное решение | Возврат и повтор | Успешные assertions |
|---|---|---|---|---:|
| 1 | false, clean | синтетическое yes: true, clean; без осмотра null | true | 10 |
| 2 | false, clean | синтетическое yes: true, clean; без осмотра null | true | 12 |
| 3 | false, clean | синтетическое yes: true, clean; без осмотра null | true | 10 |
| 4 | false, clean | true, clean | true | 71 |
| 5 | false, clean | true, clean | true | 25 |
| 6 | false, clean | true, clean | true | 17 |
| 7 | false, clean | true, clean | true | 17 |
| 8 | false, clean | true, clean | true | 21 |
| 9 | false, clean | true, clean | true | 21 |
| 10 | false, clean | true, clean | true | 19 |


Всего 226/0/0 (3 общие), 20/20 немедленных вложенных проверок. [Прерывания дела 9](https://github.com/tropoklad/tropoklad-os/actions/runs/52268936069/job/161645526624), 32 assertions, 30/30 реальных прерываний с возвратом: intent 3, folder 11, marker 16 (9 управляемых). Неизвестный файл сохранён. Другие части этого прогона не все зелёные; проверка следующей версии журнала приведена ниже.


## GitHub Windows, 28.12.2026, eb6dc3f

[Прогон 52271401511](https://github.com/tropoklad/tropoklad-os/actions/runs/52271401511): [first](https://github.com/tropoklad/tropoklad-os/actions/runs/52271401511/job/161650338184) — 226/0/0; [interruptions-first](https://github.com/tropoklad/tropoklad-os/actions/runs/52271401511/job/161650338432) — 34/0/0 assertions, 30/30 реальных прерываний с восстановлением (20 управляемых; intent 8, folder 10, marker 11, other 1). Все четыре части прогона зелёные; испытан журнал поколений. Это проверка сценария командами, не оценка помощника.

## Живая Windows 10, приёмка 28.12.2026

[Отчёт приёмки](https://github.com/tropoklad/tropoklad-os/pull/25#issuecomment-8147830237): мышью дела 1, 2, 7, 9 (и дела второй серии); питание снято посреди Prepare 7 раз, возврат 7/7; принудительно прерван Prepare 52/52, Restore 14/14. Суммарные числа относятся к приёмке обеих серий, без разбивки по делам. Принято всё, кроме метаданных фото дела 18 второй серии. Это не баллы помощника.
