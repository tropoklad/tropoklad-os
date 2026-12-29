# Сверка справки Windows: первые 40 статей

Дата сверки: 28.12.2026. Исходник: `windows/terminal/malysh/spravka.json` из `1280374b3346406d2cfb0150e208159b1bd47d33` (blob `7d40f942c62589c248a25e57ed15ea3d5f2ca37b`). Приоритет — потеря файлов, доступ к учётной записи, безопасность и обновления. Проверены 40 из 160 статей; остальные не оценивались.

Метод: сопоставлены ответы и вопросы с официальными страницами Microsoft, включая отдельные разделы для Windows 10 и 11. Для общих рекомендаций и веб-сервиса это отдельно отмечено. Проверка документальная, не запуск на реальном Windows. Русские названия подтверждены по русской документации где возможно. Переводы документации местами неоднородны; английская версия подтверждает путь, но не буквальную русскую подпись. В частности, точные подписи сортировки, настройки контроля памяти и ссылки забытого пароля в разных сборках не подтверждены на экране; в заменах использованы описания вместо догадок. Для меню Проводника (включая ZIP) точное написание отдельных русских подписей также не проверялось на экране. Условия выпуска, сборки и доступности функций остаются в силе.

Итог: верно — 26; неточно — 14; неверно — 0; не нашла подтверждения — 0. «Неточно» означает, что основное действие поддержано, но путь, подпись, условия или предупреждение требуют уточнения; это не результат выполнения. Итог по статье учитывает обе применимые версии. Короткие замены ниже не внесены в справочник.

