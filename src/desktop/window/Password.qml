pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

QQC.ToolBar {
    id: bar
    required property Talk conversation
    readonly property bool waiting: conversation.authToken !== ""
    property Item before: null      // кому вернуть ввод после предупреждения
    visible: waiting || conversation.password !== ""
    Shortcut {
        enabled: bar.waiting
        sequence: "Escape"
        onActivated: bar.conversation.answerAuth(false)
        onActivatedAmbiguously: bar.conversation.answerAuth(false)
    }
    Connections {
        target: bar.conversation
        function onAuthTokenChanged() {
            if (bar.waiting) {
                bar.before = bar.Window.activeFocusItem;
                cancel.forceActiveFocus(Qt.TabFocusReason);
            } else if (bar.before) {
                bar.before.forceActiveFocus();
                bar.before = null;
            }
        }
    }
    contentItem: RowLayout {
        QQC.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: bar.waiting ? bar.conversation.authWarning : "Жду пароль. Его окно может быть под этим"
        }
        QQC.Button {
            visible: bar.waiting
            enabled: !bar.conversation.authResponding
            text: "Всё равно попробовать"
            Keys.onShortcutOverride: event => { if (bar.waiting && event.key === Qt.Key_Escape) event.accepted = true; }
            Keys.onEscapePressed: bar.conversation.answerAuth(false)
            onClicked: bar.conversation.answerAuth(true)
        }
        QQC.Button {
            id: cancel
            enabled: !bar.waiting || !bar.conversation.authResponding
            text: "Отменить"
            Keys.onShortcutOverride: event => { if (bar.waiting && event.key === Qt.Key_Escape) event.accepted = true; }
            Keys.onEscapePressed: if (bar.waiting) bar.conversation.answerAuth(false)
            onClicked: bar.waiting ? bar.conversation.answerAuth(false) : bar.conversation.cancelPassword()
        }
    }
}
