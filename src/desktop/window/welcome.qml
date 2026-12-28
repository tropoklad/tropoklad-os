// Знакомство с системой: само открывается при первом входе, потом из меню приложений.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as P5

QQC.ApplicationWindow {
    id: root

    readonly property real u: Kirigami.Units.gridUnit
    readonly property color deep: "#04100a"
    readonly property color card: "#102d23"
    readonly property color edge: "#1b4133"
    readonly property color line: "#47de99"
    readonly property color mint: "#69edac"
    readonly property color ink: "#def9eb"
    readonly property color soft: "#82cca6"
    readonly property color wrong: "#ffb6af"

    readonly property var steps: [hello, computer, keys, skills]
    readonly property bool last: step === steps.length - 1
    readonly property string status: "tropo status --json"
    readonly property string facts: "tropo pc --json"
    readonly property string leave: talk.helper + " open"     // «Тропо» живёт дольше этого окна
    readonly property string first: talk.helper + " open main " + (service ? "--first" : "--guide")
    readonly property string search: "tropo finds --welcome"
    property var offers: []
    property string service: ""
    property string resting: ""
    property bool checked: false
    property bool searching: false
    property bool searchError: false
    property bool feed: false                   // открытая лента и лента клуба: пока их нет, ничего про них не обещаем
    property bool clubFeed: false
    property bool noFeed: false                 // ленты нет вовсе: не обещаем, что список вот-вот придёт
    property int step: 0
    property var pc: null
    property bool lost: false           // о компьютере ничего узнать не вышло
    property string codex: ""
    property bool club: false
    property string form: ""            // какая форма с ключом открыта: free, codex или club
    property string topic: ""           // о каком ключе последний разговор

    property bool windowsDisk: false    // рядом есть диск, похожий на Windows. Узнаём без пароля
    property bool looking: false
    property var migration: null
    property string moveJob: ""
    property bool moveWarning: false
    property string moveText: ""
    property var picked: []
    property bool expanded: false

    function openWindows() {
        expanded = !expanded;
        if (!expanded || looking)
            return;
        migration = null;
        picked = [];
        moveWarning = false;
        looking = true;
        moveText = "Смотрю, что есть на диске. Он открывается только для чтения.";
        mover.connectSource("tropo move --json");
    }

    function copyWindows() {
        if (moveJob || !picked.length)
            return;
        moveWarning = false;
        moveJob = String(Date.now()) + Math.floor(Math.random() * 1e6);
        moveText = "Проверяю выбранные папки…";
        mover.connectSource("tropo move --json --job " + moveJob + " --go " + picked.join(" "));
    }

    P5.DataSource {
        id: mover
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (source.startsWith(talk.helper)) {
                if (source === talk.helper + " move-read " + root.moveJob && data.stdout)
                    root.moveText = data.stdout.trim();
                return;
            }
            let result = null;
            try { result = JSON.parse(data.stdout); } catch (e) {}
            if (source !== "tropo move --look")
                root.moveWarning = !result || !!result.warning;
            if (source === "tropo move --look") {
                root.windowsDisk = !!result?.found;
            } else if (source === "tropo move --json") {
                root.looking = false;
                root.migration = result;
                root.picked = (result?.rows ?? []).map(row => row.id);
                root.moveText = result?.text || (result?.rows?.length ? "" : "Не удалось посмотреть диск. Попробуй ещё раз.");
            } else {
                root.moveJob = "";
                root.moveText = result?.text || "Не удалось закончить перенос. Проверь диск и попробуй снова.";
            }
        }
    }

    Timer {
        interval: 600
        repeat: true
        running: !!root.moveJob
        onTriggered: mover.connectSource(talk.helper + " move-read " + root.moveJob)
    }

    function updateKeys(rows: var) {
        const active = rows.find(row => row.state === "живой" && row.last_ok > 0);
        service = active?.name ?? "";
        resting = rows.find(row => row.state === "отдыхает" && row.last_ok > 0)?.name ?? "";
        checked = true;
        if ((service || resting) && form === "free")
            shut();
    }

    function go(to: int) {
        if (talk.question)
            talk.answer(false);
        if (talk.selection)
            talk.choose("нет");
        form = "";
        step = to;
        if (to === 1 && !windowsDisk)
            mover.connectSource("tropo move --look");
        view.contentY = 0;
        next.forceActiveFocus();
        next.Accessible.announce("Шаг " + (to + 1) + " из " + steps.length);
    }

    function shut() {
        form = "";
        next.forceActiveFocus();
    }

    function scroll(by: real) {
        view.contentY = Math.max(0, Math.min(view.contentHeight - view.height, view.contentY + by));
    }

    // Ходим по Tab: то, на чём стоим, должно быть видно.
    function reveal() {
        let up = activeFocusItem;
        while (up && up !== page)
            up = up.parent;
        if (up)
            bring(activeFocusItem);
    }

    function bring(item: Item) {
        const top = item.mapToItem(view.contentItem, 0, 0).y;
        scroll(Math.min(0, top - u - view.contentY) || Math.max(0, top + item.height + u - view.contentY - view.height));
    }

    title: "Знакомство"
    color: deep
    visible: false
    // Пока Plasma меняет экраны, берём обычный размер окна без ограничения по экрану.
    property real availableWidth: Screen.width
    property real availableHeight: Screen.height
    readonly property int fitWidth: availableWidth > 0 ? Math.max(1, availableWidth * 0.9) : u * 46
    readonly property int fitHeight: availableHeight > 0 ? Math.max(1, availableHeight * 0.8) : u * 36
    width: Math.min(u * 46, fitWidth)
    height: Math.min(u * 36, fitHeight)
    minimumWidth: Math.min(u * 26, fitWidth)
    minimumHeight: Math.min(u * 18, fitHeight)
    onActiveFocusItemChanged: Qt.callLater(reveal)
    Component.onCompleted: {
        Application.domain = "welcome.tropoklad";       // по нему рабочий стол находит ярлык: tropoklad.welcome.qml.desktop
        visible = true;
        next.forceActiveFocus();
        shell.connectSource(facts);
        shell.connectSource(status);
    }

    background: Rectangle {
        gradient: Gradient {
            GradientStop { position: 0; color: "#0c261c" }
            GradientStop { position: 1; color: root.deep }
        }
    }

    Shortcut {
        sequence: "Escape"
        onActivated: root.form ? root.shut() : root.close()
    }
    Shortcut {
        sequences: ["Down", "PgDown"]
        onActivated: root.scroll(root.u * 6)
    }
    Shortcut {
        sequences: ["Up", "PgUp"]
        onActivated: root.scroll(root.u * -6)
    }

    Talk {
        id: talk
        onOver: {
            shell.connectSource(root.status);
            if (root.topic === "model")
                shell.connectSource(root.facts);
        }
        onSelectionChanged: if (selection && root.step !== 2) choose("нет")
        onQuestionChanged: if (question && root.step !== 2) answer(false)
    }

    KeyForm {
        id: freeForm
        keepModel: true
        onSubmit: payload => {
            root.topic = "free";
            talk.start(["keys", "add", "--lines"], payload);
            view.contentY = 0;
        }
    }

    onClosing: {
        if (talk.question)
            talk.answer(false);
        if (talk.selection)
            talk.choose("нет");
    }

    P5.DataSource {
        id: shell
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (source === root.leave || source === root.first) {
                root.close();
                return;
            }
            let got = null;
            try {
                got = JSON.parse(data.stdout);
            } catch (e) {}                      // ниже: не узнали, так и скажем
            if (source === root.facts) {
                root.pc = got;
                root.lost = !got;
            } else if (source === root.search) {
                root.searching = false;
                root.noFeed = got?.closed === true;
                root.searchError = !root.noFeed && !Array.isArray(got);
                if (Array.isArray(got) && JSON.stringify(got) !== JSON.stringify(root.offers))
                    root.offers = got;
            } else if (got) {
                root.updateKeys(got.keys?.services ?? []);
                root.codex = got.codex;
                root.club = got.club;
                root.feed = got.feed === true;
                root.clubFeed = got.clubFeed === true;
            } else {
                root.checked = true;
            }
        }
    }

    Timer {
        interval: 10000
        running: (root.form === "free" || (root.step === 2 && !!root.resting && !root.service))
            && !talk.busy && !freeForm.visible
        triggeredOnStart: true
        repeat: true
        onTriggered: {
            if (root.form === "free" && !root.searching) {
                root.searching = true;
                shell.connectSource(root.search);
            }
            shell.connectSource(root.status);
        }
    }

    component Say: QQC.Label {
        Layout.fillWidth: true
        color: root.ink
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        lineHeight: 1.1
    }

    component Title: Say {
        font.pointSize: Kirigami.Theme.defaultFont.pointSize * 2
        font.bold: true
        Accessible.role: Accessible.Heading
    }

    component Key: QQC.Button {
        id: key
        implicitHeight: root.u * 2.4
        leftPadding: root.u * (flat ? 0.6 : 1.2)
        rightPadding: leftPadding
        opacity: enabled ? 1 : 0.45
        font.bold: highlighted
        Accessible.name: text
        Keys.onReturnPressed: click()
        Keys.onEnterPressed: click()
        contentItem: Text {
            text: key.text
            textFormat: Text.PlainText
            font: key.font
            color: key.highlighted ? "#082218" : key.flat && !key.hovered ? root.soft : root.ink
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 8
            color: key.highlighted ? (key.down ? root.line : key.hovered ? "#8ff5c4" : root.mint)
                : key.flat ? "transparent" : key.hovered || key.down ? "#1d4a39" : "#163b2d"
            border.width: key.highlighted || key.flat ? 0 : 1
            border.color: "#2c6650"
            Behavior on color { ColorAnimation { duration: Kirigami.Units.shortDuration } }
            Rectangle {                         // где стоим, когда ходим с клавиатуры
                anchors { fill: parent; margins: -4 }
                visible: key.visualFocus
                radius: parent.radius + 4
                color: "transparent"
                border { width: 2; color: root.ink }
            }
        }
    }

    component Field: QQC.TextField {
        id: field
        Layout.fillWidth: true
        implicitHeight: root.u * 2.4
        leftPadding: root.u * 0.8
        rightPadding: leftPadding
        color: root.ink
        placeholderTextColor: root.soft
        Accessible.name: placeholderText
        background: Rectangle {
            radius: 7
            color: root.deep
            border.width: field.activeFocus ? 2 : 1
            border.color: field.activeFocus ? root.line : "#2c6650"
        }
    }

    // Ключ видят только точками. Форма закрылась, поле пустое.
    component Secret: Field {
        echoMode: TextInput.Password
        passwordMaskDelay: 0
        inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
        onVisibleChanged: if (!visible) clear()
    }

    component Card: Rectangle {
        default property alias inside: body.data
        Layout.fillWidth: true
        Layout.fillHeight: true
        implicitHeight: body.implicitHeight + root.u * 1.6
        radius: 10
        color: root.card
        border.color: root.edge

        ColumnLayout {
            id: body
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: root.u * 0.8 }
            spacing: root.u * 0.6
        }
    }

    component FreeKey: Card {
        Layout.fillHeight: false
        RowLayout {
            spacing: root.u * 0.8
            Sign { source: root.service ? "ok.svg" : "key.svg" }
            ColumnLayout {
                spacing: root.u * 0.15
                Say {
                    text: "Бесплатная нейросеть для Тропо"
                    font.bold: true
                }
                Say {
                    color: root.service ? root.mint : root.soft
                    text: root.service ? root.service + " работает" : root.resting ? root.resting + " временно отдыхает. Ключ сохранён."
                        : !root.checked ? "Проверяю ключи…"
                        : "Чинит и ставит программы на любом компьютере с интернетом."
                }
            }
            Key {
                visible: root.checked && !root.service && !root.resting
                enabled: !talk.busy
                text: root.form === "free" ? "Свернуть" : "Взять ключ"
                onClicked: {
                    if (root.form === "free")
                        root.shut();
                    else
                        root.form = "free";
                }
            }
        }
        Say {
            visible: !talk.password && root.topic === "free" && !talk.selection && !root.service && text !== ""
            text: talk.question || (talk.busy ? talk.live.length ? "Проверяю ключ, это до двух минут…"
                : "Работаю…" : talk.result)
            color: !talk.busy && talk.failed ? root.wrong : root.mint
            Accessible.role: Accessible.AlertMessage
        }
        ModelChoice { conversation: talk; labelColor: root.ink }
        RowLayout {
            visible: talk.question !== ""
            Key { text: "Отмена"; onClicked: talk.answer(false) }
            Key { text: "Отправить ключ"; onClicked: talk.answer(true) }
        }
        Say {
            visible: root.form === "free" && !talk.busy
            color: root.soft
            text: root.offers.length ? "Открой страницу, зарегистрируйся и скопируй ключ. Потом вернись сюда."
                : root.noFeed ? "Готового списка пока нет. Возьми ключ на сайте любой нейросети и вставь его в окне «Тропо»: «Настроить», «Добавить ключ»."
                : root.searchError ? "Не удалось прочитать находки. Попробую ещё раз. Можешь идти дальше."
                : "Ищу, обычно пара минут. Список обновится сам. Можешь идти дальше."
        }
    }

    component Offer: Card {
        id: offer
        required property var modelData
        Layout.fillHeight: false
        Say {
            font.bold: true
            text: offer.modelData.name
        }
        Say {
            text: offer.modelData.note
            color: root.soft
        }
        Say {
            visible: !!offer.modelData.warn
            text: "Сервис " + (offer.modelData.warn ?? "") + "."
        }
        RowLayout {
            spacing: root.u * 0.5
            Key {
                text: "Открыть страницу"
                onClicked: Qt.openUrlExternally(offer.modelData.page)
            }
            Key {
                text: "Вставить ключ"
                enabled: !talk.busy
                onClicked: freeForm.fill(offer.modelData)
            }
        }
    }

    component Sign: Image {
        Layout.preferredWidth: root.u * 2
        Layout.preferredHeight: root.u * 2
        Layout.alignment: Qt.AlignTop
        sourceSize.width: root.u * 2 * Screen.devicePixelRatio
    }

    // Карточка: значок, имя и что про него сказать.
    component Fact: Card {
        id: fact
        property string sign
        property string name
        property string said
        property string more
        property string offer                   // сколько скачать: есть что, будет кнопка
        RowLayout {
            spacing: root.u * 0.8
            Sign { source: fact.sign + ".svg" }
            ColumnLayout {
                spacing: root.u * 0.15
                Say {
                    text: fact.name
                    font.bold: true
                }
                Say {
                    visible: text !== ""
                    text: fact.said
                }
                Say {
                    visible: text !== ""
                    text: fact.more
                    color: root.soft
                }
                Key {
                    objectName: "getModel"
                    visible: fact.offer !== ""
                    enabled: !talk.busy
                    Layout.topMargin: root.u * 0.4
                    text: "Скачать, " + fact.offer
                    onClicked: {
                        root.topic = "model";
                        talk.start(["model", "auto", "--background"], "");
                    }
                }
                Say {
                    visible: fact.offer !== "" && root.topic === "model" && talk.failed && !talk.busy
                    text: talk.result
                    color: root.wrong
                }
            }
        }
    }

    component Facts: GridLayout {
        Layout.fillWidth: true
        columns: root.width > root.u * 34 ? 2 : 1
        uniformCellWidths: true
        columnSpacing: root.u * 0.7
        rowSpacing: columnSpacing
    }

    // Один ключ: зачем он, форма и чем кончилась проверка.
    component KeyCard: Card {
        id: need
        required property string topic
        required property string name
        required property string said
        required property string action
        required property bool filled       // ключ вписан, можно отправлять
        property bool on: false             // уже подключён
        property bool again: false          // можно ли сменить подключённый
        property string sign
        default property alias fields: form.data
        signal sent

        function send() {
            if (!filled || talk.busy)
                return;
            root.topic = topic;
            sent();
            root.shut();
        }

        Layout.fillHeight: false
        RowLayout {
            spacing: root.u * 0.8
            Sign { source: need.sign + ".svg" }
            ColumnLayout {
                spacing: root.u * 0.15
                Say {
                    text: need.name + (need.on ? ": подключён" : "")
                    font.bold: true
                }
                Say {
                    text: need.said
                    color: root.soft
                }
            }
            Key {
                visible: root.form !== need.topic && (!need.on || need.again)
                enabled: !talk.busy
                text: need.on ? "Сменить ключ" : "Вписать ключ"
                Accessible.name: text + ": " + need.name
                onClicked: {
                    root.form = need.topic;
                    form.children[0].forceActiveFocus();
                }
            }
        }
        ColumnLayout {
            id: form
            visible: root.form === need.topic
            spacing: root.u * 0.4
        }
        RowLayout {
            visible: form.visible
            spacing: root.u * 0.5
            Key {
                highlighted: true
                enabled: need.filled
                text: need.action
                onClicked: need.send()
            }
            Key {
                text: "Отмена"
                onClicked: root.shut()
            }
        }
        Say {
            readonly property string now: talk.live.length ? talk.live[talk.live.length - 1] : "работаю"
            visible: !talk.password && root.topic === need.topic && root.form !== need.topic && text !== ""
            text: talk.busy ? now.charAt(0).toUpperCase() + now.slice(1) + "…" : talk.result
            color: !talk.busy && talk.failed ? root.wrong : root.mint
            Accessible.role: Accessible.AlertMessage
        }
    }

    Flickable {
        id: view
        anchors.fill: parent
        clip: true
        contentHeight: Math.max(height, page.height + root.u * 3)
        boundsBehavior: Flickable.StopAtBounds
        QQC.ScrollBar.vertical: QQC.ScrollBar {}

        Loader {
            id: page
            property real shift: 0
            width: Math.min(view.width - root.u * 3, root.u * 46)
            x: (view.width - width) / 2 + shift
            y: Math.max(root.u * 1.5, (view.height - height) / 2)
            sourceComponent: root.steps[root.step]
            onLoaded: enter.restart()
            ParallelAnimation {
                id: enter
                NumberAnimation { target: page; property: "opacity"; from: 0; to: 1; duration: Kirigami.Units.longDuration }
                NumberAnimation { target: page; property: "shift"; from: root.u; to: 0; duration: Kirigami.Units.longDuration; easing.type: Easing.OutCubic }
            }
        }
    }

    footer: ColumnLayout {
        spacing: 0
        Password {
            Layout.fillWidth: true
            conversation: talk
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: root.u * 4
            color: root.deep
            Rectangle {
                width: parent.width
                height: 1
                color: root.edge
            }
            RowLayout {
                anchors { fill: parent; leftMargin: root.u; rightMargin: root.u }
                spacing: root.u * 0.6

                Key {
                    flat: true
                    text: root.last ? "Закрыть" : "Пропустить знакомство"
                    onClicked: root.close()
                }
                Item { Layout.fillWidth: true }
                Row {                               // тропа: сколько прошли, в конце клад
                    visible: root.width > root.u * 34
                    spacing: root.u * 0.45
                    Accessible.role: Accessible.StaticText
                    Accessible.name: "Шаг " + (root.step + 1) + " из " + root.steps.length
                    Repeater {
                        model: root.steps.length
                        Rectangle {
                            required property int index
                            anchors.verticalCenter: parent.verticalCenter
                            width: root.u * (index === root.step ? 1.4 : 0.5)
                            height: root.u * 0.5
                            radius: height / 2
                            color: index <= root.step ? root.line : root.edge
                            Behavior on width { NumberAnimation { duration: Kirigami.Units.longDuration } }
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                Key {
                    visible: root.step > 0
                    text: "Назад"
                    onClicked: root.go(root.step - 1)
                }
                Key {
                    id: next
                    highlighted: true
                    text: root.last ? "Открыть Тропо" : "Дальше"
                    onClicked: root.last ? shell.connectSource(root.leave) : root.go(root.step + 1)
                }
            }
        }
    }

    Component {
        id: hello
        ColumnLayout {
            spacing: root.u
            Kirigami.Icon {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: root.u * 7
                Layout.preferredHeight: root.u * 7
                source: "tropo"
            }
            Title {
                text: "Привет! Это Тропоклад OS"
                horizontalAlignment: Text.AlignHCenter
            }
            Say {
                Layout.maximumWidth: root.u * 32
                Layout.alignment: Qt.AlignHCenter
                text: "Обычный Linux, в котором живёт помощник Тропо. Сломается что-то, скажи ему словами. Перед каждым своим изменением он сохраняет систему, и любое можно отменить."
                font.pointSize: Kirigami.Theme.defaultFont.pointSize * 1.2
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }

    Component {
        id: computer
        ColumnLayout {
            spacing: root.u * 0.7
            Title { text: "Твой компьютер" }
            Say {
                visible: !root.pc
                text: root.lost ? "Узнать, что внутри, не удалось. Попробуй в терминале: tropo pc" : "Смотрю, что внутри…"
                color: root.lost ? root.wrong : root.soft
            }
            Facts {
                Repeater {
                    model: root.pc ? root.pc.parts : []
                    Fact {
                        required property var modelData
                        sign: modelData.id
                        name: modelData.name
                        said: modelData.said
                        more: modelData.more
                    }
                }
            }
            Card {
                Layout.fillHeight: false
                visible: root.windowsDisk
                RowLayout {
                    Sign { source: "disk.svg" }
                    Key {
                        text: root.expanded ? "Скрыть перенос" : "Забрать файлы из Windows"
                        enabled: !root.moveJob && !root.looking
                        onClicked: root.openWindows()
                    }
                }
                ColumnLayout {
                    visible: root.expanded
                    Say { text: root.migration?.note ?? ""; visible: !!text; color: root.soft }
                    Repeater {
                        model: root.migration?.rows ?? []
                        delegate: RowLayout {
                            id: choice
                            required property var modelData
                            QQC.CheckBox {
                                enabled: !root.moveJob
                                Accessible.name: choice.modelData.text
                                checked: root.picked.includes(choice.modelData.id)
                                onClicked: {
                                    const key = choice.modelData.id;
                                    root.picked = checked ? root.picked.concat([key]) : root.picked.filter(k => k !== key);
                                }
                            }
                            Say { text: choice.modelData.text }
                        }
                    }
                    Key {
                        visible: !root.moveJob && !!root.migration?.rows?.length
                        enabled: root.picked.length > 0
                        text: "Скопировать выбранное"
                        highlighted: true
                        onClicked: root.copyWindows()
                    }
                    Key {
                        visible: !!root.moveJob
                        text: "Остановить"
                        onClicked: mover.connectSource(talk.helper + " move-stop " + root.moveJob)
                    }
                    // Итог длиннее строки хода. Что не переехало, человек обязан увидеть, пока не стёр Windows.
                    Say {
                        id: moved
                        text: root.moveText
                        visible: !!text
                        color: root.moveWarning ? root.wrong : root.mint
                        onHeightChanged: Qt.callLater(root.bring, moved)
                    }
                }
            }
            Say {
                visible: root.pc !== null
                Layout.topMargin: root.u * 0.4
                text: "Что на нём заработает"
                font.pointSize: Kirigami.Theme.defaultFont.pointSize * 1.3
                font.bold: true
                Accessible.role: Accessible.Heading
            }
            Facts {
                Repeater {
                    model: root.pc ? root.pc.able : []
                    Fact {
                        required property var modelData
                        sign: modelData.good ? "ok" : "say"
                        name: modelData.name
                        said: modelData.said
                        offer: modelData.offer ?? ""
                    }
                }
            }
        }
    }

    Component {
        id: keys
        ColumnLayout {
            spacing: root.u * 0.7
            Title { text: "Ключи" }
            Say {
                text: "Этот шаг можно пропустить и вернуться позже через меню приложений."
                color: root.soft
            }
            FreeKey {}
            Repeater {
                model: root.form === "free" ? root.offers : []
                Offer {}
            }
            KeyCard {
                id: strong
                topic: "codex"
                sign: "key"
                name: "Codex"
                said: "Чинит и настраивает компьютер по твоей просьбе. Для подключения введи ключ."
                action: "Проверить и включить"
                on: root.codex !== ""
                again: true
                filled: secret.text.trim().length > 7
                onSent: talk.connectCodex(url.text, model.text, secret.text)

                Field {
                    id: url
                    placeholderText: "Адрес сервиса, вида https://…/v1. Пусто: родной адрес Codex"
                    onAccepted: strong.send()
                }
                Field {
                    id: model
                    placeholderText: "Модель. Пусто: выберет Codex"
                    onAccepted: strong.send()
                }
                Secret {
                    id: secret
                    placeholderText: "Ключ"
                    onAccepted: strong.send()
                }
                Say {
                    text: "Пока Codex работает, журналы и настройки компьютера видит этот сервис. Домашние папки и диски в обычных местах от него закрыты, это страховка от ошибок, а не стена."
                    font: Kirigami.Theme.smallFont
                    color: root.soft
                }
            }
            KeyCard {
                id: friends
                topic: "club"
                visible: root.clubFeed || root.club
                sign: "finds"
                name: "Клуб"
                said: "Находки автора канала, проверенные руками. Ключ дают в клубе."
                action: "Подключить клуб"
                on: root.club
                filled: pass.text.trim().length > 21
                onSent: talk.start(["club"], pass.text.trim())

                Secret {
                    id: pass
                    placeholderText: "Ключ вида TK-XXXX-XXXX-XXXX-XXXX"
                    onAccepted: friends.send()
                }
            }
        }
    }

    Component {
        id: skills
        ColumnLayout {
            spacing: root.u * 0.7
            Title { text: "Что умеет Тропо" }
            Card {
                Layout.fillHeight: false
                Say { text: "Попробуй первую просьбу. Ты сможешь изменить её перед отправкой." }
                Key {
                    highlighted: true
                    text: root.service ? "Проверь, всё ли в порядке" : "С чего начать?"
                    onClicked: shell.connectSource(root.first)
                }
            }
            Facts {
                Fact {
                    sign: "say"
                    name: "Скажи, что сломалось"
                    said: "Обычными словами: «пропал звук», «не печатает». Он найдёт причину и попробует починить."
                }
                Fact {
                    sign: "undo"
                    name: "Любое изменение можно отменить"
                    said: "В окне Тропо видны все его шаги. Не понравился шаг, нажми «Отменить этот шаг»."
                }
                Fact {
                    sign: "finds"
                    name: "Находки"
                    said: root.feed || root.club ? "На рабочем столе справа: бесплатные нейросети, пробные периоды и раздачи. Обновляются сами."
                        : "В разработке."
                }
                Fact {
                    sign: "boot"
                    name: "Если не загружается"
                    said: "В меню загрузки зайди в snapshots и выбери снимок: система откроется такой, какой была. Вернуть её насовсем: sudo tropo rollback и номер снимка."
                }
            }
        }
    }
}
