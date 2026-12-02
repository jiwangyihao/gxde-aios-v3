#include "desk/DeskDragSource.h"
#include "desk/DeskStore.h"
#include "platform/PlatformBridge.h"

#include <QCryptographicHash>
#include <QDropEvent>
#include <QGuiApplication>
#include <QImage>
#include <QJSValue>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPointer>
#include <QQuickWindow>
#include <QScreen>
#include <QSet>
#include <QSignalSpy>
#include <QSocketNotifier>
#include <QTimer>
#include <cstdio>
#include <memory>
#include <sys/stat.h>
#include <unistd.h>

int f132ProductionMain(int, char **);
namespace {
const QRect anchor(18, 18, 160, 44);

bool isolated()
{
    const auto different = [](const char *key, const char *path) {
        char value[96];
        const auto count = readlink(path, value, sizeof value);
        const auto outer = qgetenv(key);
        return count > 0 && count < ssize_t(sizeof value) && !outer.isEmpty()
            && QByteArrayView(value, count) != outer;
    };
    struct stat socket{};
    return qgetenv("HOME") == "/tmp/f132-home" && qgetenv("XDG_RUNTIME_DIR") == "/run/f132"
        && qgetenv("XDG_CURRENT_DESKTOP") == "W5-F132" && qgetenv("QT_QPA_PLATFORM") == "wayland"
        && qgetenv("WAYLAND_DISPLAY") == "wayland-0" && qgetenv("WAYLAND_SOCKET").isEmpty()
        && qgetenv("DISPLAY").isEmpty() && qgetenv("WLR_BACKENDS") == "headless"
        && qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:")
        && different("F132_OUTER_PID", "/proc/self/ns/pid")
        && different("F132_OUTER_NET", "/proc/self/ns/net")
        && lstat("/run/f132/wayland-0", &socket) == 0 && S_ISSOCK(socket.st_mode)
        && socket.st_uid == geteuid();
}
QJsonArray rect(const QRectF &r) { return {r.x(), r.y(), r.width(), r.height()}; }
QVariant qmlProperty(QObject *object, const char *name)
{
    const QVariant value = object->property(name);
    return value.metaType() == QMetaType::fromType<QJSValue>() ? value.value<QJSValue>().toVariant() : value;
}
template<class Visit> void visitItems(QQuickItem *item, const Visit &visit)
{
    visit(item);
    for (auto *child : item->childItems()) visitItems(child, visit);
}
QJsonValue controlRect(QQuickItem *item, QQuickWindow *window)
{
    if (!window->isVisible() || !item->isEnabled() || !item->isVisible()) return QJsonValue::Null;
    QRectF area = item->mapRectToScene(item->boundingRect());
    area = area.intersected(QRectF(QPointF(), window->size()));
    for (auto *ancestor = item; ancestor; ancestor = ancestor->parentItem()) {
        if (!ancestor->isVisible() || !ancestor->isEnabled() || ancestor->opacity() <= 0)
            return QJsonValue::Null;
        if (ancestor->clip()) area = area.intersected(ancestor->mapRectToScene(ancestor->boundingRect()));
    }
    return area.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(rect(area));
}
bool saveAnchor(QQuickWindow *window)
{
    if (!window || !window->isVisible() || !window->isExposed()) return false;
    const qreal dpr = window->devicePixelRatio();
    // This reads only the owned scene, never the compositor output or another client.
    const QImage image = window->grabWindow();
    const QRect pixels(qRound(anchor.x() * dpr), qRound(anchor.y() * dpr),
                       qRound(anchor.width() * dpr), qRound(anchor.height() * dpr));
    if (image.size() != QSize(qRound(window->width() * dpr), qRound(window->height() * dpr))
        || !image.rect().contains(pixels)) return false;
    QImage crop = image.copy(pixels);
    crop.setDevicePixelRatio(dpr);
    return crop.save(QStringLiteral("/evidence/portal-anchor.png"));
}

class Observer final : public QObject {
    QSocketNotifier input{STDIN_FILENO, QSocketNotifier::Read};
    QSet<DeskDragSource *> sources;
    QPointer<QQuickItem> grid;
    QPointer<QQuickWindow> watchedWindow;
    QPointer<QQuickItem> gate;
    QPointer<PlatformBridge> watchedBridge;
    QJsonArray dragEvents, gridTransitions;
    int gateEvents = 0, activeTransitions = 0;
    std::unique_ptr<QSignalSpy> activations;
    qint64 starts = 0, finishes = 0, activationCount = 0;
    QJsonValue activatedId = QJsonValue::Null, confirmedExternal = QJsonValue::Null;

