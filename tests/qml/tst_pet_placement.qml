import QtQuick
import QtTest
import org.kde.kirigami as Kirigami
import "../../src/desktop/pet" as Pet

Item {
    id: scene
    width: 1920
    height: 1080

    property bool room: true
    property bool accepts: true
    property int attempts: 0
    property bool animateMoves: false

    // Тот же Behavior, что в desktopcontainment Plasma 6.8.4.
    component ShortDropBehavior: Behavior {
        enabled: scene.animateMoves
        NumberAnimation { duration: Kirigami.Units.shortDuration; easing.type: Easing.InOutQuad }
    }

    Item {
        id: grid
        width: 1920
        height: 1028
        property string configKey: "ItemGeometries-1920x1080"
        property bool relayoutLock: false
        property bool editMode: false
        property int cellWidth: 16
        property int cellHeight: 16
        function itemIsManaged(item) { return item === petContainer && item.managed; }
        function isRectAvailable(x, y, w, h) {
            return scene.room && x >= 0 && y >= 0 && x + w <= width && y + h <= height
                && !(x < finds.x + finds.width && finds.x < x + w
                     && y < finds.y + finds.height && finds.y < y + h);
        }
        function positionItem(item) {
            scene.attempts++;
            if (scene.accepts && item === petContainer && isRectAvailable(item.x,item.y,item.width,item.height))
                item.managed = true;
        }

        Rectangle {
            id: finds
            x: 1472
            y: 80
            width: 416
            height: 592
        }
        Item {
            id: petContainer
            x: 1360
            y: 688
            width: 528
            height: 304
            property bool managed: true
            property bool dragActive: false
            property bool editMode: false
            property Item contentItem: pet
            property var layout: grid
            ShortDropBehavior on x {}
            ShortDropBehavior on y {}
            Item { id: pet; anchors.fill: parent }
        }
        Item {
            id: foreign
            x: 1360
            y: 688
            width: 528
            height: 304
            property var layout: grid
            property Item contentItem: null
            Item { id: stranger; anchors.fill: parent }
        }
    }

    Component { id: probe; Pet.PlacementRepair { applet: pet } }
    Component { id: foreignProbe; Pet.PlacementRepair { applet: stranger } }

    TestCase {
        name: "PetPlacement"
        when: windowShown
        property var repair

        function init() {
            if (repair) { repair.destroy(); repair = null; }
            scene.animateMoves = false;
            scene.room = true;
            scene.accepts = true;
            scene.attempts = 0;
            grid.width = 1920;
            grid.height = 1028;
            grid.configKey = "ItemGeometries-1920x1080";
            grid.relayoutLock = false;
            grid.editMode = false;
            finds.x = 1472; finds.y = 80; finds.height = 592;
            petContainer.x = 1360; petContainer.y = 688;
            petContainer.managed = true;
            petContainer.dragActive = false;
            petContainer.editMode = false;
            repair = probe.createObject(scene);
            verify(repair);
            tryCompare(repair, "armed", false);
            compare(scene.attempts, 0);
        }

        function cleanup() {
            if (repair) { repair.destroy(); repair = null; }
            scene.animateMoves = false;
        }

        function scale150() {
            grid.width = 1280; grid.height = 668;
            grid.configKey = "ItemGeometries-1280x720";
            finds.x = 864; finds.y = 80; finds.height = 576;
        }

        function assertRestored() {
            verify(petContainer.managed);
            verify(grid.isRectAvailable(petContainer.x,petContainer.y,petContainer.width,petContainer.height));
            compare(petContainer.width,528);
            compare(petContainer.height,304);
        }

        function test_first_scale_and_return() {
            scale150();
            // Реальный лог владельца: сразу managed=true, через миг false.
            wait(120);
            petContainer.managed = false;
            tryCompare(scene, "attempts", 1, 1500);
            assertRestored();
            compare(petContainer.x, 336);
            compare(petContainer.y, 352);
            compare(finds.x, 864);
            compare(finds.y, 80);
            // 200 %: пусть Plasma снова оставила старый/недопустимый rect.
            grid.width = 960; grid.height = 488;
            grid.configKey = "ItemGeometries-960x540";
            finds.x = 544; finds.y = 0; finds.height = 480;
            petContainer.x = 1360; petContainer.y = 688; petContainer.managed = false;
            tryCompare(scene, "attempts", 2, 1500);
            assertRestored();
            compare(petContainer.x,16);
            compare(petContainer.y,176);
            compare(finds.x,544);
            // Возврат: восстановлен ранее сохранённый rect; не вмешиваемся.
            grid.width = 1920; grid.height = 1028;
            grid.configKey = "ItemGeometries-1920x1080";
            petContainer.x = 1360; petContainer.y = 688;
            petContainer.managed = true;
            tryCompare(repair, "armed", false);
            compare(scene.attempts,2);
            compare(petContainer.x,1360);
            compare(petContainer.y,688);
        }

        function test_animated_arrival_and_return() {
            scene.animateMoves = true;
            scale150();
            petContainer.managed = false;
            tryCompare(scene,"attempts",1,3000);
            assertRestored();
            compare(petContainer.x,336);
            compare(petContainer.y,352);
            // Теперь раскладка отказалась; возвращаемся тоже через Behavior.
            scene.animateMoves = false;
            petContainer.x = 1360; petContainer.y = 688; petContainer.managed = false;
            scene.animateMoves = true;
            scene.accepts = false;
            grid.configKey = "ItemGeometries-1280x720-refused";
            tryCompare(scene,"attempts",2,3000);
            tryCompare(petContainer,"x",1360,3000);
            tryCompare(petContainer,"y",688,3000);
            wait(650);
            compare(scene.attempts,2);
        }

        function test_animated_cancel_by_edit() {
            scene.animateMoves = true;
            scale150();
            petContainer.managed = false;
            tryVerify(() => repair.pending !== null, 1500);
            grid.editMode = true;
            wait(600);
            compare(scene.attempts,0);
            compare(repair.pending,null);
            scene.animateMoves = false;
            petContainer.x = 48; petContainer.y = 32; petContainer.managed = true;
            grid.editMode = false;
            tryCompare(repair,"armed",false);
            compare(petContainer.x,48);
            compare(scene.attempts,0);
        }

        function test_animated_cancel_by_transition() {
            scene.animateMoves = true;
            scale150();
            petContainer.managed = false;
            tryVerify(() => repair.pending !== null, 1500);
            grid.relayoutLock = true;
            grid.width = 1920; grid.height = 1028;
            grid.configKey = "ItemGeometries-1920x1080-second";
            scene.animateMoves = false;
            petContainer.x = 1360; petContainer.y = 688; petContainer.managed = true;
            finds.x = 1472; finds.y = 80;
            grid.relayoutLock = false;
            tryCompare(repair,"armed",false);
            compare(scene.attempts,0);
            compare(petContainer.x,1360);
            compare(petContainer.y,688);
        }

        function test_saved_bad_rect_at_startup() {
            repair.destroy(); repair = null;
            scale150();
            petContainer.managed = false;
            repair = probe.createObject(scene);
            tryCompare(scene, "attempts",1);
            assertRestored();
            wait(650);
            compare(scene.attempts,1);
        }

        function test_lock_and_manual_choice() {
            grid.relayoutLock = true;
            scale150();
            petContainer.managed = false;
            wait(700);
            compare(scene.attempts,0);
            petContainer.dragActive = true;
            grid.relayoutLock = false;
            wait(700);
            compare(scene.attempts,0);
            // Положение, выбранное человеком, уже помещается.
            petContainer.x = 48; petContainer.y = 32;
            petContainer.managed = true;
            petContainer.dragActive = false;
            tryCompare(repair, "armed",false);
            compare(petContainer.x,48);
            compare(petContainer.y,32);
            compare(scene.attempts,0);
            // Не новая раскладка: не преследуем перемещение пользователя.
            petContainer.x = 2000;
            petContainer.managed = false;
            wait(650);
            compare(scene.attempts,0);
        }

        function test_managed_or_refused() {
            scale150();
            // Даже за краем, пока сама раскладка считает его назначенным, не вмешиваемся.
            tryCompare(repair, "armed",false);
            compare(scene.attempts,0);
            grid.configKey = "ItemGeometries-1280x720-new-screen";
            petContainer.managed = false;
            scene.accepts = false;
            tryCompare(scene, "attempts",1);
            tryCompare(petContainer,"x",1360);
            tryCompare(petContainer,"y",688);
            wait(650);
            compare(scene.attempts,1);
        }

        function test_no_room_or_unknown_container() {
            scale150();
            petContainer.managed = false;
            scene.room = false;
            tryCompare(repair, "armed",false);
            compare(scene.attempts,0);
            compare(petContainer.x,1360);
            compare(petContainer.y,688);
            const other = foreignProbe.createObject(scene);
            verify(other);
            compare(other.container,null);
            wait(650);
            compare(scene.attempts,0);
            compare(foreign.x,1360);
            other.destroy();
        }
    }
}
