pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

QQC.ToolBar {
    id: bar
    required property Talk conversation
    visible: conversation.password !== ""
    contentItem: RowLayout {
        QQC.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: "Жду пароль. Его окно может быть под этим"
        }
        QQC.Button {
            text: "Отменить"
            onClicked: bar.conversation.cancelPassword()
        }
    }
}
