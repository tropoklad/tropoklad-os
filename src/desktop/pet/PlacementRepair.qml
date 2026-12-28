// Plasma 6.8.4 может оставить виджет вне сетки при первом изменении масштаба.
// Просим саму раскладку назначить место только нашему потерянному контейнеру.
import QtQuick
import QtQuick.Window

Item {
    id: repair

    required property Item applet
    property string widgetName: "Малыша"
    property bool allowShrink: false
    property real minimumWidth: 0
    property real minimumHeight: 0
    // «Находки» уступают место Малышу; сами его никогда не двигают.
    property bool petFirst: false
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
    property double deadline: 0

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

    function nearest(c, area, width, height, budget) {
        const stepX = area.cellWidth, stepY = area.cellHeight;
        const maxX = area.width - width, maxY = area.height - height;
        if (!(stepX > 0 && stepY > 0 && maxX >= 0 && maxY >= 0))
            return null;
        const nx = Math.floor(maxX / stepX), ny = Math.floor(maxY / stepY);
        // Ограничены сеткой и одной попыткой; не перебираем бесконечно
        // незнакомую раскладку с бессмысленным шагом.
        if (!Number.isFinite(nx + ny) || (nx + 1) * (ny + 1) > budget.left)
            return null;
        budget.left -= (nx + 1) * (ny + 1);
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
            if (area.isRectAvailable(p.x, p.y, width, height))
                return {x: p.x, y: p.y, width: width, height: height};
        }
        return null;
    }

    function priorityClear(area): bool {
        if (!petFirst) return true;
        for (let i = 0; i < area.children.length; ++i) {
            const other = area.children[i];
            if (other === container || other.parent !== area || other.layout !== area)
                continue;
            const name = other.applet?.plasmoid?.pluginName
                ?? other.contentItem?.plasmoid?.pluginName;
            if (name === "org.tropoklad.pet" && area.itemIsManaged(other) !== true)
                return false;
        }
        return true;
    }

    function choose(c, area) {
        const budget = {left: 100000};
        const exact = nearest(c, area, c.width, c.height, budget);
        if (exact || !allowShrink) return exact;
        const sx = area.cellWidth, sy = area.cellHeight;
        if (!(sx > 0 && sy > 0 && minimumWidth > 0 && minimumHeight > 0))
            return null;
        // Минимум берём из реального Layout виджета плюс поля контейнера,
        // округляя вверх по сетке. Размер не увеличиваем ни по одной оси.
        const minW = Math.ceil((minimumWidth + (c.leftPadding || 0) + (c.rightPadding || 0)) / sx);
        const minH = Math.ceil((minimumHeight + (c.topPadding || 0) + (c.bottomPadding || 0)) / sy);
        const maxW = Math.floor(Math.min(c.width, area.width) / sx);
        const maxH = Math.floor(Math.min(c.height, area.height) / sy);
        if (![minW, minH, maxW, maxH].every(Number.isFinite)
                || minW > maxW || minH > maxH || (maxW-minW+1)*(maxH-minH+1) > 10000)
            return null;
        const sizes = [];
        for (let w = minW; w <= maxW; ++w)
            for (let h = minH; h <= maxH; ++h)
                sizes.push({width: w*sx, height: h*sy});
        // Сохраняем наибольшую площадь; при равенстве — ширину текста.
        sizes.sort((a,b) => b.width*b.height - a.width*a.height || b.width-a.width);
        for (const size of sizes) {
            if (budget.left <= 0) break;
            const fit = nearest(c, area, size.width, size.height, budget);
            if (fit) return fit;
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
        const target = priorityClear(area) ? choose(c, area) : null;
        if (!target) {
            console.warn("Тропо: для " + widgetName + " нет свободного места в новой раскладке.");
            return;
        }

        // ShortDropBehavior on x/y в настоящем desktopcontainment
        // анимирует даже присваивание из JS. Просим координаты один раз,
        // ждём фактического прибытия и лишь затем занимаем сетку.
        pending = {c: c, area: area, key: transition,
                   areaWidth: area.width, areaHeight: area.height,
                   cellWidth: area.cellWidth, cellHeight: area.cellHeight,
                   width: target.width, height: target.height,
                   x: target.x, y: target.y, oldX: c.x, oldY: c.y,
                   oldWidth: c.width, oldHeight: c.height};
        waits = 0;
        deadline = Date.now() + 2000;
        if (c.width !== target.width) c.width = target.width;
        if (c.height !== target.height) c.height = target.height;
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
        deadline = Date.now() + 2000;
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
            if (++waits < 40 && Date.now() < deadline) return;
            if (returning) {
                console.warn("Тропо: раскладка не вернула прежнее место " + widgetName + ".");
                cancelPending();
            } else {
                console.warn("Тропо: раскладка не приняла координаты " + widgetName + ".");
                restorePending();
            }
            return;
        }
        if (returning) { cancelPending(); return; }

        // Сетка могла измениться за время анимации, занимаем только
        // всё ещё свободное место именно нашего контейнера.
        if (!fits(c.x, c.y, c.width, c.height, area)
                || !priorityClear(area) || !area.isRectAvailable(x, y, w, h)
                || (allowShrink && (w < minimumWidth + (c.leftPadding || 0) + (c.rightPadding || 0)
                    || h < minimumHeight + (c.topPadding || 0) + (c.bottomPadding || 0)))) {
            console.warn("Тропо: место для " + widgetName + " изменилось во время переноса.");
            restorePending();
            return;
        }
        try {
            area.positionItem(c);
        } catch (error) {
            console.warn("Тропо: раскладка отказалась разместить " + widgetName + ".");
        }
        if (!area.itemIsManaged(c)) {
            console.warn("Тропо: раскладка не смогла вернуть " + widgetName + ".");
            restorePending();
        } else {
            if (!fits(c.x, c.y, c.width, c.height, area))
                console.warn("Тропо: раскладка назначила " + widgetName + " место за краем экрана.");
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
        // Малыш успевает завершить свой первый перенос до поиска места Находками.
        interval: repair.petFirst ? 3000 : 500
        onTriggered: repair.repairOnce()
    }
}
