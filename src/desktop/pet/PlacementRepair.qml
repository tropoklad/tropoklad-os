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
    property var pending: null
    property bool returning: false
    property int waits: 0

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
        cancelPending();
        armed = true;
        schedule();
    }

    function cancelPending() {
        travel.stop();
        pending = null;
        returning = false;
    }

    function schedule() {
        settle.stop();
        // Не продолжаем старый автоматический перенос после чужой правки,
        // смены раскладки, блокировки или начала перетаскивания.
        if (pending && (blocked() || pending.area.width !== pending.areaWidth
                || pending.area.height !== pending.areaHeight
                || pending.area.cellWidth !== pending.cellWidth
                || pending.area.cellHeight !== pending.cellHeight)) {
            cancelPending();
            armed = true;
        }
        if (complete && armed && !pending && !blocked())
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

        // ShortDropBehavior on x/y в настоящем desktopcontainment
        // анимирует даже присваивание из JS. Просим координаты один раз,
        // ждём фактического прибытия и лишь затем занимаем сетку.
        pending = {c: c, area: area, key: transition,
                   areaWidth: area.width, areaHeight: area.height,
                   cellWidth: area.cellWidth, cellHeight: area.cellHeight,
                   width: c.width, height: c.height,
                   x: target.x, y: target.y, oldX: c.x, oldY: c.y,
                   oldWidth: c.width, oldHeight: c.height};
        waits = 0;
        c.x = target.x;
        c.y = target.y;
        travel.start();
    }

    function closeTo(a, b): bool {
        return Math.abs(a - b) <= 0.01;
    }

    function restorePending() {
        const p = pending;
        if (!p) return;
        returning = true;
        waits = 0;
        p.c.width = p.oldWidth;
        p.c.height = p.oldHeight;
        p.c.x = p.oldX;
        p.c.y = p.oldY;
    }

    function progress() {
        const p = pending;
        if (!p) { travel.stop(); return; }
        if (blocked() || p.c !== container || p.area !== layout
                || p.key !== transition || locate() !== p.c || p.c.parent !== p.area
                || p.c.rotation !== 0 || p.area.itemIsManaged(p.c) !== false) {
            cancelPending();
            armed = true;
            schedule();
            return;
        }

        const c = p.c, area = p.area;
        const x = returning ? p.oldX : p.x, y = returning ? p.oldY : p.y;
        const w = returning ? p.oldWidth : p.width, h = returning ? p.oldHeight : p.height;
        if (!closeTo(c.x, x) || !closeTo(c.y, y)
                || !closeTo(c.width, w) || !closeTo(c.height, h)) {
            if (++waits < 40) return;
            if (returning) {
                console.warn("Тропо: раскладка не вернула прежнее место Малыша.");
                cancelPending();
            } else {
                console.warn("Тропо: раскладка не приняла координаты Малыша.");
                restorePending();
            }
            return;
        }
        if (returning) { cancelPending(); return; }

        // Сетка могла измениться за время анимации, занимаем только
        // всё ещё свободное место именно нашего контейнера.
        if (!fits(c.x, c.y, c.width, c.height, area)
                || !area.isRectAvailable(x, y, w, h)) {
            restorePending();
            return;
        }
        try {
            area.positionItem(c);
        } catch (error) {
            console.warn("Тропо: раскладка отказалась разместить Малыша.");
        }
        if (!area.itemIsManaged(c)) {
            console.warn("Тропо: раскладка не смогла вернуть Малыша.");
            restorePending();
        } else {
            if (!fits(c.x, c.y, c.width, c.height, area))
                console.warn("Тропо: раскладка назначила Малышу место за краем экрана.");
            cancelPending();
        }
    }

    Component.onCompleted: { complete = true; begin(); }
    onContainerChanged: begin()
    onLayoutChanged: begin()
    onTransitionChanged: begin()
    onGeometryChanged: schedule()

    // В Plasma очередь перекладки сжимается до 100 мс; ждём после
    // последнего геометрического сигнала, не опрашивая рабочий стол.
    // Опрос только во время одного переноса или возврата, максимум 2 с на каждый.
    Timer {
        id: travel
        interval: 50
        repeat: true
        onTriggered: repair.progress()
    }

    Timer {
        id: settle
        interval: 500
        onTriggered: repair.repairOnce()
    }
}
