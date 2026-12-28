import QtQuick
import QtTest
import "../../src/desktop/pet" as Pet

Item {
    id: scene
    width: 800
    height: 600

    property bool busy: false
    property bool important: false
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
        important: scene.important
        screenBounds: scene.bounds
    }
    Pet.LayerGate {
        id: gate
        busy: scene.busy && position.ready
        important: scene.important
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
            scene.important = false;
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
            scene.important = false;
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

        function test_important_at_edge_data() {
            const rows = [];
            for (const n of [1,40,300]) {
                rows.push({tag: "right_" + n, dx: n, dy: 0});
                rows.push({tag: "bottom_" + n, dx: 0, dy: n});
                rows.push({tag: "both_" + n, dx: n, dy: n});
            }
            return rows;
        }

        function test_important_at_edge(data) {
            const p = here.mapToGlobal(0,0);
            const s = scene.bounds;
            if (data.dx) desktopContainer.x += s.x + s.width - p.x - here.width + data.dx;
            if (data.dy) desktopContainer.y += s.y + s.height - p.y - here.height + data.dy;
            scene.busy = true;
            verify(!position.ready);
            verify(!scene.aboveVisible);
            scene.important = true;
            tryCompare(scene, "aboveVisible", true);
            compare(position.globalRect.width, here.width);
            compare(position.globalRect.height, here.height);
            verify(position.globalRect.x >= s.x && position.globalRect.y >= s.y);
            verify(position.globalRect.x + here.width <= s.x + s.width);
            verify(position.globalRect.y + here.height <= s.y + s.height);
            if (data.dx) compare(position.globalRect.x + here.width, s.x + s.width);
            if (data.dy) compare(position.globalRect.y + here.height, s.y + s.height);
            verify(!here.visible);
            scene.important = false;
            verify(!scene.aboveVisible);
            verify(here.visible);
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
