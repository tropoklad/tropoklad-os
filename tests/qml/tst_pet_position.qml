import QtQuick
import QtTest
import "../../src/desktop/pet" as Pet

Item {
    id: scene
    width: 800
    height: 600

    property bool busy: false
    property rect bounds: Qt.rect(0, 0, 0, 0)
    // Прежнее выражение: координаты промежуточного родителя не читаются.
    readonly property point legacyAt: place.parent
        ? place.parent.mapToItem(null, place.x + here.x, place.y + here.y) : Qt.point(0, 0)
    readonly property bool aboveVisible: position.ready && gate.raised

    Item {
        id: desktopContainer
        x: 120
        y: 170
        width: 400
        height: 250
        Item {
            id: body
            x: 8
            y: 8
            width: parent.width - 16
            height: parent.height - 16
            Item {
                id: place
                width: parent.width
                height: parent.height
                Rectangle {
                    id: here
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    width: 256
                    height: 144
                    visible: !scene.aboveVisible
                }
            }
        }
    }
    Item {
        id: otherContainer
        x: 60
        y: 70
        width: 400
        height: 250
    }
    Pet.OverlayPosition {
        id: position
        desk: here
        screenBounds: scene.bounds
    }
    Pet.LayerGate {
        id: gate
        busy: scene.busy && position.ready
        overlay: position.globalRect
        roles: ({})
        taskSource: Component { QtObject { readonly property int count: 0 } }
    }

    TestCase {
        name: "PetPosition"
        when: windowShown

        function checkRect() {
            const p = here.mapToGlobal(0, 0);
            compare(position.globalRect, Qt.rect(p.x, p.y, here.width, here.height));
            compare(gate.overlay, position.globalRect);
            compare(position.margin, Qt.point(p.x - scene.bounds.x, p.y - scene.bounds.y));
        }

        function init() {
            scene.busy = false;
            place.parent = body;
            desktopContainer.x = 120;
            desktopContainer.y = 170;
            desktopContainer.width = 400;
            desktopContainer.height = 250;
            const p = scene.mapToGlobal(0, 0);
            scene.bounds = Qt.rect(p.x, p.y, 800, 600);
            tryCompare(position, "ready", true);
            checkRect();
        }

        function cleanup() {
            scene.busy = false;
        }

        function test_startup_busy_late_ancestor() {
            scene.busy = true;
            const formerY = position.globalRect.y;
            const legacyY = scene.legacyAt.y;
            // Поздняя раскладка рабочего стола: координаты place и here не менялись.
            desktopContainer.y += 52;
            compare(scene.legacyAt.y, legacyY);
            verify(!position.ready);
            verify(!scene.aboveVisible);
            tryCompare(position, "ready", true);
            checkRect();
            compare(position.globalRect.y, formerY + 52);
            tryCompare(scene, "aboveVisible", true);
            verify(!here.visible);
            // Скрытие нижнего рисунка из-за поднятия слоя не портит геометрию.
            checkRect();
        }

        function test_drag_and_manual_position() {
            scene.busy = true;
            tryCompare(scene, "aboveVisible", true);
            for (let i=0; i<5; ++i) {
                desktopContainer.x += 8;
                wait(40);
                verify(!scene.aboveVisible);
                verify(here.visible);
            }
            tryCompare(position, "ready", true);
            checkRect();
            compare(desktopContainer.x, 160);
            tryCompare(scene, "aboveVisible", true);
            // Переход на другого родителя без изменения собственных x/y place.
            place.parent = otherContainer;
            verify(!scene.aboveVisible);
            tryCompare(position, "ready", true);
            checkRect();
        }

        function test_other_origin_and_bounds() {
            const p = scene.mapToGlobal(0, 0);
            scene.bounds = Qt.rect(p.x - 300, p.y - 100, 1200, 750);
            tryCompare(position, "ready", true);
            checkRect();
            // При новом масштабе/размере десктоп ещё не разложил виджеты.
            scene.busy = true;
            tryCompare(scene, "aboveVisible", true);
            scene.bounds = Qt.rect(p.x, p.y, 480, 300);
            verify(!position.ready);
            verify(!scene.aboveVisible);
            verify(here.visible);
            wait(1100); // таймер неизвестного окна из LayerGate не поднимает слой
            verify(!scene.aboveVisible);
            // В реальном Plasma нижнее размещение проверяется отдельным пробником.
            desktopContainer.x = 0;
            desktopContainer.y = 0;
            tryCompare(position, "ready", true);
            checkRect();
            tryCompare(scene, "aboveVisible", true);
        }

        function test_invalid_rotation_and_size() {
            desktopContainer.rotation = 15;
            verify(!position.ready);
            desktopContainer.rotation = 0;
            tryCompare(position, "ready", true);
            checkRect();
            scene.bounds = Qt.rect(0, 0, 0, 0);
            verify(!position.ready);
        }
    }
}