    bool eventFilter(QObject *object, QEvent *event) override
    {
        if (object != watchedWindow || starts <= finishes) return false;
        const char *kind = nullptr;
        switch (event->type()) {
        case QEvent::DragEnter: kind = "enter"; break;
        case QEvent::DragMove: kind = "move"; break;
        case QEvent::DragLeave: kind = "leave"; break;
        case QEvent::Drop: kind = "drop"; break;
        default: return false;
        }
        QJsonObject observation{{"event", kind}, {"spontaneous", event->spontaneous()}};
        if (event->type() != QEvent::DragLeave) {
            const auto pos = static_cast<QDropEvent *>(event)->position();
            const bool inGate = gate && gate->isVisible() && gate->contains(gate->mapFromScene(pos));
            observation.insert("scene", QJsonArray{pos.x(),pos.y()});
            observation.insert("inGate", inGate);
            if (inGate) ++gateEvents;
        }
        if (dragEvents.size() == 32) dragEvents.removeFirst();
        dragEvents.append(observation);
        return false; // observe dispatch without accepting the event or inspecting its MIME object
    }

    void collectActivations()
    {
        if (!activations) return;
        for (const auto &arguments : *activations) {
            ++activationCount;
            activatedId = arguments.at(0).toString();
        }
        activations->clear();
    }
    void observe(QQuickItem *item)
    {
        if (auto *source = qobject_cast<DeskDragSource *>(item); source && !sources.contains(source)) {
            sources.insert(source);
            connect(source, &DeskDragSource::dragStarted, this, [this] { ++starts; });
            connect(source, &DeskDragSource::dragFinished, this, [this](bool confirmed) {
                ++finishes;
                confirmedExternal = confirmed;
            });
            connect(source, &QObject::destroyed, this, [this, source] { sources.remove(source); });
        }
        if (item->objectName() == QLatin1String("deskWindowGrid") && grid != item) {
            collectActivations();
            grid = item;
            activations = std::make_unique<QSignalSpy>(item, SIGNAL(activated(QString)));
        }
    }
    QQuickWindow *portal() const
    {
        for (auto *window : QGuiApplication::allWindows())
            if (window->objectName() == QLatin1String("portalWindow"))
                return qobject_cast<QQuickWindow *>(window);
        return nullptr;
    }
    void snapshot(bool capture)
    {
        QJsonObject state{{"e", "state"}, {"pid", QCoreApplication::applicationPid()},
            {"role", "portal"}, {"qpa", QGuiApplication::platformName()},
            {"anchor", rect(anchor)}, {"anchorSaved", false}};
        for (const auto *key : {"title", "screen", "dpr", "visible", "exposed", "client", "selectedId",
                "currentItemId", "storedSha256", "storedLength", "storedMime", "storedPinned", "rows",
                "sessionKeys", "targetId", "targetSessionKey", "gridActive", "gridStatus", "notice"})
            state.insert(QLatin1String(key), QJsonValue::Null);
        QJsonObject screens, controls;
        for (auto *screen : QGuiApplication::screens())
            screens.insert(screen->name(), QJsonObject{{"geometry", rect(screen->geometry())},
                                                      {"dpr", screen->devicePixelRatio()}});
        for (const auto *key : {"add", "entry", "save", "handle", "pin", "gridGate", "targetTile", "cancel"})
            controls.insert(QLatin1String(key), QJsonValue::Null);
        auto *window = portal();
        DeskStore *store = nullptr;
        PlatformBridge *platform = nullptr;
        if (window) {
            if (watchedWindow != window) {
                if (watchedWindow) watchedWindow->removeEventFilter(this);
                watchedWindow = window;
                window->installEventFilter(this);
            }
            store = qobject_cast<DeskStore *>(qmlProperty(window, "store").value<QObject *>());
            platform = qobject_cast<PlatformBridge *>(qmlProperty(window, "platform").value<QObject *>());
            const QString selected = window->property("currentId").toString();
            state.insert("title", window->title());
            if (window->screen()) state.insert("screen", window->screen()->name());
            state.insert("dpr", window->devicePixelRatio());
            state.insert("visible", window->isVisible());
            state.insert("exposed", window->isExposed());
            state.insert("client", QJsonArray{window->width(), window->height()});
            state.insert("selectedId", selected);
            state.insert("notice", window->property("noticeText").toString());
            const auto current = qmlProperty(window, "currentItem").toMap();
            state.insert("currentItemId", QJsonValue::fromVariant(current.value("id")));
            if (store) {
                const auto stored = store->item(selected); // Read-only production getter, not preview/MIME creation.
                if (!stored.isEmpty()) {
                    const QByteArray bytes = stored.value("text").toString().toUtf8();
                    state.insert("storedSha256", QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex()));
                    state.insert("storedLength", qint64(bytes.size()));
                    state.insert("storedMime", QJsonValue::fromVariant(stored.value("mime")));
                    state.insert("storedPinned", QJsonValue::fromVariant(stored.value("pinned")));
                }
            }
            QString target;
            if (platform) {
                if (watchedBridge != platform) {
                    watchedBridge = platform;
                    connect(platform, &PlatformBridge::gridChanged, this, [this, platform]{
                        if (watchedBridge != platform || starts <= finishes) return;
                        if (platform->gridActive()) ++activeTransitions;
                        if (gridTransitions.size() == 32) gridTransitions.removeFirst();
                        gridTransitions.append(QJsonObject{{"active",platform->gridActive()}, {"busy",platform->gridBusy()},
                            {"rows",platform->windows().size()}, {"status",platform->gridStatus()}});
                    });
                }
                state.insert("navigationAvailable", platform->available());
                const auto rows = platform->windows();
                QJsonArray sessionKeys;
                for (const auto &value : rows) {
                    const auto row = value.toMap();
                    sessionKeys.append(QJsonValue::fromVariant(row.value("sessionKey")));
                    if (target.isEmpty() && row.value("appId").toString() == QLatin1String("org.gxde.F132.Receiver")) {
                        target = row.value("id").toString();
                        state.insert("targetId", target);
                        state.insert("targetSessionKey", QJsonValue::fromVariant(row.value("sessionKey")));
                    }
                }
                state.insert("rows", QJsonArray::fromVariantList(rows));
                state.insert("sessionKeys", sessionKeys);
                state.insert("gridActive", platform->gridActive());
                state.insert("gridStatus", platform->gridStatus());
            }
            visitItems(window->contentItem(), [&](QQuickItem *item) {
                observe(item); // In particular, connect the selected delegate before replying to s.
                const auto name = item->objectName();
                const auto area = controlRect(item, window);
                if (area.isNull()) return;
                if (name == QLatin1String("deskAddText")) controls.insert("add", area);
                if (name == QLatin1String("deskNewText")) controls.insert("entry", area);
                if (item->inherits("QQuickAbstractButton") && item->property("text").toString() == QStringLiteral("保存"))
                    controls.insert("save", area);
                if (!selected.isEmpty()) {
                    if (name == "deskPin_" + selected) controls.insert("pin", area);
                    if (auto *source = qobject_cast<DeskDragSource *>(item);
                            source && source->store() == store && source->itemId() == selected)
                        controls.insert("handle", area);
                }
                if (name == QLatin1String("deskGridEntry")) {gate = item; controls.insert("gridGate", area);}
                if (name == QLatin1String("deskGridCancel")) controls.insert("cancel", area);
                if (!target.isEmpty() && name == "deskGridTile_" + target) controls.insert("targetTile", area);
            });
        }
        collectActivations();
        bool running = false;
        for (auto *source : sources) running |= source->dragging();
        state.insert("portalObserved", window != nullptr);
        state.insert("storeObserved", store != nullptr);
        state.insert("platformObserved", platform != nullptr);
        state.insert("gridObserved", grid && activations && activations->isValid());
        state.insert("dragStarts", starts);
        state.insert("dragFinishes", finishes);
        state.insert("dragRunning", running);
        state.insert("dragConfirmedExternal", confirmedExternal);
        state.insert("gridActivations", activationCount);
        state.insert("activatedId", activatedId);
        state.insert("windowDragEvents", dragEvents);
        state.insert("windowEventsInGate", gateEvents);
        state.insert("gridTransitions", gridTransitions);
        state.insert("gridActiveSignals", activeTransitions);
        if (grid) {
            state.insert("gateOccupied", grid->property("gateOccupied").toBool());
            state.insert("qmlHasDragPosition", grid->property("hasDragPosition").toBool());
        }
        state.insert("screens", screens);
        state.insert("controls", controls);
        if (capture) state.insert("anchorSaved", saveAnchor(window));
        const QByteArray line = QJsonDocument(state).toJson(QJsonDocument::Compact) + '\n';
        std::fwrite(line.constData(), 1, size_t(line.size()), stdout);
        std::fflush(stdout);
    }
public:
    explicit Observer(QObject *parent) : QObject(parent)
    {
        if (QGuiApplication::platformName() != QLatin1String("wayland")) { qApp->exit(64); return; }
        if (auto *window = portal()) visitItems(window->contentItem(), [this](QQuickItem *item) { observe(item); });
        connect(&input, &QSocketNotifier::activated, this, [this] {
            char command;
            if (read(STDIN_FILENO, &command, 1) != 1 || command == 'q') {
                input.setEnabled(false);
                qApp->quit();
            } else if (command == 's' || command == 'v') snapshot(command == 'v');
            else if (command != '\n' && command != '\r') qApp->exit(64);
        });
    }
};
void install() { QTimer::singleShot(0, qGuiApp, [] { new Observer(qGuiApp); }); }
}
int main(int argc, char **argv)
{
    if (!isolated() || argc != 2 || (QByteArrayView(argv[1]) != "--portal" && QByteArrayView(argv[1]) != "--daemon"))
        return 64;
    qAddPreRoutine(install);
    return f132ProductionMain(argc, argv);
}