| Статья (id) | Windows 10 | Windows 11 | Итог | Официальный источник |
|---|---|---|---|---|
| `cut` | Ctrl+X / Ctrl+V подтверждены. | Те же сочетания подтверждены. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/keyboard-shortcuts-in-windows) |
| `undo` | Ctrl+Z для отмены подтверждено; зависит от программы. | То же. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/keyboard-shortcuts-in-windows) |
| `replace` | Ctrl+H открывает замену в Word; ответ оговаривает наличие функции. | То же; это не универсальная команда для всех редакторов. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/keyboard-shortcuts-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/word/basic-tasks-in-word) |
| `filecopy` | Ctrl+C / Ctrl+V для выбранных объектов Проводника. | Те же действия в Проводнике. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/use-a-screen-reader-to-explore-and-navigate-file-explorer-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/fileexplorer/file-explorer-in-windows) |
| `usbto` | Копирование через Проводник на подключённый внешний накопитель. | То же; нужны свободное место и доступ к диску. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/use-a-screen-reader-to-explore-and-navigate-file-explorer-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/free-up-drive-space-in-windows) |
| `usbfrom` | Копирование из подключённого накопителя в выбранную папку. | То же. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/use-a-screen-reader-to-explore-and-navigate-file-explorer-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/free-up-drive-space-in-windows) |
| `move` | Вырезать и вставить — подтверждённый способ переноса. | Команды также доступны через панель/контекстное меню. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/use-a-screen-reader-to-explore-and-navigate-file-explorer-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/fileexplorer/file-explorer-in-windows) |
| `hidden` | Верный раздел, но не указаны выбор полного пункта и подтверждение. | Вид → Показать → Скрытые элементы соответствует документации. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/fileexplorer/file-explorer-in-windows); [Microsoft 2](https://support.microsoft.com/en-us/windows/experience/fileexplorer/file-explorer-in-windows) |
| `extension` | Пункт сокращён и нет подтверждения изменений. | Последовательность Вид → Показать → расширения подтверждена. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/fileexplorer/file-explorer-in-windows); [Microsoft 2](https://support.microsoft.com/en-us/windows/experience/fileexplorer/file-explorer-in-windows); [Microsoft 3](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/common-file-name-extensions-in-windows) |
| `unzip` | Контекстная команда распаковки ZIP и выбор папки подтверждены. | Та же команда; вид контекстного меню зависит от версии. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/zip-and-unzip-files); [Microsoft 2](https://support.microsoft.com/en-us/windows/experience/storage-filemanagement/zip-and-unzip-files) |
| `pack` | Создание ZIP через меню отправки подтверждено. | Классическое меню через дополнительные параметры подтверждено. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/zip-and-unzip-files); [Microsoft 2](https://support.microsoft.com/en-us/windows/experience/storage-filemanagement/zip-and-unzip-files) |
| `eject` | Значок извлечения в области уведомлений; при скрытом значке открыть скрытые значки. | То же; дождаться сообщения системы. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/hardware/safely-remove-hardware-in-windows) |
| `restore` | В корзине выбрать объект и восстановить на исходное место. | То же; только пока объект ещё в корзине. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/onedrive/restore-deleted-files-or-folders-in-onedrive) |
| `cloud` | Веб-корзина OneDrive: восстановление выбранного объекта, если он ещё там. | Тот же веб-сервис; версия Windows не меняет путь. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/onedrive/restore-deleted-files-or-folders-in-onedrive) |
| `previous` | Название команды неверно передано; не указан выбор даты и восстановление в другое место. | Те же недочёты; может потребоваться классическое меню. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/backup-recovery/backup-and-restore-with-file-history); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/fileexplorer/file-explorer-in-windows); [Microsoft 3](https://support.microsoft.com/ru-ru/windows/experience/backup-recovery/windows-file-recovery) |
| `free` | Этот компьютер показывает свободное место на диске. | То же. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/free-up-drive-space-in-windows) |
| `space` | Временные файлы — верный раздел; не оговорена потеря возможности отката при удалении прежней Windows. | Та же существенная оговорка; нельзя считать всё в списке безопасным для удаления. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/free-up-drive-space-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/performance-optimization/tips-to-improve-pc-performance-in-windows) |
| `large` | Сортировка по размеру подтверждена; нет направления, точное название подменю не подтверждено. | То же. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/free-up-drive-space-in-windows) |
| `temp` | Путь к очистке подтверждён, но удаление прежней Windows лишает отката; очистка корзины убирает восстанавливаемые файлы. | Те же риски. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/free-up-drive-space-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/performance-optimization/tips-to-improve-pc-performance-in-windows) |
| `sense` | Для настройки нужно открыть отдельную ссылку контроля памяти; следует объяснить постоянное удаление и вариант «Никогда». | Раздел подтверждён; то же уточнение о сроках и системном диске. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/experience/storage-filemanagement/manage-drive-space-with-storage-sense); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/performance-optimization/tips-to-improve-pc-performance-in-windows) |
| `remove` | Не назван промежуточный раздел «Приложения и возможности». | Не назван раздел «Установленные приложения». | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/apps/uninstall-or-remove-apps-and-programs-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/experience/performance-optimization/tips-to-improve-pc-performance-in-windows); [Microsoft 3](https://learn.microsoft.com/ru-ru/cli/azure/install-azure-cli-windows?view=azure-cli-latest) |
| `update` | Проверка обновлений подтверждена, но вопросы включают установку; ответ заканчивается до неё. | То же. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/deployment/updates-lifecycle/install-windows-updates) |
| `pause` | Пауза на доступный срок; варианты зависят от сборки. | Пауза и выбор длительности подтверждены. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/deployment/updates-lifecycle/pause-updates-in-windows) |
| `updates` | Просмотр журнала подтверждён. | Журнал обновлений подтверждён. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/deployment/updates-lifecycle/windows-update-faq) |
| `restart` | Планирование времени перезапуска при ожидающем обновлении подтверждено. | То же. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/deployment/updates-lifecycle/windows-update-faq) |
| `support` | Дата завершения обычной поддержки 14.10.2025 и возможность продолжать использовать ПК подтверждены; ESU/LTSC — отдельные условия. | Не применимо (windows=10). | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/deployment/updates-lifecycle/windows-10-support-has-ended-on-october-14-2025) |
| `forgot` | Восстановление Microsoft на экране входа подтверждено; название ссылки сокращено и нет варианта при её отсутствии. | То же; способ зависит от конфигурации входа. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/accounts-billing/security/change-or-reset-your-microsoft-account-password-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/accounts-billing/manage/reset-a-forgotten-microsoft-account-password) |
| `local` | Сброс через контрольные вопросы подтверждён; нет альтернативы, если вопросы не настроены. | То же. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/security/change-or-reset-your-local-account-password-in-windows) |
| `password` | Изменение известного пароля Microsoft через параметры входа подтверждено при наличии парольного входа. | То же; при беспарольной конфигурации пункт может отсутствовать. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accounts-billing/security/change-or-reset-your-microsoft-account-password-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/windows/security/change-or-reset-your-pin-in-windows); [Microsoft 3](https://support.microsoft.com/ru-ru/accounts-billing/security/sign-in-options-in-windows) |
| `knownpin` | Способ подтверждён, однако ссылка забытого пароля может быть недоступна; точная подпись в статье отличается от документации. | То же. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/accounts-billing/security/change-or-reset-your-microsoft-account-password-in-windows); [Microsoft 2](https://support.microsoft.com/ru-ru/accounts-billing/manage/reset-a-forgotten-microsoft-account-password); [Microsoft 3](https://support.microsoft.com/ru-ru/accounts-billing/security/sign-in-options-in-windows) |
| `dellayout` | Выбор языка, параметров и клавиатуры для удаления подтверждён. | Не обозначены дополнительные меню рядом с языком и клавиатурой. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/hardware/input-devices/manage-the-language-and-keyboard-input-layout-settings-in-windows) |
| `interface` | Выбор доступного языка интерфейса и повторный вход подтверждены. | То же; зависит от доступных языковых пакетов и редакции. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/hardware/input-devices/manage-the-language-and-keyboard-input-layout-settings-in-windows) |
| `lock` | Win+L подтверждено. | Win+L подтверждено. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/accessibility/windows/keyboard-shortcuts-in-windows) |
| `scan` | Быстрая проверка в разделе защиты от вирусов подтверждена, если активен Microsoft Defender. | То же. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/windows/security/threat-malware-protection/virus-and-threat-protection-in-the-windows-security-app) |
| `bank` | Независимо от версии ОС: при подозрительном звонке не выдавать коды и финансовые данные, звонить по проверенному номеру. | Та же рекомендация. | верно | [Microsoft 1](https://support.microsoft.com/en-au/authenticator/microsoft-authenticator-faqs); [Microsoft 2](https://support.microsoft.com/ru-ru/support/protect-yourself-from-online-scams-and-attacks) |
| `supportcall` | Независимо от версии ОС: не предоставлять доступ и не платить по неожиданному звонку от имени поддержки. | Та же рекомендация. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/support/protect-yourself-from-online-scams-and-attacks); [Microsoft 2](https://support.microsoft.com/ru-ru/office/protect-yourself-from-tech-support-scams) |
| `allowed` | Разрыв связи, удаление программы, смена паролей и полная проверка обоснованы; не отмечены обновление защиты и возможная необходимость восстановления ОС. | То же: одной проверки недостаточно для гарантии устранения последствий. | неточно | [Microsoft 1](https://support.microsoft.com/ru-ru/support/protect-yourself-from-online-scams-and-attacks); [Microsoft 2](https://support.microsoft.com/ru-ru/accounts-billing/manage/how-to-recover-a-hacked-or-compromised-microsoft-account) |
| `phishing` | Независимо от версии ОС: не открывать подозрительную ссылку, проверить через самостоятельно открытый официальный сайт. | Та же рекомендация. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/support/protect-yourself-from-online-scams-and-attacks) |
| `paid` | Независимо от версии ОС: связаться с банком, оспорить платёж и уточнить необходимость замены карты. | Та же рекомендация. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/support/protect-yourself-from-online-scams-and-attacks) |
| `leaked` | Независимо от версии ОС: сменить раскрытый и повторно использованные пароли; при подозрении на заражение использовать безопасное устройство. | Та же рекомендация. | верно | [Microsoft 1](https://support.microsoft.com/ru-ru/support/protect-yourself-from-online-scams-and-attacks); [Microsoft 2](https://support.microsoft.com/ru-ru/edge/protect-your-online-accounts-using-password-monitor); [Microsoft 3](https://support.microsoft.com/ru-ru/accounts-billing/manage/how-to-recover-a-hacked-or-compromised-microsoft-account) |

## Предлагаемые формулировки

### `hidden`

В Проводнике открой «Вид». В 11 выбери «Показать» → «Скрытые элементы». В 10 открой «Параметры» → «Вид», выбери «Показывать скрытые файлы, папки и диски» и нажми ОК. Защищённые системные файлы не меняй.

### `extension`

В Проводнике открой «Вид». В 11 выбери «Показать» → «Расширения имён файлов». В 10 открой «Параметры» → «Вид», сними флажок «Скрывать расширения для зарегистрированных типов файлов» и нажми ОК.

### `previous`

Если работала «История файлов», щёлкни исходную папку правой кнопкой и выбери «Восстановить предыдущие версии» (в 11 при необходимости через «Показать дополнительные параметры»). Выбери нужную дату, у «Восстановить» выбери «Восстановить в…» и укажи другую папку. Если копий нет, прекрати запись на исходный диск и смотри «Восстановление файлов Windows».

### `space`

В параметрах найди «Временные файлы». Оставь неотмеченными «Загрузки» и «Корзину», если не уверен, что содержимое не нужно. Если нужен откат Windows, не удаляй предыдущую установку. Отметь только знакомые ненужные временные файлы и нажми «Удалить файлы».

### `large`

Открой «Загрузки» или «Видео» в Проводнике. Включи подробный список и отсортируй файлы по размеру от большого к малому. Пока только посмотри их.

### `temp`

В параметрах найди «Временные файлы». Не отмечай «Загрузки» и «Корзину», пока не проверишь их содержимое. Не удаляй предыдущую установку Windows, если нужен откат. Отметь известные ненужные временные файлы и нажми «Удалить файлы».

### `sense`

В параметрах найди «Контроль памяти» и открой его настройки (в 10 — ссылку настройки или запуска). Выбери сроки для корзины и «Загрузок»; чтобы их не очищали автоматически, выбери «Никогда». Включи только после проверки. Эта очистка работает на системном диске.

### `remove`

В «Параметрах» открой «Приложения». В 10 выбери «Приложения и возможности», в 11 — «Установленные приложения». Выбери ненужную программу (в 11 — три точки рядом с ней) и «Удалить». Убедись, что её данные не нужны.

### `update`

Через «Пуск» найди «Центр обновления Windows». Нажми «Проверить наличие обновлений». Если доступны обновления, выбери их загрузку и установку. Сохрани работу до запрошенной перезагрузки.

### `forgot`

Если это учётная запись Microsoft, на экране входа выбери «Я не помню свой пароль» и пройди проверку. Если ссылки нет, с другого устройства открой официальный сброс пароля Microsoft. Для локальной записи нужен другой способ.

### `local`

После ошибочного пароля на экране входа нажми ОК → «Сбросить пароль». Ответь на свои контрольные вопросы и задай новый пароль. Если был создан диск сброса пароля, можно использовать его. Если способа нет, не сбрасывай Windows вслепую.

### `knownpin`

Если это учётная запись Microsoft, открой «Параметры» → «Учётные записи» → «Варианты входа». В разделе «Пароль» выбери изменение и ссылку для забытого пароля. Подтверди личность; если пункта нет, воспользуйся официальным сбросом пароля Microsoft.

### `dellayout`

В параметрах языка выбери нужный язык. В 10 открой его параметры, выбери лишнюю клавиатуру и «Удалить». В 11 открой меню с тремя точками рядом с языком, его параметры, затем меню с тремя точками рядом с клавиатурой и «Удалить». Сначала оставь или добавь раскладку, нужную для входа.

### `allowed`

Прерви связь. С другого безопасного устройства смени раскрытые пароли. Удали навязанную программу, обнови защиту и запусти полную проверку. После удалённого доступа может понадобиться сброс Windows: сперва сохрани нужные данные и обратись за помощью.

**Граница проверки:** это сверка текста, а не проверка фактических окон, доступности URI, результата действий или восстановления на устройстве пользователя. Изменений `spravka.json` и остальных 120 статей нет.
