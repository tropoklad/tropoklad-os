import QtQuick
import QtTest
import org.kde.kirigami as Kirigami
import "../../src/desktop/pet" as Pet

Item {
    id: scene
    width: 1920
    height: 1080
    property int petAttempts: 0
    property int findsAttempts: 0
    property bool animateMoves: false

    component ShortDropBehavior: Behavior {
        enabled: scene.animateMoves
        NumberAnimation { duration: Kirigami.Units.shortDuration; easing.type: Easing.InOutQuad }
    }

    Item {
        id: grid
        width: 1920
        height: 1028
        property string configKey: "100"
        property bool relayoutLock: false
        property bool editMode: false
        property int cellWidth: 16
        property int cellHeight: 16

        function itemIsManaged(item) { return item.managed; }
        function overlaps(x,y,w,h, item) {
            return x < item.x+item.width && item.x < x+w
                && y < item.y+item.height && item.y < y+h;
        }
        function isRectAvailable(x,y,w,h) {
            return x >= 0 && y >= 0 && x+w <= width && y+h <= height
                && (!pet.managed || !overlaps(x,y,w,h,pet))
                && (!finds.managed || !overlaps(x,y,w,h,finds));
        }
        function positionItem(item) {
            if (item === pet) scene.petAttempts++;
            else if (item === finds) scene.findsAttempts++;
            else throw Error("wrong widget");
            if (isRectAvailable(item.x,item.y,item.width,item.height))
                item.managed = true;
        }

        Item {
            id: pet
            property bool managed: true
            property bool dragActive: false
            property bool editMode: false
            property var layout: grid
            property Item contentItem: petApplet
            ShortDropBehavior on x {}
            ShortDropBehavior on y {}
            Item {
                id: petApplet
                property var plasmoid: ({pluginName: "org.tropoklad.pet"})
                anchors.fill: parent
            }
        }
        Item {
            id: finds
            property bool managed: true
            property bool dragActive: false
            property bool editMode: false
            property var layout: grid
            property Item contentItem: findsApplet
            ShortDropBehavior on x {}
            ShortDropBehavior on y {}
            Item {
                id: findsApplet
                property var plasmoid: ({pluginName: "org.tropoklad.finds"})
                anchors.fill: parent
            }
        }
    }

    Component { id: petProbe; Pet.PlacementRepair { applet: petApplet } }
    Component {
        id: findsProbe
        Pet.PlacementRepair {
            applet: findsApplet
            widgetName: "Находок"
            allowShrink: true
            minimumWidth: 360
            minimumHeight: 324
            petFirst: true
        }
    }

    TestCase {
        name: "FindPlacement"
        when: windowShown
        property var petRepair
        property var findsRepair

        function put(item,x,y,w,h,managed) {
            item.x = x; item.y = y; item.width = w; item.height = h; item.managed = managed;
        }
        function rect(item) { return [item.x,item.y,item.width,item.height]; }
        function assertBoth() {
            verify(pet.managed && finds.managed);
            for (const item of [pet,finds]) {
                verify(item.x >= 0 && item.y >= 0);
                verify(item.x+item.width <= grid.width && item.y+item.height <= grid.height);
            }
            verify(!grid.overlaps(pet.x,pet.y,pet.width,pet.height,finds));
        }
        function init() {
            scene.animateMoves = false;
            scene.petAttempts = 0;
            scene.findsAttempts = 0;
            grid.width = 1920; grid.height = 1028; grid.configKey = "100";
            put(pet,1360,688,528,304,true);
            put(finds,1472,80,416,592,true);
            petRepair = petProbe.createObject(scene);
            findsRepair = findsProbe.createObject(scene);
            verify(petRepair && findsRepair);
        }
        function cleanup() {
            petRepair.destroy(); findsRepair.destroy();
            scene.animateMoves = false;
        }
        function scale200() {
            grid.width = 960; grid.height = 488; grid.configKey = "200";
        }

        function test_direct_100_to_200() {
            // Реальный прямой переход: Находки KDE разместила сама.
            scale200();
            pet.managed = false;
            put(finds,544,0,416,480,true);
            scene.animateMoves = true;
            tryCompare(scene,"petAttempts",1,3000);
            tryCompare(findsRepair,"armed",false,5000);
            assertBoth();
            compare(rect(pet),[16,176,528,304]);
            compare(rect(finds),[544,0,416,480]);
            compare(scene.findsAttempts,0);
        }

        function test_via_150_no_room_preserve_pet() {
            grid.width = 1280; grid.height = 668; grid.configKey = "150";
            pet.managed = false;
            put(finds,864,80,416,576,true);
            tryCompare(scene,"petAttempts",1,3000);
            compare(rect(pet),[336,352,528,304]);
            scale200();
            // При переходе через 150% KDE сохранила размер и место из замера автора.
            put(pet,336,192,528,288,true);
            finds.managed = false;
            tryCompare(findsRepair,"armed",false,5000);
            compare(scene.petAttempts,1);
            compare(scene.findsAttempts,0);
            compare(rect(pet),[336,192,528,288]);
            compare(rect(finds),[864,80,416,576]);
            verify(!finds.managed);
            // На 100% сама Plasma вернула записанную геометрию, вмешиваться нельзя.
            grid.width = 1920; grid.height = 1028; grid.configKey = "100";
            put(pet,1360,688,528,304,true);
            put(finds,1472,80,416,592,true);
            tryCompare(findsRepair,"armed",false,5000);
            assertBoth();
            compare(scene.findsAttempts,0);
            compare(scene.petAttempts,1);
        }

        function test_shrink_only_own_item() {
            scale200();
            put(pet,432,192,528,288,true);
            put(finds,864,80,416,576,false);
            scene.animateMoves = true;
            tryCompare(scene,"findsAttempts",1,6000);
            assertBoth();
            compare(rect(pet),[432,192,528,288]);
            compare(rect(finds),[16,0,416,480]);
            compare(scene.petAttempts,0);
        }

        function test_pet_first_both_unassigned() {
            scale200();
            pet.managed = false;
            put(finds,864,80,416,576,false);
            scene.animateMoves = true;
            tryCompare(scene,"petAttempts",1,3000);
            compare(scene.findsAttempts,0);
            tryCompare(scene,"findsAttempts",1,6000);
            assertBoth();
            compare(rect(pet),[432,176,528,304]);
            compare(rect(finds),[16,0,416,480]);
        }
    }
}
