// Не заслоняем собственное окно. Модель задач нужна только во время работы.
import QtQuick

Item {
    id: gate

    required property bool busy
    required property rect overlay
    required property Component taskSource
    required property var roles
    property bool important: false
    readonly property bool raised: busy && (important || allowed)
    property bool allowed: false
    property bool ready: false
    property string snapshot: ""
    property string pending: "unknown"

    function isTropo(app, launcher): bool {
        return app === "tropoklad.qml" || app === "tropoklad.qml.desktop"
            || String(launcher) === "applications:tropoklad.qml.desktop";
    }

    function valid(box): bool {
        return box !== null && box !== undefined && Number.isFinite(box.x) && Number.isFinite(box.y)
            && Number.isFinite(box.width) && Number.isFinite(box.height) && box.width > 0 && box.height > 0;
    }

    function intersects(a: rect, b: rect): bool {
        return a.x < b.x + b.width && b.x < a.x + a.width
            && a.y < b.y + b.height && b.y < a.y + a.height;
    }

    function refresh() {
        if (!ready || !busy || important)
            return;
        const model = watcher.item;
        let unknown = !model || !valid(overlay);
        let overlap = false;
        const boxes = [];
        if (model) {
            for (let i = 0; i < model.count; ++i) {
                const at = model.index(i, 0);
                if (!model.data(at, roles.window) || model.data(at, roles.minimized)
                        || !isTropo(model.data(at, roles.app), model.data(at, roles.launcher)))
                    continue;
                const box = model.data(at, roles.geometry);
                if (!valid(box)) {
                    unknown = true;
                    boxes.push(null);
                } else {
                    boxes.push([box.x, box.y, box.width, box.height]);
                    if (valid(overlay) && intersects(overlay, box))
                        overlap = true;
                }
            }
        }
        // Не сбрасываем задержку из-за изменений чужих окон или значков.
        const next = overlap ? "overlap" : unknown ? "unknown" : "clear";
        const key = JSON.stringify([next, overlay.x, overlay.y, overlay.width, overlay.height, boxes]);
        if (snapshot === key)
            return;
        snapshot = key;
        if (next === "unknown") {
            settle.stop();
            if (pending !== "unknown" || (!unknownWait.running && !allowed))
                unknownWait.start();
        } else {
            unknownWait.stop();
            settle.restart();                     // только после остановки перемещения
        }
        pending = next;
    }

    function reset() {
        settle.stop();
        unknownWait.stop();
        snapshot = "";
        pending = "unknown";
        allowed = false;
        if (busy && !important) {
            unknownWait.start();
            Qt.callLater(refresh);
        }
    }

    Component.onCompleted: { ready = true; reset(); }
    onBusyChanged: if (ready) reset()
    onImportantChanged: if (ready) reset()
    onOverlayChanged: refresh()

    Loader {
        id: watcher
        active: gate.busy && !gate.important
        sourceComponent: gate.taskSource
        onLoaded: gate.refresh()
    }
    Connections {
        target: watcher.item
        ignoreUnknownSignals: true
        function onCountChanged() { gate.refresh(); }
        function onDataChanged() { gate.refresh(); }
        function onModelReset() { gate.refresh(); }
        function onRowsInserted() { gate.refresh(); }
        function onRowsRemoved() { gate.refresh(); }
        function onLayoutChanged() { gate.refresh(); }
    }
    Timer {
        id: settle
        interval: 300
        onTriggered: gate.allowed = gate.pending === "clear"
    }
    Timer {
        id: unknownWait
        interval: 1000
        onTriggered: gate.allowed = true           // отсутствие геометрии не должно прятать Малыша навсегда
    }
}
