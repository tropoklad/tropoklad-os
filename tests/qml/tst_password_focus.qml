import QtQuick
import QtQuick.Controls as QQC
import QtTest
import "../../src/desktop/window" as Assistant

Item {
    width: 640
    height: 480

    Assistant.Talk {
        id: talk
        property var sent: []
        function send(command: string, file: string, text: string) {
            sent.push(command);
        }
    }

    // Как в main.qml: поле внутри страницы, панель пароля отдельно.
    FocusScope {
        id: page
        anchors { top: parent.top; left: parent.left; right: parent.right; bottom: bar.top }
        focus: true
        QQC.TextField {
            id: goal
            focus: true
            enabled: !talk.busy
            placeholderText: "Что сделать или что сломалось?"
        }
    }
    Assistant.Password {
        id: bar
        anchors { bottom: parent.bottom; left: parent.left; right: parent.right }
        conversation: talk
    }

    TestCase {
        name: "PasswordFocus"
        when: windowShown
        function init() {
            talk.finish("", false);
            talk.sent = [];
            goal.clear();
            goal.forceActiveFocus();
            tryCompare(goal, "activeFocus", true);
        }
        function cleanup() {
            talk.finish("", false);
        }
        function test_return_data() {
            return [{tag: "escape", attempt: false}, {tag: "try_and_refuse", attempt: true}];
        }
        function test_return(row) {
            talk.start(["fix", "--lines"], "");
            verify(!goal.enabled);
            talk.hear('{"running":true}\n{"auth_warning":"Осталась одна попытка.","auth_token":"12-34"}');
            const items = Array.from(bar.contentItem.children);
            const cancel = items.find(item => item.text === "Отменить");
            const attempt = items.find(item => item.text === "Всё равно попробовать");
            tryCompare(cancel, "activeFocus", true);
            if (row.attempt) {
                keyClick(Qt.Key_Tab, Qt.ShiftModifier);
                tryCompare(attempt, "activeFocus", true);
                keyClick(Qt.Key_Space);
                compare(talk.sent[1], talk.helper + " auth-answer 12-34 try");
                talk.hear('{"running":true,"password":"56-78"}');
                verify(bar.visible && !talk.authToken);
                talk.hear('{"fail":126}\n{"over":true}');
                compare(talk.result, "Без пароля ничего не меняю.");
            } else {
                keyClick(Qt.Key_Escape);
                compare(talk.sent[1], talk.helper + " auth-answer 12-34 cancel");
                talk.hear('{"end":"По твоему решению ничего не менял."}\n{"over":true}');
            }
            verify(!bar.visible && goal.enabled);
            keyClick(Qt.Key_A);
            compare(goal.text.toLowerCase(), "a");
        }
    }
}
