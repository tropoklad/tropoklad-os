// Одна геометрия для верхнего слоя и проверки перекрытия. Все размеры логические.
import QtQuick
import QtQuick.Window

Item {
    id: position

    required property Item desk
    property bool important: false
    readonly property var sourceWindow: desk ? desk.Window.window : null
    property rect screenBounds: desk
        ? Qt.rect(desk.Screen.virtualX, desk.Screen.virtualY, desk.Screen.width, desk.Screen.height)
        : Qt.rect(0, 0, 0, 0)
    readonly property string screenKey: desk ? desk.Screen.name + ":" + desk.Screen.devicePixelRatio : ""
    readonly property rect candidate: measure()
    readonly property rect globalRect: ready ? candidate : Qt.rect(0, 0, 0, 0)
    readonly property point margin: ready
        ? Qt.point(globalRect.x - screenBounds.x, globalRect.y - screenBounds.y) : Qt.point(0, 0)
    property bool ready: false
    property bool complete: false

    function measure(): rect {
        const empty = Qt.rect(0, 0, 0, 0);
        const w = sourceWindow;
        if (!desk || !desk.parent || !w || !w.width || !w.height
                || !desk.width || !desk.height || !screenBounds.width || !screenBounds.height)
            return empty;
        // mapToGlobal не подписывает binding на перемещения предков. Читаем
        // их геометрию прямо, чтобы отследить и позднюю раскладку Plasma.
        if (!Number.isFinite(w.x) || !Number.isFinite(w.y))
            return empty;
        for (let p = desk; p; p = p.parent) {
            if (!Number.isFinite(p.x) || !Number.isFinite(p.y)
                    || !Number.isFinite(p.width) || !Number.isFinite(p.height)
                    || p.scale !== 1 || p.rotation !== 0)
                return empty;
        }
        const top = desk.mapToGlobal(0, 0);
        const right = desk.mapToGlobal(desk.width, 0);
        const bottom = desk.mapToGlobal(0, desk.height);
        if (!Number.isFinite(top.x) || !Number.isFinite(top.y)
                || Math.abs(right.x - top.x - desk.width) > 1 || Math.abs(right.y - top.y) > 1
                || Math.abs(bottom.y - top.y - desk.height) > 1 || Math.abs(bottom.x - top.x) > 1)
            return empty;
        const box = Qt.rect(top.x, top.y, desk.width, desk.height);
        const s = screenBounds;
        if (box.width > s.width || box.height > s.height)
            return empty;
        // Напоминание или голос важнее точного совпадения с нижним слоем:
        // даже потерянный за экраном рисунок показываем целиком.
        if (important)
            return Qt.rect(Math.max(s.x, Math.min(box.x, s.x + s.width - box.width)),
                           Math.max(s.y, Math.min(box.y, s.y + s.height - box.height)),
                           box.width, box.height);
        if (box.x < s.x || box.y < s.y || box.x + box.width > s.x + s.width
                || box.y + box.height > s.y + s.height)
            return empty;
        return box;
    }

    function changed() {
        ready = false;
        settle.stop();
        if (complete && candidate.width > 0 && candidate.height > 0)
            settle.restart();
    }

    Component.onCompleted: { complete = true; changed(); }
    onCandidateChanged: changed()
    onScreenBoundsChanged: changed()
    onScreenKeyChanged: changed()
    onSourceWindowChanged: changed()

    Timer {
        id: settle
        interval: 150
        onTriggered: position.ready = position.candidate.width > 0 && position.candidate.height > 0
    }
}
