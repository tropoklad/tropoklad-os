import QtQuick
import QtQuick.Controls as QQC
import QtTest
import "../../src/desktop/pet" as Pet

Item {
    id: scene
    width: 960
    height: 680

    property var taskRows: []
    property int openedModels: 0
    property int closedModels: 0
    property int reads: 0
    readonly property string answer: ("Проверка длинного ответа, перенос слов и прокрутка. ".repeat(60)
        + "Эти последние слова должны быть видны полностью.")

    function own(box, minimized = false) {
        return {app: "tropoklad.qml", window: true, minimized: minimized, geometry: box};
    }

    Rectangle {
        id: card
        width: 480
        height: 460
        color: "#22282b"
        anchors.centerIn: parent
        QQC.ScrollView {
            id: scroll
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 12 }
            height: 156
            contentWidth: availableWidth
            clip: true
            QQC.TextArea {
                id: textArea
                readOnly: true
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                background: null
                color: "white"
                text: scene.answer
            }
        }
        Pet.Desk {
            id: pet
            anchors { right: parent.right; bottom: parent.bottom }
            width: 256
            height: 144
            mood: "work"
            said: "Проверяю"
            visible: gate.raised
        }
    }

    Pet.LayerGate {
        id: gate
        busy: false
        overlay: Qt.rect(1200, 750, 256, 144)
        roles: ({app: "app", launcher: "launcher", window: "window", minimized: "minimized", geometry: "geometry"})
        taskSource: Component {
            QtObject {
                objectName: "mockTasks"
                readonly property var rows: scene.taskRows
                readonly property int count: rows.length
                signal dataChanged
                onRowsChanged: dataChanged()
                function index(row, column) { return row; }
                function data(row, role) {
                    scene.reads += 1;
                    return rows[row]?.[role];
                }
                Component.onCompleted: scene.openedModels += 1
                Component.onDestruction: scene.closedModels += 1
            }
        }
    }

    TestCase {
        name: "PetOverlap"
        when: windowShown
        function init() {
            gate.busy = false;
            gate.important = false;
            gate.overlay = Qt.rect(1200, 750, 256, 144);
            scene.taskRows = [];
            tryVerify(() => !findChild(gate, "mockTasks"));
        }

        function cleanup() {
            gate.busy = false;
            gate.important = false;
        }

        function test_width_data() {
            return [480, 640, 960].map(width => ({tag: String(width), width: width}));
        }

        function test_width(row) {
            card.width = row.width;
            scene.taskRows = [scene.own(Qt.rect(1455 - row.width, 500, row.width, 400))];
            gate.busy = true;
            wait(350);
            verify(!gate.raised);
            verify(!pet.visible);
            tryVerify(() => scroll.contentItem.contentHeight > scroll.contentItem.height);
            tryCompare(textArea, "width", scroll.availableWidth);
            const view = scroll.contentItem;
            view.contentY = view.contentHeight - view.height;
            const last = textArea.positionToRectangle(textArea.text.length - 1);
            const inView = textArea.mapToItem(view, last.x, last.y);
            verify(inView.x >= 0 && inView.x < view.width);
            verify(inView.y >= -1 && inView.y + last.height <= view.height + 2);
            // Край окна сдвинут ровно за границу слоя — снова можно показать.
            scene.taskRows = [scene.own(Qt.rect(1200 - row.width, 500, row.width, 400))];
            tryCompare(gate, "raised", true, 1200);
        }

        function test_activity_and_minimized() {
            const opened = scene.openedModels;
            const closed = scene.closedModels;
            const reads = scene.reads;
            scene.taskRows = [scene.own(Qt.rect(1190, 700, 600, 400))];
            wait(400);
            compare(scene.reads, reads);
            compare(scene.openedModels, opened);
            gate.busy = true;
            tryCompare(scene, "openedModels", opened + 1);
            wait(350);
            verify(!gate.raised);
            scene.taskRows = [scene.own(Qt.rect(1190, 700, 600, 400), true)];
            tryCompare(gate, "raised", true);
            gate.busy = false;
            verify(!gate.raised);
            tryCompare(scene, "closedModels", closed + 1);
            const idleReads = scene.reads;
            scene.taskRows = [scene.own(Qt.rect(1190, 700, 600, 400))];
            wait(400);
            compare(scene.reads, idleReads);
        }

        function test_other_app_and_multiple_windows() {
            const other = {app: "another", title: "Тропо", window: true, minimized: false,
                           geometry: Qt.rect(1190, 700, 600, 400)};
            const launcher = {app: "tropoklad.qml", window: false, geometry: other.geometry};
            scene.taskRows = [other, launcher, scene.own(Qt.rect(100, 100, 480, 400))];
            gate.busy = true;
            tryCompare(gate, "raised", true);
            // Вторая задача той же программы действительно перекрывает.
            const identified = {app: "qml", launcher: "applications:tropoklad.qml.desktop",
                                window: true, minimized: false, geometry: other.geometry};
            scene.taskRows = scene.taskRows.concat([identified]);
            tryCompare(gate, "raised", false);
            scene.taskRows = [other, launcher];
            tryCompare(gate, "raised", true);
        }

        function test_important() {
            scene.taskRows = [scene.own(Qt.rect(1190, 700, 600, 400))];
            gate.busy = true;
            wait(350);
            verify(!gate.raised);
            gate.important = true;
            verify(gate.raised);
            tryVerify(() => !findChild(gate, "mockTasks"));
            gate.important = false;
            wait(350);
            verify(!gate.raised);
        }

        function test_unknown_geometry() {
            scene.taskRows = [scene.own(Qt.rect(0, 0, 0, 0))];
            gate.busy = true;
            wait(700);
            verify(!gate.raised);
            tryCompare(gate, "raised", true, 700);
            scene.taskRows = [scene.own(Qt.rect(1190, 700, 600, 400))];
            tryCompare(gate, "raised", false);
            scene.taskRows = [scene.own(Qt.rect(0, 0, 0, 0))];
            wait(700);
            verify(!gate.raised);
            tryCompare(gate, "raised", true, 700);
        }

        function test_drag_quiet_period() {
            gate.busy = true;
            tryCompare(gate, "raised", true);
            for (let i = 0; i < 5; ++i) {
                scene.taskRows = [scene.own(Qt.rect(1190 + i, 700, 600, 400))];
                wait(100);
                verify(gate.raised);
            }
            tryCompare(gate, "raised", false, 800);
            for (let i = 0; i < 5; ++i) {
                scene.taskRows = [scene.own(Qt.rect(100 - i, 100, 480, 400))];
                wait(100);
                verify(!gate.raised);
            }
            tryCompare(gate, "raised", true, 800);
        }

        function test_fullscreen_two_monitors_and_offscreen() {
            // Левый экран 1920x1080 логических пикселей (200%), правый 1280x900 (150%).
            // Прямоугольники модели и слоя в одной логической системе, масштаб не множим.
            gate.overlay = Qt.rect(-300, 800, 280, 160);
            scene.taskRows = [scene.own(Qt.rect(0, 0, 1280, 900))];
            gate.busy = true;
            tryCompare(gate, "raised", true);
            scene.taskRows = [scene.own(Qt.rect(-1920, 0, 1920, 1080))];
            tryCompare(gate, "raised", false);
            scene.taskRows = [scene.own(Qt.rect(-170, 830, 480, 460))];
            verify(!gate.raised); // окно частично вне экрана, пересечение всё равно есть
            wait(350);
            verify(!gate.raised);
            // Фильтр активного стола в TasksModel удаляет окно из списка ровно так.
            scene.taskRows = [];
            tryCompare(gate, "raised", true);
        }
    }
}
