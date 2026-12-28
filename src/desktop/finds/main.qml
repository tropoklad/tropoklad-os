// Виджет «Находки»: показывает то же, что tropo finds, и сообщает о новом.
// Тексты пришли из сети, поэтому выводим их только как простой текст.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.notification
import org.kde.plasma.components as PC
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.extras as Extras
import org.kde.plasma.plasma5support as P5
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    readonly property string command: "tropo finds --json --note -n 200"
    property var finds: []
    property string shown: ""
    property bool loaded: false
    property bool broken: false
    property bool closed: true                     // ленты нет вовсе: на столе не показываемся, появится лента, появимся и мы
    property string note: ""                       // почему пусто или от какого числа список, словами самой команды
    property var known: ({})
    // Все находки отобраны людьми, поэтому сразу видны все. Отдельно только те, что дают ключ агенту.
    property bool keysOnly: false
    readonly property int keys: finds.filter(f => f.connect || f.api).length
    readonly property bool tabs: keys > 0 && keys < finds.length
    property string query: ""
    readonly property var visibleFinds: search(tabs && keysOnly ? finds.filter(f => f.connect || f.api) : finds, query)
    property real now: Date.now() / 1000

    function ago(t: real): string {
        const min = Math.floor((now - t) / 60);
        if (min < 2)
            return "только что";
        if (min < 60)
            return min + " мин назад";
        if (min < 1440)
            return Math.floor(min / 60) + " ч назад";
        return Math.floor(min / 1440) + " дн назад";
    }

    function plain(s: string): string {
        return s.toLowerCase().replace(/ё/g, "е").trim();
    }

    function search(rows: var, input: string): var {
        const words = plain(input).split(/\s+/);        // пустой запрос даёт одно пустое слово, оно есть везде
        return rows.filter(f => {
            const where = plain([f.title, f.note, f.kind].join(" "));
            return words.every(w => where.includes(w));
        });
    }

    function details(f: var): string {
        const out = [];
        // Чего не знаем и что уже сказано строкой выше, не пишем.
        if (f.card !== null && !/карт/i.test(f.note))
            out.push(f.card ? "нужна карта" : "без карты");
        if (!/бесплатн|пробн/i.test(f.note))
            out.push(f.kind);
        if (f.ends)
            out.push("до " + f.ends.split("-").reverse().join("."));
        out.push(f.status);
        if (!f.checked)
            out.push(ago(f.first));
        return out.join(" · ");
    }

    function show(rows: var) {
        // Есть проверенные, значит сообщаем только о них.
        const main = rows.some(f => f.checked) ? rows.filter(f => f.checked) : rows;
        const fresh = main.filter(f => !known[f.url]);
        if (loaded && fresh.length > 0) {
            news.title = fresh.length === 1 ? "Новая находка" : "Новых находок: " + fresh.length;
            news.text = fresh[0].title.replace(/&/g, "&amp;").replace(/</g, "&lt;");
            news.sendEvent();
        }
        main.forEach(f => known[f.url] = true);
        loaded = true;
        // Замена списка сбрасывает прокрутку, поэтому без перемен его не трогаем.
        const look = JSON.stringify(rows.map(f => [f.url, f.title, f.note, f.kind, f.ends, f.card, f.checked, f.confirmed, f.status, f.connect, f.api, f.connected, f.site]));
        if (look !== shown) {
            shown = look;
            finds = rows;
        }
    }

    Plasmoid.icon: "tropo"
    toolTipMainText: "Находки"
    toolTipSubText: finds.length > 0 ? finds[0].title : "Пока пусто"
    toolTipTextFormat: Text.PlainText
    switchWidth: Kirigami.Units.gridUnit * 12
    switchHeight: Kirigami.Units.gridUnit * 10

    P5.DataSource {
        id: shell
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (source !== root.command)
                return;
            root.now = Date.now() / 1000;
            root.broken = data["exit code"] !== 0;
            if (root.broken)
                return;
            try {
                const got = JSON.parse(data.stdout);
                root.note = got.note;
                root.closed = got.closed === true;
                root.show(got.finds);
            } catch (e) {
                root.broken = true;
                console.warn("Находки:", e);
            }
        }
    }

    Timer {
        interval: 60000
        repeat: true
        running: true
        triggeredOnStart: true
        onTriggered: shell.connectSource(root.command)
    }

    Notification {
        id: news
        componentName: "plasma_workspace"
        eventId: "notification"
        iconName: "tropo"
    }

    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    fullRepresentation: Rectangle {
        id: card
        visible: !root.closed || root.broken || Plasmoid.containment.corona?.editMode === true

        readonly property real em: Kirigami.Theme.defaultFont.pixelSize      // крупный шрифт в системе увеличит и карточки

        Layout.minimumWidth: em * 20
        Layout.minimumHeight: em * 18
        Layout.preferredWidth: em * 28
        Layout.preferredHeight: em * 40

        PlacementRepair {
            applet: root
            widgetName: "Находок"
            allowShrink: true
            minimumWidth: card.Layout.minimumWidth
            minimumHeight: card.Layout.minimumHeight
            petFirst: true
        }
        radius: 28
        color: "#f2081c16"
        border.color: "#438b6a"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    implicitWidth: 34
                    implicitHeight: 34
                    radius: 17
                    color: "#164931"
                    Kirigami.Icon {
                        anchors.centerIn: parent
                        width: 22
                        height: 22
                        source: "tropo"
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: "Находки"
                    color: "#e2fff0"
                    font { pixelSize: card.em * 1.4; weight: Font.DemiBold }
                }
                Rectangle {
                    visible: root.visibleFinds.length > 0
                    implicitWidth: total.implicitWidth + 22
                    implicitHeight: total.implicitHeight + 10
                    radius: height / 2
                    color: "#14382a"
                    Text {
                        id: total
                        anchors.centerIn: parent
                        text: root.visibleFinds.length
                        color: "#72efb1"
                        font { family: "JetBrains Mono"; bold: true }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: root.tabs
                spacing: 6

                Repeater {
                    model: ["Все", "С ключом"]
                    delegate: PC.AbstractButton {
                        id: tab

                        required property int index
                        required property string modelData
                        readonly property bool here: root.keysOnly === (index === 1)

                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        padding: 8
                        text: modelData
                        Accessible.role: Accessible.PageTab
                        Accessible.name: text
                        Accessible.selected: here
                        onClicked: root.keysOnly = index === 1
                        background: Rectangle {
                            radius: height / 2
                            color: tab.here ? "#69edac" : tab.hovered ? "#245841" : "#143328"
                            border { width: tab.visualFocus ? 2 : 0; color: "#e2fff0" }
                        }
                        contentItem: Text {
                            text: tab.text
                            color: tab.here ? "#082218" : "#c3e2d2"
                            font.weight: Font.DemiBold
                            horizontalAlignment: Text.AlignHCenter
                        }
                    }
                }
            }

            Kirigami.SearchField {
                id: field
                Layout.fillWidth: true
                visible: root.finds.length > 0
                placeholderText: "Поиск в находках"
                Accessible.name: placeholderText
                color: "#def9eb"
                placeholderTextColor: "#a4c9b7"
                onTextChanged: root.query = text
                background: Rectangle {
                    radius: height / 2
                    color: "#102d23"
                    border.color: field.activeFocus ? "#69edac" : "#35604d"
                    Behavior on border.color { ColorAnimation { duration: 140 } }
                }
            }

            Text {
                Layout.fillWidth: true
                visible: text !== "" && root.finds.length > 0
                text: root.broken ? "Не удалось обновить находки. Показываю прошлый список." : root.note
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: "#e8c07a"
                font.pixelSize: card.em * 0.9
            }

            ListView {
                id: list
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 10
                model: root.visibleFinds
                onModelChanged: positionViewAtBeginning()
                reuseItems: true
                boundsBehavior: Flickable.StopAtBounds
                PC.ScrollBar.vertical: PC.ScrollBar { width: 5 }

                delegate: PC.ItemDelegate {
                    id: row

                    required property var modelData

                    width: list.width - 9
                    padding: 13
                    text: modelData.title
                    onClicked: Qt.openUrlExternally(modelData.site || modelData.url)
                    background: Rectangle {
                        radius: 17
                        color: row.hovered ? "#194431" : "#102d23"
                        border { width: row.visualFocus ? 2 : 1; color: row.hovered || row.visualFocus ? "#55c791" : "#1b4133" }
                        Behavior on color { ColorAnimation { duration: 120 } }
                    }
                    contentItem: ColumnLayout {
                        spacing: 5

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: row.modelData.title
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                maximumLineCount: 3
                                wrapMode: Text.Wrap
                                color: "#def9eb"
                                font { pixelSize: card.em * 1.1; bold: true }
                            }
                            Text {
                                Layout.alignment: Qt.AlignTop
                                text: "↗"
                                color: "#6de7ab"
                                font.pixelSize: card.em * 1.15
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: row.modelData.note
                            textFormat: Text.PlainText
                            visible: text !== ""
                            elide: Text.ElideRight
                            maximumLineCount: 3
                            wrapMode: Text.Wrap
                            color: "#c2d8cd"
                        }
                        Text {
                            Layout.fillWidth: true
                            text: root.details(row.modelData)
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: "#82cca6"
                            font.pixelSize: card.em * 0.85
                        }
                        Text {
                            Layout.fillWidth: true
                            visible: text !== ""
                            text: row.modelData.connect?.warn ? "Осторожно: сервис " + row.modelData.connect.warn : ""
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: "#e8c07a"
                            font.pixelSize: card.em * 0.85
                        }
                        Text {
                            visible: !!row.modelData.connected
                            text: "подключено"
                            color: "#82cca6"
                        }
                        PC.Button {
                            visible: row.modelData.bot && !row.modelData.connected
                            text: "Забрать"
                            Accessible.name: text + " «" + row.modelData.title + "»"
                            onClicked: Qt.openUrlExternally(row.modelData.url)
                        }
                        PC.Button {
                            visible: !row.modelData.bot && !row.modelData.connected && (!!row.modelData.connect || !!row.modelData.api)
                            text: "Подключить"
                            Accessible.name: text + " «" + row.modelData.title + "»"
                            onClicked: {
                                if (row.modelData.api && /^https?:\/\//i.test(row.modelData.url))
                                    Qt.openUrlExternally(row.modelData.url);
                                const link = row.modelData.url.replace(/'/g, "'\\''");
                                shell.connectSource("/usr/lib/tropo/window find '" + link + "'");
                            }
                        }
                    }
                }

                Extras.PlaceholderMessage {
                    anchors.centerIn: parent
                    width: parent.width - Kirigami.Units.gridUnit * 2
                    readonly property bool missed: !root.broken && root.finds.length > 0
                    explanation: missed ? "Попробуй другое слово" : root.broken ? "Попробую снова через минуту. Можно проверить в терминале: tropo finds" : root.note
                    text: missed ? "Ничего не нашлось" : root.broken ? "Список не прочитался" : "Пока пусто"
                    visible: (root.loaded || root.broken) && list.count === 0
                }
            }
        }
    }
}
