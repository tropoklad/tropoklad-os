// Окно «Тропо»: путь системы. Каждый шаг это изменение, к любому можно вернуться.
// Тексты от нейросети и из журналов выводим только как простой текст.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as P5

Kirigami.ApplicationWindow {
    id: root

    readonly property string status: "tropo status --json"
    property var system: ({ failed: [], steps: [], model: "", loading: false, offer: "", mode: "ask", codex: "" })
    property bool ready: false
    property bool broken: false
    property string shown: ""
    readonly property alias busy: talk.busy
    readonly property alias live: talk.live
    readonly property alias question: talk.question
    readonly property alias result: talk.result
    property string wish: ""            // что попросил человек
    property string spoken: ""          // сказано голосом, но ещё не отправлено
    property int opened: -1             // раскрытый шаг
    readonly property bool sick: system.failed.length > 0
    property bool connecting: false     // открыта ли форма с ключом
    readonly property bool waiting: system.loading && !system.codex     // знакомые поломки чиним и без нейросети
    readonly property string offer: system.codex ? "" : system.offer ?? ""      // сколько качать. Сами не качаем, ждём кнопку

    function when(at: real): string {
        const d = new Date(at * 1000);
        const time = Qt.formatTime(d, "HH:mm");
        return d.toDateString() === new Date().toDateString() ? "сегодня в " + time : Qt.formatDate(d, "d MMMM") + " в " + time;
    }

    function start(args: var, text: string) {
        if (busy)
            return;
        note(text);
        talk.start(args, "");
    }

    function note(text: string) {
        wish = text;
        opened = -1;
        path.positionViewAtBeginning();
    }

    // Дело для Codex. Если его сервису нужен терминал, открываем терминал, а шаг появится на тропе сам.
    function strong(command: string, title: string, request: string) {
        if (busy)
            return;
        const payload = request ? JSON.stringify(request) : "";
        if (system.codex === "terminal") {
            talk.terminal([command], payload);
            return;
        }
        note(title);
        talk.start([command, "--lines"], payload);
    }

    function send() {
        const text = goal.text.trim();
        if (!text || busy)
            return;
        goal.clear();
        tune.checked = false;
        const normalized = text.toLowerCase().replace(/\s+/g, " ").replace(/[.!?]+$/, "");
        if (system.helpPattern && new RegExp("^" + system.helpPattern + "$").test(normalized)) {
            note(text);
            talk.live = [];
            talk.finish(system.guide, false);
            return;
        }
        strong("do", text, text);
    }

    // Сказанное голосом это обычная просьба. Занято или в поле уже что-то пишут: оставляем там, отправит человек.
    // Codex на каждый шаг не спрашивает, а расслышать можно и неверно: ему просьбу человек отправляет сам.
    function hear() {
        const text = spoken;
        if (!text || !ready)
            return;
        spoken = "";
        const free = !busy && !connecting && !system.codex && goal.text.trim() === "";
        goal.text = (goal.text.trim() + " " + text).trim();
        if (free)
            send();
        else
            goal.forceActiveFocus();
    }

    property var launchArguments: Application.arguments
    onReadyChanged: hear()
    title: "Тропо"
    Component.onCompleted: {
        Application.domain = "tropoklad";       // по нему рабочий стол находит значок: tropoklad.qml.desktop
        visible = true;
        tune.checked = pantry.pending;
        if (Application.arguments[Application.arguments.length - 2] === "--first")
            goal.text = "Проверь, всё ли в порядке";
        else if (Application.arguments[Application.arguments.length - 2] === "--guide")
            goal.text = "С чего начать?";
        talk.join();
        const args = launchArguments;
        if (args[args.length - 3] === "--appstream") {
            const pkg = args[args.length - 2];
            if (pkg)
                goal.text = "поставь " + pkg;
            else
                goal.placeholderText = "Не понял ссылку";
        } else {
            shell.connectSource(talk.helper + " said");
        }
    }
    visible: false
    width: Math.min(Kirigami.Units.gridUnit * 34, Screen.width * 0.95)
    height: Math.min(Kirigami.Units.gridUnit * 40, Screen.height * 0.85)
    minimumWidth: Math.min(Kirigami.Units.gridUnit * 22, Screen.width * 0.95)
    minimumHeight: Math.min(Kirigami.Units.gridUnit * 24, Screen.height * 0.85)
    pageStack.globalToolBar.style: Kirigami.ApplicationHeaderStyle.None

    footer: Password { conversation: talk }

    Talk {
        id: talk
        onCrewRows: rows => crew.receive(rows)
        onOver: {
            crew.sending = false;
            shell.connectSource(root.status);
        }
    }

    P5.DataSource {
        id: shell
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (source.endsWith(" said")) {
                root.spoken = data.stdout.trim();
                root.hear();
            }
            if (source !== root.status)
                return;
            root.broken = data["exit code"] !== 0;
            if (root.broken)
                return;
            try {
                const state = root.ready && data.stdout === root.shown ? root.system : JSON.parse(data.stdout);
                if (!Array.isArray(state?.failed) || !Array.isArray(state.steps) || !Array.isArray(state.crew))
                    throw new Error();
                // Изменение хода загрузки не должно сбрасывать прокрутку и фокус на тропе.
                if (state !== root.system && JSON.stringify(state.steps) !== JSON.stringify(path.steps)) {
                    path.steps = state.steps;
                    path.positionViewAtBeginning();
                }
                if (JSON.stringify(state.crew) !== JSON.stringify(crew.rows))
                    crew.rows = state.crew;
                if (state !== root.system)
                    root.system = state;
                root.shown = data.stdout;
            } catch (e) {
                root.broken = true;
                return;
            }
            root.ready = true;
            crew.loaded = true;
        }
    }

    Loader {
        id: voice
        source: "Voice.qml"
    }
    Connections {
        target: voice.item
        ignoreUnknownSignals: true
        function onHeard() { shell.connectSource(talk.helper + " said"); }
    }
    Timer {
        interval: root.busy || crew.active ? 2000 : 10000
        repeat: true
        running: root.visible
        triggeredOnStart: true
        onTriggered: shell.connectSource(root.status)
    }

    pageStack.initialPage: Kirigami.Page {
        padding: 0

        Crew {
            id: crew
            nightEnabled: root.system.night_enabled ?? true
            nightTime: root.system.night_time ?? "04:00"
            onReplaceKey: {
                tune.checked = true;        // у спрятанной кладовой форма не откроется
                pantry.replaceKey();
            }
            anchors {
                left: parent.left
                right: parent.right
                top: parent.top
                margins: Kirigami.Units.gridUnit
            }
            // Не якорем: снятый якорь оставляет прежнюю высоту, и свёрнутые поручения закрывали бы всё окно.
            height: expanded ? parent.height - anchors.margins * 2 : implicitHeight
            busy: root.busy
            message: talk.failed || talk.result !== "Готово." ? talk.result : ""
            onRun: (args, title, payload) => {
                root.note(title);
                talk.start(args, payload);
            }
        }
        ColumnLayout {
            visible: !crew.expanded
            anchors { top: crew.visible ? crew.bottom : parent.top; left: parent.left; right: parent.right; bottom: parent.bottom }
            spacing: 0

            // Как дела сейчас: знак и одна строка.
            RowLayout {
                Layout.fillWidth: true
                Layout.margins: Kirigami.Units.gridUnit
                spacing: Kirigami.Units.largeSpacing * 2

                Rectangle {
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 3
                    Layout.preferredHeight: Kirigami.Units.gridUnit * 3
                    radius: width / 2
                    color: Qt.alpha(mark.color, 0.16)
                    border.color: mark.color
                    border.width: 2

                    QQC.Label {
                        id: mark
                        anchors.centerIn: parent
                        text: root.sick || root.broken ? "!" : root.ready && !root.busy ? "✓" : "…"
                        font.pixelSize: Kirigami.Units.gridUnit * 1.5
                        font.bold: true
                        color: root.sick || root.broken ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.positiveTextColor
                    }
                    SequentialAnimation on opacity {
                        running: root.busy
                        loops: Animation.Infinite
                        alwaysRunToEnd: true
                        NumberAnimation { to: 0.35; duration: 700 }
                        NumberAnimation { to: 1; duration: 700 }
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0

                    Kirigami.Heading {
                        Layout.fillWidth: true
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        text: talk.password ? "Жду пароль" : root.broken ? "Не смог узнать, как дела"
                            : !root.ready ? "Смотрю…" : root.question !== "" ? "Жду твоего ответа" : root.busy ? "Работаю…"
                            : root.sick ? "Сломалось: " + root.system.sick : "Всё работает"
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    QQC.Label {
                        Layout.fillWidth: true
                        text: root.broken ? "Попробую проверить ещё раз через несколько секунд."
                            : root.waiting ? "Нейросеть качается" + (root.system.progress ? ": " + root.system.progress : "") + ". Интернет, звук и печать чиню и без неё."
                            : root.offer ? "Интернет, звук и печать чиню и без нейросети. Скачать её можно в «Настроить»."
                            : root.sick ? "Нажми «Починить». Не понравится, вернёшь как было."
                            : "Каждое изменение это шаг на тропе. К любому можно вернуться."
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        opacity: 0.7
                    }
                }
                QQC.Button {
                    visible: root.sick && !root.broken
                    enabled: !root.busy
                    highlighted: true
                    text: "Починить"
                    icon.name: "tools-wizard"
                    onClicked: root.strong("fix", "Починить, что сломалось", "")
                }
                QQC.Button {
                    id: tune
                    checkable: true
                    icon.name: checked ? "go-previous" : "configure"
                    text: checked ? "Назад" : "Настроить"
                    QQC.ToolTip.text: "Обновления, ключи, Codex, поручения, отчёт о поломке"
                    QQC.ToolTip.visible: hovered && !checked
                    QQC.ToolTip.delay: Kirigami.Units.toolTipDelay
                }
            }

            Kirigami.Separator { Layout.fillWidth: true }

            QQC.ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: !tune.checked

                ListView {
                    id: path
                    clip: true
                    property var steps: []
                    model: [...steps, null]     // null: начало пути
                    delegate: stepView
                }
            }

            // Всё остальное: нейросеть, обновления, ключи, Codex, отчёт.
            FocusScroll {
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: tune.checked

                ColumnLayout {
                    width: parent.width
                    spacing: 0

                    Item { Layout.preferredHeight: Kirigami.Units.gridUnit }
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: Kirigami.Units.gridUnit
                        Layout.rightMargin: Kirigami.Units.gridUnit
                        Layout.bottomMargin: Kirigami.Units.largeSpacing
                        visible: !crew.visible && !root.connecting

                        QQC.Label {
                            Layout.fillWidth: true
                            text: "Поручения: несколько дел сразу или на ночь"
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        QQC.Button {
                            enabled: !root.busy
                            icon.name: "view-list-details"
                            text: "Поручить"
                            onClicked: crew.open()
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: Kirigami.Units.gridUnit
                        Layout.rightMargin: Kirigami.Units.gridUnit
                        Layout.bottomMargin: Kirigami.Units.largeSpacing
                        visible: root.offer !== "" && !root.connecting

                        QQC.Label {
                            Layout.fillWidth: true
                            text: "Местная нейросеть, " + root.offer + ". Работает без интернета и ничего наружу не отправляет."
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        QQC.Button {
                            objectName: "getModel"
                            enabled: !root.busy
                            text: "Скачать"
                            Accessible.name: "Скачать местную нейросеть, " + root.offer
                            icon.name: "download"
                            onClicked: root.start(["model", "auto", "--background"], "Скачать местную нейросеть")
                        }
                    }
                    Updates {
                        id: updates
                        onUpdatingChanged: if (updating) tune.checked = true
                        onWarningChanged: if (warning) tune.checked = true
                        Layout.fillWidth: true
                        Layout.leftMargin: Kirigami.Units.gridUnit
                        Layout.rightMargin: Kirigami.Units.gridUnit
                        Layout.bottomMargin: Kirigami.Units.largeSpacing
                        visible: root.ready && !root.connecting
                        conversation: talk
                        warning: root.system.upgradeWarning ?? null
                        onRun: (args, title) => root.start(args, title)
                    }

                    Pantry {
                        id: pantry
                        property bool pending: Application.arguments[Application.arguments.length - 3] === "--find"
                        onVisibleChanged: {
                            if (visible && pending && root.ready) {
                                pending = false;
                                pantry.openFind(JSON.parse(Application.arguments[Application.arguments.length - 2]));
                            }
                        }
                        Layout.fillWidth: true
                        Layout.leftMargin: Kirigami.Units.gridUnit
                        Layout.rightMargin: Kirigami.Units.gridUnit
                        Layout.bottomMargin: Kirigami.Units.largeSpacing
                        visible: root.ready && !root.connecting
                        enabled: !root.busy && !root.broken
                        stock: root.system.keys ?? { services: [], last: null }
                        fallback: root.system.model || "нейросеть из настроек"
                        onRun: (args, title, payload) => {
                            root.note(title);
                            talk.start(args, payload);
                        }
                    }

                    // Кто чинит: Codex по ключу или местная нейросеть.
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: Kirigami.Units.gridUnit
                        Layout.rightMargin: Kirigami.Units.gridUnit
                        Layout.bottomMargin: Kirigami.Units.largeSpacing
                        visible: root.ready && !root.connecting

                        QQC.Label {
                            Layout.fillWidth: true
                            text: (root.system.codex ? "" : pantry.nextService ? "Чинит нейросеть по ключу из кладовой. "
                                : root.offer || root.waiting ? "" : root.system.weak ? "Местная нейросеть только отвечает, менять систему ей не даю. "
                                : "Чинит местная нейросеть. ")
                                + (root.system.codexHint ?? "")
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            font: Kirigami.Theme.smallFont
                            opacity: 0.8
                        }
                        QQC.Button {
                            enabled: !root.busy
                            text: root.system.codex ? "Сменить ключ" : "Поставить Codex"
                            icon.name: "password-copy"
                            onClicked: { root.connecting = true; codexUrl.forceActiveFocus(); }
                        }
                    }
                    Report {
                        id: reportCard
                        onShowingChanged: if (showing) tune.checked = true
                        Layout.fillWidth: true
                        Layout.leftMargin: Kirigami.Units.gridUnit
                        Layout.rightMargin: Kirigami.Units.gridUnit
                        Layout.bottomMargin: Kirigami.Units.largeSpacing
                        visible: root.ready && !root.connecting
                        conversation: talk
                        onCollect: words => {
                            root.note("Собрать отчёт");
                            talk.plain(["report", "--lines"], JSON.stringify(words));
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.margins: Kirigami.Units.gridUnit
                        Layout.topMargin: 0
                        visible: root.connecting
                        spacing: Kirigami.Units.smallSpacing

                        QQC.TextField {
                            Accessible.name: placeholderText
                            id: codexUrl
                            Layout.fillWidth: true
                            placeholderText: "Адрес сервиса. Пусто: сам OpenAI"
                        }
                        QQC.TextField {
                            Accessible.name: placeholderText
                            id: codexModel
                            Layout.fillWidth: true
                            placeholderText: "Модель. Пусто: выберет Codex"
                        }
                        Kirigami.PasswordField {
                            Accessible.name: placeholderText
                            id: codexKey
                            Layout.fillWidth: true
                            placeholderText: "Ключ"
                        }
                        QQC.Label {
                            Layout.fillWidth: true
                            text: "Пока Codex работает, журналы и настройки компьютера видит этот сервис. Домашние папки и диски в обычных местах от него закрыты, это страховка от ошибок, а не стена."
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            font: Kirigami.Theme.smallFont
                            opacity: 0.8
                        }
                        Flow {
                            Layout.fillWidth: true
                            spacing: Kirigami.Units.smallSpacing
                            QQC.Button {
                                text: "Проверить и включить"
                                highlighted: true
                                enabled: !root.busy && codexKey.text.trim().length > 7
                                icon.name: "dialog-ok-apply"
                                onClicked: {
                                    root.connecting = false;
                                    root.note("Подключить Codex");
                                    talk.connectCodex(codexUrl.text, codexModel.text, codexKey.text);
                                    codexKey.clear();
                                }
                            }
                            QQC.Button {
                                text: "Отмена"
                                icon.name: "dialog-cancel"
                                onClicked: {
                                    codexKey.clear();
                                    root.connecting = false;
                                }
                            }
                            QQC.Button {
                                visible: root.system.codex !== ""
                                enabled: !root.busy
                                text: "Отключить Codex"
                                icon.name: "edit-delete"
                                onClicked: {
                                    root.connecting = false;
                                    root.start(["codex", "off"], "Отключить Codex");
                                }
                            }
                        }
                    }
                }
            }

            // Прямо сейчас: слова агента, его вопрос, итог.
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: now.implicitHeight + Kirigami.Units.gridUnit * 1.5
                visible: (!tune.checked || !updates.updating && !reportCard.showing) && (root.busy || root.result !== "")
                color: Kirigami.Theme.alternateBackgroundColor

                ColumnLayout {
                    id: now
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: Kirigami.Units.gridUnit }
                    spacing: Kirigami.Units.smallSpacing

                    QQC.Label {
                        Layout.fillWidth: true
                        text: root.wish
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: Kirigami.Theme.positiveTextColor
                    }
                    QQC.ScrollView {
                        id: activity
                        function follow() {
                            const view = contentItem as Flickable;
                            if (view)
                                view.contentY = Math.max(0, view.contentHeight - view.height);
                        }
                        onContentHeightChanged: Qt.callLater(follow)
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(progress.implicitHeight, root.height * 0.16)
                        contentWidth: availableWidth
                        visible: root.live.length > 0
                        clip: true
                        QQC.Label {
                            id: progress
                            width: activity.availableWidth
                            text: root.live.slice(-5).map(line => "·  " + line).join("\n")
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            onTextChanged: Qt.callLater(activity.follow)
                        }
                    }
                    QQC.Label {
                        visible: root.busy && !talk.password && root.question === "" && !talk.selection
                        text: "думаю…"
                        opacity: 0.6
                    }
                    QQC.ScrollView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(answer.implicitHeight, Kirigami.Units.gridUnit * 8)
                        contentWidth: availableWidth
                        visible: answer.text !== ""
                        clip: true
                        QQC.TextArea {
                            id: answer
                            text: root.question || root.result
                            textFormat: TextEdit.PlainText
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.Wrap
                            background: null
                        }
                    }
                    ModelChoice { conversation: talk }
                    RowLayout {
                        visible: root.question !== ""
                        QQC.Button {
                            text: "Делай"
                            highlighted: true
                            icon.name: "dialog-ok-apply"
                            onClicked: talk.answer(true)
                        }
                        QQC.Button {
                            text: "Не надо"
                            icon.name: "dialog-cancel"
                            onClicked: talk.answer(false)
                        }
                    }
                }
            }

            Kirigami.Separator { Layout.fillWidth: true }

            RowLayout {
                Layout.fillWidth: true
                Layout.margins: Kirigami.Units.largeSpacing

                QQC.TextField {
                    id: goal
                    Layout.fillWidth: true
                    focus: true
                    enabled: !root.busy
                    maximumLength: 8000
                    placeholderText: "Что сделать или что сломалось?"
                    Accessible.name: placeholderText
                    onAccepted: root.send()
                }
                QQC.Button {
                    enabled: goal.enabled && goal.text.trim() !== ""
                    icon.name: "go-up"
                    text: "Сделать"
                    onClicked: root.send()
                }
            }
        }
    }

    Component {
        id: stepView

        Item {
            id: row

            required property var modelData
            required property int index
            readonly property var step: modelData ?? { id: 0, status: "start", said: "Начало пути", why: "Чистая система", note: "", by: "", at: 0, word: "" }
            readonly property bool gone: ["undone", "reverted"].includes(step.status)
            readonly property bool open: root.opened === step.id
            readonly property bool later: root.system.steps.some(s => s.id > step.id && s.status === "done")

            width: ListView.view.width
            height: Math.max(Kirigami.Units.gridUnit * 4.4, body.implicitHeight + Kirigami.Units.gridUnit * 1.4)

            Rectangle {
                anchors.fill: parent
                color: Kirigami.Theme.highlightColor
                opacity: area.activeFocus ? 0.20 : row.open ? 0.10 : area.containsMouse ? 0.05 : 0
            }
            MouseArea {
                id: area
                anchors.fill: parent
                hoverEnabled: true
                activeFocusOnTab: true
                Accessible.role: Accessible.Button
                Accessible.name: (row.open ? "Свернуть шаг. " : "Раскрыть шаг. ") + row.step.said
                Accessible.onPressAction: toggle()
                function toggle() { root.opened = row.open ? -1 : row.step.id; }
                onActiveFocusChanged: if (activeFocus) path.currentIndex = row.index
                Keys.onSpacePressed: toggle()
                Keys.onReturnPressed: toggle()
                Keys.onEnterPressed: toggle()
                onClicked: toggle()
            }
            Trail {
                id: trail
                width: Kirigami.Units.gridUnit * 7
                height: parent.height
                east: row.index % 2 === 0
                first: row.index === 0
                last: row.modelData === null
                tint: Kirigami.Theme.positiveTextColor
            }
            Rectangle {
                x: trail.nodeX - width / 2
                y: trail.nodeY - height / 2
                width: Kirigami.Units.gridUnit * (row.gone ? 0.8 : 1.1)
                height: width
                radius: width / 2
                color: row.gone ? Kirigami.Theme.backgroundColor
                    : row.step.status === "offered" ? Kirigami.Theme.neutralTextColor : Kirigami.Theme.positiveTextColor
                border.width: 2
                border.color: row.gone ? Kirigami.Theme.disabledTextColor : Kirigami.Theme.backgroundColor
            }
            ColumnLayout {
                id: body
                anchors { left: trail.right; right: parent.right; top: parent.top; topMargin: Kirigami.Units.gridUnit * 0.7; rightMargin: Kirigami.Units.gridUnit }
                spacing: 2

                QQC.Label {
                    Layout.fillWidth: true
                    text: row.step.said.charAt(0).toUpperCase() + row.step.said.slice(1)
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    maximumLineCount: row.open ? 12 : 2
                    elide: Text.ElideRight
                    font.bold: !row.gone
                    font.strikeout: row.gone
                    opacity: row.gone ? 0.6 : 1
                }
                QQC.Label {
                    Layout.fillWidth: true
                    visible: text !== ""
                    text: (row.step.status === "started" && row.step.by === "Codex" && root.system.codex === "terminal" ? "Когда Codex закончит, закрой его окно, чтобы сохранить результат. Молчит дольше двух минут? Нажми в нём Esc и повтори просьбу." : row.step.why) + (row.open && row.step.note ? "\n" + row.step.note : "")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    maximumLineCount: row.open ? 12 : 2
                    elide: Text.ElideRight
                    opacity: 0.75
                }
                QQC.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    visible: row.modelData !== null
                    text: [row.step.tech, row.step.by, root.when(row.step.at), row.step.status === "done" ? "" : row.step.word].filter(Boolean).join(" · ")
                    textFormat: Text.PlainText
                    font: Kirigami.Theme.smallFont
                    opacity: 0.6
                }
                Flow {
                    Layout.fillWidth: true
                    Layout.topMargin: Kirigami.Units.smallSpacing
                    visible: row.step.status === "offered" || row.open && (row.step.status === "done" || row.step.status === "start" && row.later)
                    spacing: Kirigami.Units.smallSpacing
                    enabled: !root.busy

                    QQC.Button {
                        visible: row.step.status === "offered"
                        text: "Согласен, делай"
                        highlighted: true
                        icon.name: "dialog-ok-apply"
                        onClicked: root.start(["yes", "--lines", String(row.step.id)], "Согласен: " + row.step.said)
                    }
                    QQC.Button {
                        visible: row.step.status === "done"
                        text: "Отменить этот шаг"
                        icon.name: "edit-undo"
                        onClicked: root.start(["undo", String(row.step.id)], "Отменить: " + row.step.said)
                    }
                    QQC.Button {
                        visible: row.later && ["done", "start"].includes(row.step.status)
                        text: "Вернуться сюда"
                        icon.name: "go-jump"
                        onClicked: root.start(["undo", "--to", String(row.step.id)], "Вернуться сюда: " + row.step.said)
                    }
                }
            }
        }
    }
}
