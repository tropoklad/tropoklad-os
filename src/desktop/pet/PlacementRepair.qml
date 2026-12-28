// Plasma 6.8.4 может оставить виджет вне сетки при первом изменении масштаба.
// Просим саму раскладку назначить место только нашему потерянному контейнеру.
import QtQuick
import QtQuick.Window

Item {
    id: repair

    required property Item applet
    readonly property var container: locate()
    readonly property var layout: container ? container.layout : null
    readonly property string transition: layout ? String(layout.configKey) + ":" + applet.Screen.name : ""
    readonly property string geometry: container && layout
        ? [container.x, container.y, container.width, container.height, container.rotation,
           layout.width, layout.height, layout.cellWidth, layout.cellHeight,
           layout.relayoutLock, layout.editMode, container.editMode, container.dragActive].join(":") : ""
    property bool complete: false
    property bool armed: false

    function locate() {
        for (let p = applet; p; p = p.parent) {
            if (p.layout && p.parent === p.layout
                    && (p.contentItem === applet || p.applet === applet)
                    && typeof p.layout.itemIsManaged === "function"
                    && typeof p.layout.positionItem === "function"
                    && typeof p.layout.isRectAvailable === "function")
                return p;
        }
        return null;
    }

    function fits(x, y, width, height, area): bool {
        return x >= 0 && y >= 0 && width > 0 && height > 0
            && x + width <= area.width && y + height <= area.height;
    }

    function blocked(): bool {
        return !container || !layout || !layout.configKey || layout.width <= 0 || layout.height <= 0
            || layout.relayoutLock || layout.editMode || container.editMode || container.dragActive;
    }

    function begin() {
        if (!complete)
            return;
        armed = true;
        schedule();
    }

    function schedule() {
        settle.stop();
        if (complete && armed && !blocked())
            settle.restart();
    }

    function nearest(c, area) {
        const stepX = area.cellWidth, stepY = area.cellHeight;
        const maxX = area.width - c.width, maxY = area.height - c.height;
        if (!(stepX > 0 && stepY > 0 && maxX >= 0 && maxY >= 0))
            return null;
        const nx = Math.floor(maxX / stepX), ny = Math.floor(maxY / stepY);
        // Ограничены сеткой и одной попыткой; не перебираем бесконечно
        // незнакомую раскладку с бессмысленным шагом.
        if (!Number.isFinite(nx + ny) || (nx + 1) * (ny + 1) > 100000)
            return null;
        const candidates = [];
        for (let iy = 0; iy <= ny; ++iy) {
            for (let ix = 0; ix <= nx; ++ix) {
                const x = ix * stepX, y = iy * stepY;
                const dx = x - c.x, dy = y - c.y;
                candidates.push({x: x, y: y, score: dx * dx + dy * dy});
            }
        }
        candidates.sort((a, b) => a.score - b.score || Math.abs(a.x - c.x) - Math.abs(b.x - c.x)
                        || a.x - b.x || a.y - b.y);
        for (const p of candidates) {
            if (area.isRectAvailable(p.x, p.y, c.width, c.height))
                return p;
        }
        return null;
    }

    function repairOnce() {
        if (!armed || blocked())
            return;
        armed = false;
        const c = container, area = layout;
        if (locate() !== c || c.parent !== area || c.rotation !== 0
                || ![c.x, c.y, c.width, c.height].every(Number.isFinite)
                || c.width <= 0 || c.height <= 0
                || fits(c.x, c.y, c.width, c.height, area)
                || area.itemIsManaged(c) !== false)
            return;
        const target = nearest(c, area);
        if (!target) {
            console.warn("Тропо: для Малыша нет свободного места в новой раскладке.");
            return;
        }

        // Не меняем размеры и соседей. positionItem сам займёт сетку и
        // сохранит расположение штатным способом, как после ручного переноса.
        const oldX = c.x, oldY = c.y, oldWidth = c.width, oldHeight = c.height;
        c.x = target.x;
        c.y = target.y;
        if (c.x !== target.x || c.y !== target.y) {
            c.x = oldX;
            c.y = oldY;
            console.warn("Тропо: раскладка не приняла координаты Малыша.");
            return;
        }
        try {
            area.positionItem(c);
        } catch (error) {
            console.warn("Тропо: раскладка отказалась разместить Малыша.");
        }
        if (!area.itemIsManaged(c)) {
            c.x = oldX;
            c.y = oldY;
            c.width = oldWidth;
            c.height = oldHeight;
            console.warn("Тропо: раскладка не смогла вернуть Малыша.");
        } else if (!fits(c.x, c.y, c.width, c.height, area)) {
            console.warn("Тропо: раскладка назначила Малышу место за краем экрана.");
        }
    }

    Component.onCompleted: { complete = true; begin(); }
    onContainerChanged: begin()
    onLayoutChanged: begin()
    onTransitionChanged: begin()
    onGeometryChanged: schedule()

    // В Plasma очередь перекладки сжимается до 100 мс; ждём после
    // последнего геометрического сигнала, не опрашивая рабочий стол.
    Timer {
        id: settle
        interval: 500
        onTriggered: repair.repairOnce()
    }
}
