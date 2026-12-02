#include "isolation.h"
#include "samples.h"

#include "desk/DeskDragSource.h"
#include "desk/DeskStore.h"
#include "extensions/ExtensionHost.h"
#include "platform/PlatformBridge.h"

#include <QApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QDrag>
#include <QEvent>
#include <QImage>
#include <QInputMethodEvent>
#include <QJSValue>
#include <QJsonArray>
#include <QPointer>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSaveFile>
#include <QSocketNotifier>
#include <QStandardPaths>
#include <QTest>
#include <QThread>
#include <QTimer>
#include <QTouchEvent>
#include <QtQml/qqmlextensionplugin.h>

#include <cerrno>
#include <functional>
#include <optional>

// Import W4's compiled modules, never register replacements or load source QML.
Q_IMPORT_QML_PLUGIN(GxdeNativePlugin)
Q_IMPORT_QML_PLUGIN(GxdeDesktopPlugin)

namespace {

QString identity(const QObject *object)
{
    return object ? QStringLiteral("0x") + QString::number(quintptr(object), 16) : QString();
}

QVariant unwrapped(QVariant value)
{
    if (value.metaType() == QMetaType::fromType<QJSValue>())
        return value.value<QJSValue>().toVariant();
    return value;
}

QObject *objectProperty(const QObject *object, const char *name)
{
    return object ? unwrapped(object->property(name)).value<QObject *>() : nullptr;
}

QQuickItem *visualItem(QQuickItem *root, const QString &name)
{
    if (root->objectName() == name)
        return root;
    for (auto *child : root->childItems()) {
        if (auto *found = visualItem(child, name))
            return found;
    }
    return nullptr;
}

bool usable(QQuickItem *item, QQuickWindow *window)
{
    if (!item || item->window() != window || !item->isVisible() || !item->isEnabled()
        || item->width() <= 0 || item->height() <= 0)
        return false;
    const auto center = item->mapToScene(item->boundingRect().center());
    return QRectF(QPointF(), window->size()).contains(center);
}

QQuickItem *saveButton(QQuickItem *root, QQuickWindow *window)
{
    if (usable(root, window) && root->property("text").toString() == QStringLiteral("保存")
        && root->metaObject()->indexOfSignal("clicked()") >= 0)
        return root;
    for (auto *child : root->childItems()) {
        if (auto *found = saveButton(child, window))
            return found;
    }
    return nullptr;
}

QString qmlUrl(QObject *object)
{
    auto *context = object ? QQmlEngine::contextForObject(object) : nullptr;
    return context ? context->baseUrl().toString() : QString();
}

QJsonObject storeRecord(const char *event, DeskStore &store, const QString &id,
                        const QString &guard, std::optional<bool> finished = std::nullopt)
{
    const auto chosen = store.item(id);
    const auto rows = store.items();
    QJsonArray liveIds;
    for (const auto &row : rows)
        liveIds.append(row.toMap().value(QStringLiteral("id")).toString());
    return {{"e", QLatin1String(event)}, {"id", id}, {"guard", guard},
            {"kept", !chosen.isEmpty()}, {"guardKept", !store.item(guard).isEmpty()},
            {"pinned", chosen.value(QStringLiteral("pinned")).toBool()},
            {"count", int(rows.size())}, {"liveIds", liveIds},
            {"finished", finished ? QJsonValue(*finished) : QJsonValue(QJsonValue::Null)}};
}

// Observing the return of the input delivery that emitted dragStarted also works
// when completeDrag's real model change destroys the delegate before dragFinished.
// This never intercepts, replaces, or synthesizes the production drag result.
class ObservedApplication final : public QApplication
{
public:
    using QApplication::QApplication;
    std::function<void(quint64)> deliveryReturned;
    quint64 delivery() const { return m_delivery; }
    int deliveryType() const { return m_type; }
    bool deliverySpontaneous() const { return m_spontaneous; }

    bool notify(QObject *receiver, QEvent *event) override
    {
        // Qt may deliver worker-thread events through notify as well. Only the
        // GUI thread participates in the native gesture and its return evidence.
        if (!QThread::isMainThread())
            return QApplication::notify(receiver, event);
        const quint64 previous = m_delivery;
        const int previousType = m_type;
        const bool previousSpontaneous = m_spontaneous;
        const quint64 current = ++m_serial;
        m_delivery = current;
        m_type = int(event->type());
        m_spontaneous = event->spontaneous();
        const bool result = QApplication::notify(receiver, event);
        m_delivery = previous;
        m_type = previousType;
        m_spontaneous = previousSpontaneous;
        if (deliveryReturned)
            deliveryReturned(current);
        return result;
    }

private:
    quint64 m_serial = 0;
    quint64 m_delivery = 0;
    int m_type = int(QEvent::None);
    bool m_spontaneous = false;
};

class Source final : public QObject
{
public:
    Source(ObservedApplication &app, DeskStore &store, PlatformBridge &platform,
           ExtensionHost &extensions, QQuickWindow *window, const QByteArray &testCase)
        : m_app(app), m_store(store), m_platform(platform), m_extensions(extensions),
          m_window(window), m_case(testCase), m_input(STDIN_FILENO, QSocketNotifier::Read, this)
    {
        m_app.deliveryReturned = [this](quint64 delivery) {
            if (!m_started || m_returned || delivery != m_dragDelivery)
                return;
            m_returned = true;
            m_sourceAliveAtReturn = !m_source.isNull();
            m_returnLoopLevel = QThread::currentThread()->loopLevel();
            QTimer::singleShot(0, this, [this] { settled(); });
        };
        connect(&m_input, &QSocketNotifier::activated, this, [this] { readControl(); });
        connect(&m_platform, &PlatformBridge::dragEntered, this, [this] {
            if (m_ready) {
                ++m_globalEnters;
                m_manualUnchanged = m_manualUnchanged && manualConfigurationUnchanged();
            }
        });
    }

    ~Source() override { m_app.deliveryReturned = {}; }

    void prepare()
    {
        if (!m_store.error().isEmpty() || !m_store.items().isEmpty()) {
            fail(QStringLiteral("profile"), QStringLiteral("Expected an empty, readable per-case DeskStore: ") + m_store.error());
            return;
        }
        if (objectProperty(m_window, "store") != &m_store
            || objectProperty(m_window, "platform") != &m_platform
            || objectProperty(m_window, "extensions") != &m_extensions) {
            fail(QStringLiteral("portal"), QStringLiteral("PortalWindow did not retain the real production dependencies"));
            return;
        }
        // Open manually through the production function. Its global-drag handler
        // must leave this window alone; the harness does not disconnect or repair it.
        if (QGuiApplication::platformName() == QStringLiteral("xcb")) {
            m_window->setPosition(25, 50);
            m_window->resize(940, 720);
        }
        if (!QMetaObject::invokeMethod(m_window, "openManual")) {
            fail(QStringLiteral("portal"), QStringLiteral("Production openManual was not invokable"));
            return;
        }
        if (!waitFor([this] { return m_window->isExposed() && m_window->isVisible(); },
                     QStringLiteral("PortalWindow was not exposed")))
            return;
        if (m_window->property("automaticOpening").toBool()) {
            fail(QStringLiteral("portal"), QStringLiteral("PortalWindow did not open in manual mode"));
            return;
        }

        // Both fixtures use the real add-text dialog, an input-method commit into
        // its TextArea, and its Save button. No clipboard or direct store setup.
        m_guard = addText(f135::guardText(), 1);
        if (m_guard.isEmpty())
            return;
        m_id = addText(f135::sample(m_case), 2);
        if (m_id.isEmpty())
            return;

        if (m_case == "accept-pinned") {
            auto *button = awaitItem(QStringLiteral("deskPin_") + m_id);
            if (!button || !click(button))
                return;
            if (!waitFor([this] { return m_store.item(m_id).value(QStringLiteral("pinned")).toBool(); },
                         QStringLiteral("Real pin control did not pin the selected row")))
                return;
        }

        // Add-text itself selects the new row. Select the guard and then the chosen
        // row through each tile's real MouseArea so readiness proves local selection.
        if (!selectRow(m_guard) || !selectRow(m_id))
            return;
        if (!waitFor([this] {
                m_source = qobject_cast<DeskDragSource *>(find(QStringLiteral("deskDrag_") + m_id));
                m_tile = find(QStringLiteral("deskItem_") + m_id);
                return usable(m_source, m_window) && usable(m_tile, m_window);
            }, QStringLiteral("Production DeskDragSource was not laid out")))
            return;
        if (m_id == m_guard || m_store.items().size() != 2 || !selectionIs(m_id)
            || !m_tile->property("selected").toBool() || m_source->itemId() != m_id
            || m_source->store() != &m_store || objectProperty(m_tile, "store") != &m_store
            || m_store.item(m_id).value(QStringLiteral("pinned")).toBool() != (m_case == "accept-pinned")
            || m_store.item(m_guard).value(QStringLiteral("pinned")).toBool()) {
            fail(QStringLiteral("selection"), QStringLiteral("Production row, selection, pin or store identity disagreed"));
            return;
        }

        m_sourceIdentity = identity(m_source);
        m_tileIdentity = identity(m_tile);
        m_sourceClass = QString::fromLatin1(m_source->metaObject()->className());
        m_tileQmlUrl = qmlUrl(m_tile);
        m_handle = m_source->mapToScene(m_source->boundingRect().center());
        m_readyFlags = m_window->flags();
        m_readyWin = nativeWindow();
        connect(m_source, &DeskDragSource::dragStarted, this, [this] { dragStarted(); }, Qt::DirectConnection);
        connect(m_source, &DeskDragSource::dragFinished, this, [this](bool accepted) {
            m_finished = accepted;
            ++m_finishedEmissions;
        }, Qt::DirectConnection);
        connect(m_source, &QObject::destroyed, this, [this] { m_sourceDestroyed = true; });
        connect(m_tile, &QObject::destroyed, this, [this] { m_tileDestroyed = true; });

        m_ready = true;
        if (observeTouch()) m_window->installEventFilter(this);
        auto record = storeRecord("ready", m_store, m_id, m_guard);
        addIdentity(record);
        record.insert("win", qint64(m_readyWin));
        record.insert("width", m_window->width());
        record.insert("height", m_window->height());
        record.insert("hx", m_handle.x());
        record.insert("hy", m_handle.y());
        record.insert("handleWidth", m_source->width());
        record.insert("handleHeight", m_source->height());
        record.insert("coordinates", "client-local Qt Quick scene; selected handle center");
        record.insert("selected", selectionIs(m_id));
        if (observeIndependentTap()) observeRows(record);
        record.insert("setup", "PortalWindow add-text UI; TextArea input-method commit; Save");
        record.insert("selectionInput", "local clicks on guard and selected DeskItemTile MouseAreas");
        record.insert("pinInput", m_case == "accept-pinned" ? "deskPin control click" : "not pinned");
        record.insert("storeDirectory", storeDirectory());
        f135::publish(record);
    }

private:
    static bool observeTouch() { return qgetenv("W5_OBSERVE_NATIVE_TOUCH") == "1"; }

    bool eventFilter(QObject *object, QEvent *event) override {
        if (object != m_window) return false;
        const char *phase = nullptr;
        switch (event->type()) {
        case QEvent::TouchBegin: phase = "down"; break;
        case QEvent::TouchUpdate: phase = "motion"; break;
        case QEvent::TouchEnd: phase = "up"; break;
        case QEvent::TouchCancel: phase = "cancel"; break;
        default: return false;
        }
        const auto *touch = static_cast<QTouchEvent *>(event);
        QJsonObject row{{"e", "portal-touch"}, {"phase", phase}, {"spontaneous", event->spontaneous()},
            {"window", m_window->objectName()}, {"sourceId", m_id}, {"touchscreen", touch->pointingDevice() &&
             touch->pointingDevice()->type() == QInputDevice::DeviceType::TouchScreen}};
        if (!touch->points().isEmpty()) {
            const auto &point = touch->points().first();
            row.insert("id", point.id()); row.insert("x", point.position().x()); row.insert("y", point.position().y());
        }
        f135::publish(row);
        return false; // passive observation on the production window, not a touch handler
    }

    QQuickItem *find(const QString &name) const { return visualItem(m_window->contentItem(), name); }

    static QString storeDirectory()
    {
        return QDir(QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation))
            .filePath(QStringLiteral("desk"));
    }

    bool waitFor(const std::function<bool()> &condition, const QString &reason)
    {
        const bool reached = QTest::qWaitFor([&] { return m_stopping || condition(); }, 5000);
        if (m_stopping)
            return false;
        if (!reached)
            fail(QStringLiteral("readiness"), reason);
        return reached;
    }

    QQuickItem *awaitItem(const QString &name)
    {
        QPointer<QQuickItem> item;
        if (!waitFor([&] { item = find(name); return usable(item, m_window); },
                     QStringLiteral("Control was not usable: ") + name))
            return nullptr;
        return item;
    }

    bool click(QQuickItem *item, std::optional<QPointF> local = std::nullopt)
    {
        if (m_stopping)
            return false;
        if (!usable(item, m_window)) {
            fail(QStringLiteral("input"), QStringLiteral("Local setup control was not usable"));
            return false;
        }
        const QPoint point = item->mapToScene(local.value_or(item->boundingRect().center())).toPoint();
        QTest::mouseClick(m_window, Qt::LeftButton, Qt::NoModifier, point);
        return !m_stopping;
    }

    QString addText(const QByteArray &utf8, int expectedCount)
    {
        auto *add = awaitItem(QStringLiteral("deskAddText"));
        if (!add || !click(add))
            return {};
        QPointer<QQuickItem> input;
        if (!waitFor([&] {
                input = find(QStringLiteral("deskNewText"));
                return usable(input, m_window) && input->hasActiveFocus();
            }, QStringLiteral("Production text dialog did not focus its TextArea")))
            return {};
        if (!input->property("text").toString().isEmpty()) {
            fail(QStringLiteral("text-setup"), QStringLiteral("New-text editor was not empty"));
            return {};
        }
        const QString text = QString::fromUtf8(utf8);
        QInputMethodEvent commit;
        commit.setCommitString(text);
        QCoreApplication::sendEvent(input, &commit);
        if (!input || input->property("text").toString() != text) {
            fail(QStringLiteral("text-setup"), QStringLiteral("TextArea did not retain the exact fixture text"));
            return {};
        }
        QPointer<QQuickItem> save;
        if (!waitFor([&] { save = saveButton(m_window->contentItem(), m_window); return !save.isNull(); },
                     QStringLiteral("Production text dialog Save button was not usable")) || !click(save))
            return {};
        if (!waitFor([&] {
                return m_store.items().size() == expectedCount && input && !input->isVisible();
            }, QStringLiteral("Production text dialog did not save and close")))
            return {};
        const auto id = m_window->property("currentId").toString();
        const auto row = m_store.item(id);
        if (id.isEmpty() || row.value(QStringLiteral("text")).toString().toUtf8() != utf8
            || row.value(QStringLiteral("kind")).toString() != QStringLiteral("text")
            || row.value(QStringLiteral("mime")).toString() != QStringLiteral("text/plain")) {
            fail(QStringLiteral("text-setup"), QStringLiteral("Real store did not preserve the exact saved text row"));
            return {};
        }
        return id;
    }

    bool selectionIs(const QString &id) const
    {
        return m_window->property("currentId").toString() == id
            && unwrapped(m_window->property("selectedIds")).toStringList() == QStringList{id};
    }

    static bool observeIndependentTap() { return qEnvironmentVariableIsSet("W5_OBSERVE_TOUCH_TAP"); }

    void observeRows(QJsonObject &row) const
    {
        // Same tile-only hit area as selectRow(). No event is sent from this observer.
        const auto point = [this](const QString &id) -> QJsonValue {
            auto *item = find(QStringLiteral("deskItem_") + id);
            if (!usable(item, m_window)) return QJsonValue::Null;
            const auto p = item->mapToScene(QPointF(4, item->height() / 2));
            return QJsonArray{p.x(), p.y()};
        };
        row.insert("sourceTap", point(m_id)); row.insert("guardTap", point(m_guard));
        row.insert("currentId", m_window->property("currentId").toString());
        row.insert("guardOnly", selectionIs(m_guard)); row.insert("sourceOnly", selectionIs(m_id));
    }

    bool selectRow(const QString &id)
    {
        auto *tile = awaitItem(QStringLiteral("deskItem_") + id);
        // The four-pixel left margin is inside the production tile MouseArea and
        // outside its child controls, including DeskDragSource.
        if (!tile || !click(tile, QPointF(4, tile->height() / 2)))
            return false;
        return waitFor([&] { return selectionIs(id); }, QStringLiteral("Real tile click did not select row ") + id);
    }

    WId nativeWindow() const
    {
        // Wayland has no XID. All usable drag coordinates come from the local scene.
        return QGuiApplication::platformName() == QStringLiteral("xcb") ? m_window->winId() : WId(0);
    }

    bool manualConfigurationUnchanged() const
    {
        return m_window->isVisible() && !m_window->property("automaticOpening").toBool()
            && m_window->flags() == m_readyFlags && nativeWindow() == m_readyWin;
    }

    void addIdentity(QJsonObject &record) const
    {
        record.insert("pid", qint64(QCoreApplication::applicationPid()));
        record.insert("qpa", QGuiApplication::platformName());
        record.insert("portalObject", identity(m_window));
        record.insert("portalClass", QString::fromLatin1(m_window->metaObject()->className()));
        record.insert("portalQmlUrl", qmlUrl(m_window));
        record.insert("storeObject", identity(&m_store));
        record.insert("portalStore", identity(objectProperty(m_window, "store")));
        record.insert("platformObject", identity(&m_platform));
        record.insert("extensionsObject", identity(&m_extensions));
        record.insert("sourceObject", m_sourceIdentity);
        record.insert("sourceClass", m_sourceClass);
        record.insert("tileObject", m_tileIdentity);
        record.insert("tileQmlUrl", m_tileQmlUrl);
        record.insert("sourceAlive", !m_source.isNull());
        record.insert("tileAlive", !m_tile.isNull());
        record.insert("sourceDestroyed", m_sourceDestroyed);
        record.insert("tileDestroyed", m_tileDestroyed);
        record.insert("sourceStore", m_source ? identity(m_source->store()) : QString());
        record.insert("sameSource", m_source ? QJsonValue(identity(m_source) == m_sourceIdentity) : QJsonValue(QJsonValue::Null));
        record.insert("sameStore", m_source && m_source->store() == &m_store
                      && objectProperty(m_window, "store") == &m_store
                      && objectProperty(m_tile, "store") == &m_store);
        record.insert("sourceInPortal", m_source && m_source->window() == m_window);
        record.insert("dragObject", m_dragIdentity);
        record.insert("globalDragEnters", m_globalEnters);
        record.insert("automaticOpening", m_window->property("automaticOpening").toBool());
        record.insert("manualConfigurationUnchanged", m_ready && m_manualUnchanged && manualConfigurationUnchanged());
    }

    bool publishPixmap(const char *event)
    {
        if (!m_drag) {
            fail(QStringLiteral("preview"), QStringLiteral("The actual QDrag disappeared before observation"));
            return false;
        }
        // The only payload-related native API observed here is QDrag::pixmap().
        // Neither the source's QMimeData nor its formats/data accessors are touched.
        const QPixmap pixmap = m_drag->pixmap();
        QJsonObject record{{"e", QLatin1String(event)}, {"id", m_id},
                           {"pixmapNull", pixmap.isNull()}, {"width", pixmap.width()},
                           {"height", pixmap.height()}, {"loopLevel", QThread::currentThread()->loopLevel()},
                           {"preExecLoopLevel", m_preExecLoopLevel},
                           {"insideNativeExec", m_active && !m_returned}};
        addIdentity(record);
        record.insert("sameDrag", identity(m_drag) == m_dragIdentity);
        record.insert("dragSourceIsPortal", m_drag->source() == m_window);
        record.insert("delivery", QString::number(m_dragDelivery));
        record.insert("deliveryType", m_dragDeliveryType);
        record.insert("deliverySpontaneous", m_dragDeliverySpontaneous);
        if (!pixmap.isNull()) {
            // At most 16 MiB of normalized pixels and two PNGs per case. Refuse an
            // oversized preview rather than scale, crop, fabricate, or mis-hash it.
            if (pixmap.width() > 4096 || pixmap.height() > 4096
                || qint64(pixmap.width()) * pixmap.height() > 4 * 1024 * 1024) {
                record.insert("previewError", "Native pixmap exceeds bounded evidence size");
                f135::publish(record);
                fail(QStringLiteral("preview"), QStringLiteral("Native pixmap exceeds bounded evidence size"));
                return false;
            }
            const QImage pixels = pixmap.toImage().convertToFormat(QImage::Format_RGBA8888);
            if (pixels.isNull()) {
                fail(QStringLiteral("preview"), QStringLiteral("Native pixmap pixel extraction failed"));
                return false;
            }
            QCryptographicHash digest(QCryptographicHash::Sha256);
            const qsizetype rowBytes = qsizetype(pixels.width()) * 4;
            for (int y = 0; y < pixels.height(); ++y)
                digest.addData(QByteArrayView(reinterpret_cast<const char *>(pixels.constScanLine(y)), rowBytes));
            record.insert("sha256", QString::fromLatin1(digest.result().toHex()));
            record.insert("hashPixels", "RGBA8888; row-major; width*4 bytes per row; no padding");
            record.insert("devicePixelRatio", pixmap.devicePixelRatio());
            const QString path = QStringLiteral("/evidence/f135-%1-%2-%3-%4.png")
                .arg(QGuiApplication::platformName(), QString::fromLatin1(m_case))
                .arg(QCoreApplication::applicationPid()).arg(QLatin1String(event));
            QSaveFile file(path);
            if (!file.open(QIODevice::WriteOnly) || !pixels.save(&file, "PNG") || !file.commit()) {
                record.insert("previewError", QStringLiteral("Could not save bounded own preview: ") + file.errorString());
                f135::publish(record);
                fail(QStringLiteral("preview"), QStringLiteral("Could not save bounded own preview"));
                return false;
            }
            record.insert("previewFile", path);
        }
        f135::publish(record);
        return true;
    }

    void dragStarted()
    {
        if (m_started) {
            fail(QStringLiteral("drag"), QStringLiteral("More than one native drag was started in this case"));
            return;
        }
        m_started = true;
        m_dragDelivery = m_app.delivery();
        m_dragDeliveryType = m_app.deliveryType();
        m_dragDeliverySpontaneous = m_app.deliverySpontaneous();
        m_preExecLoopLevel = QThread::currentThread()->loopLevel();
        const auto drags = m_window->findChildren<QDrag *>(QString(), Qt::FindDirectChildrenOnly);
        if (drags.size() != 1 || drags.first()->source() != m_window || !m_source
            || !m_source->dragging() || !m_dragDelivery) {
            fail(QStringLiteral("drag"), QStringLiteral("Could not identify the production QDrag at dragStarted"));
            return;
        }
        m_drag = drags.first();
        m_dragIdentity = identity(m_drag);
        connect(m_drag, &QDrag::actionChanged, this, [this](Qt::DropAction action) {
            // An offered action is diagnostic, not the result returned by exec.
            f135::publish({{"e", "action"}, {"id", m_id}, {"dragObject", m_dragIdentity},
                           {"action", int(action)}, {"deliveryReturned", m_returned}});
        });
        connect(m_drag, &QObject::destroyed, this, [this] { m_dragDestroyed = true; });
        if (!publishPixmap("preview"))
            return;
        // A posted callback can run here only after the production slot enters
        // QDrag::exec. The notify-return observer distinguishes an early return.
        QTimer::singleShot(0, this, [this] {
            if (m_returned || !m_drag || m_finished.has_value()
                || QThread::currentThread()->loopLevel() <= m_preExecLoopLevel
                || (m_source && !m_source->dragging())) {
                if (observeTouch()) return; // Touch QPA can decline start_drag before a nested loop exists.
                fail(QStringLiteral("drag"), QStringLiteral("No observation inside the real native drag loop"));
                return;
            }
            m_active = true;
            if (publishPixmap("active"))
                m_activeObserved = true;
            if (m_stopping && !observeIndependentTap())
                QDrag::cancel();
        });
    }

    void settled()
    {
        if (m_settled)
            return;
        m_settled = true;
        m_active = false;
        if (!observeTouch() && !m_activeObserved && !m_exitCode)
            fail(QStringLiteral("drag"), QStringLiteral("Native delivery returned without an active-loop observation"));
        auto record = storeRecord("settled", m_store, m_id, m_guard, m_finished);
        addIdentity(record);
        record.insert("deliveryReturned", m_returned);
        record.insert("returnLoopLevel", m_returnLoopLevel);
        record.insert("preExecLoopLevel", m_preExecLoopLevel);
        record.insert("activeObserved", m_activeObserved);
        record.insert("finishedEmissions", m_finishedEmissions);
        record.insert("sourceAliveAtReturn", m_sourceAliveAtReturn);
        record.insert("dragDestroyed", m_dragDestroyed);
        record.insert("cancelRequests", m_cancelRequests);
        record.insert("selected", selectionIs(m_id));
        record.insert("storeError", m_store.error());
        f135::publish(record);
        if (m_stopping)
            m_app.exit(m_exitCode);
    }

    void fail(const QString &stage, const QString &reason)
    {
        if (!m_exitCode)
            f135::publish({{"e", "error"}, {"stage", stage}, {"reason", reason}});
        m_exitCode = 2;
        stop();
    }

    void stop()
    {
        m_stopping = true;
        m_input.setEnabled(false);
        if (m_started && !m_returned && !observeIndependentTap()) {
            // This callback also handles failures detected synchronously before
            // exec; cancellation must wait until the native nested loop exists.
            QTimer::singleShot(0, this, [this] {
                if (!m_returned)
                    QDrag::cancel();
            });
        } else {
            m_app.exit(m_exitCode);
        }
    }

    void readControl()
    {
        char bytes[32];
        ssize_t size;
        do {
            size = ::read(STDIN_FILENO, bytes, sizeof bytes);
        } while (size < 0 && errno == EINTR);
        if (size == 0) {
            stop();
            return;
        }
        if (size < 0) {
            fail(QStringLiteral("control"), QStringLiteral("Could not read the private control pipe"));
            return;
        }
        for (ssize_t i = 0; i < size && !m_stopping; ++i) {
            const char ch = bytes[i];
            if (ch == 'p' && !m_stopPrefix && observeTouch() && m_ready) {
                auto row = storeRecord("touch-state", m_store, m_id, m_guard, m_finished);
                row.insert("started", m_started); row.insert("deliveryReturned", m_returned);
                row.insert("dragging", m_source && m_source->dragging()); row.insert("cancelRequests", m_cancelRequests);
                if (qEnvironmentVariableIsSet("W5_OBSERVE_TOUCH_TAP")) observeRows(row);
                f135::publish(row);
                continue;
            }
            if (m_stopPrefix) {
                if (ch != "STOP"[m_stopPrefix]) {
                    fail(QStringLiteral("control"), QStringLiteral("Invalid private STOP command"));
                    return;
                }
                if (++m_stopPrefix == 4)
                    stop();
            } else if (ch == 'S') {
                m_stopPrefix = 1;
            } else if (ch == 'c' && !observeIndependentTap()) {
                if (!m_started || m_returned || !m_drag) {
                    fail(QStringLiteral("control"), QStringLiteral("Cancel requested without a current own-process drag"));
                    return;
                }
                ++m_cancelRequests;
                QDrag::cancel();
            } else if (ch != '\n' && ch != '\r') {
                fail(QStringLiteral("control"), QStringLiteral("Unknown private control command"));
                return;
            }
        }
    }

    ObservedApplication &m_app;
    DeskStore &m_store;
    PlatformBridge &m_platform;
    ExtensionHost &m_extensions;
    QQuickWindow *m_window;
    QByteArray m_case;
    QSocketNotifier m_input;
    QString m_id, m_guard, m_sourceIdentity, m_sourceClass, m_tileIdentity, m_tileQmlUrl, m_dragIdentity;
    QPointer<DeskDragSource> m_source;
    QPointer<QQuickItem> m_tile;
    QPointer<QDrag> m_drag;
    QPointF m_handle;
    Qt::WindowFlags m_readyFlags;
    WId m_readyWin = 0;
    std::optional<bool> m_finished;
    quint64 m_dragDelivery = 0;
    int m_dragDeliveryType = int(QEvent::None);
    int m_preExecLoopLevel = 0, m_returnLoopLevel = 0, m_finishedEmissions = 0;
    int m_globalEnters = 0, m_cancelRequests = 0, m_stopPrefix = 0, m_exitCode = 0;
    bool m_ready = false, m_started = false, m_active = false, m_activeObserved = false;
    bool m_returned = false, m_settled = false, m_stopping = false, m_manualUnchanged = true;
    bool m_sourceDestroyed = false, m_tileDestroyed = false, m_dragDestroyed = false;
    bool m_sourceAliveAtReturn = false, m_dragDeliverySpontaneous = false;
};

} // namespace

int main(int argc, char **argv)
{
    // This must precede QApplication, any GUI initialization, and every production
    // service constructor. The caller supplies a fresh private profile per case.
    if (!f135::isolated() || qgetenv("QT_SCALE_FACTOR") != "1"
        || qEnvironmentVariableIsEmpty("XDG_CONFIG_HOME")
        || qEnvironmentVariableIsEmpty("XDG_DATA_HOME")
        || qEnvironmentVariableIsEmpty("XDG_CACHE_HOME")) {
        std::fputs("F135 source refuses to run outside the private sandbox/profile\n", stderr);
        return 77;
    }
    const bool cold = argc == 4 && QByteArray(argv[1]) == "--cold";
    const QByteArray testCase = argc == 2 ? QByteArray(argv[1]) : QByteArray();
    if (!cold && !f135::allowedCase(testCase)) {
        std::fputs("usage: source CASE | source --cold SELECTED_ID GUARD_ID\n", stderr);
        return 2;
    }
    const QString selectedId = cold ? QString::fromUtf8(argv[2]) : QString();
    const QString guardId = cold ? QString::fromUtf8(argv[3]) : QString();
    ObservedApplication app(argc, argv);
    QCoreApplication::setOrganizationName(QStringLiteral("W5-F135"));
    QCoreApplication::setApplicationName(QStringLiteral("f135-source"));
    app.setQuitOnLastWindowClosed(false);
    DeskStore store;
    if (cold) {
        auto record = storeRecord("cold", store, selectedId, guardId);
        record.insert("pid", qint64(QCoreApplication::applicationPid()));
        record.insert("storeError", store.error());
        f135::publish(record);
        return store.error().isEmpty() ? 0 : 2;
    }

    PlatformBridge platform;
    ExtensionHost extensions; // Real host, deliberately no transport or remote Main.
    QQmlApplicationEngine engine;
    engine.setInitialProperties({{"store", QVariant::fromValue(&store)},
                                 {"platform", QVariant::fromValue(&platform)},
                                 {"extensions", QVariant::fromValue(&extensions)}});
    engine.loadFromModule("Gxde.Desktop", "PortalWindow");
    const auto roots = engine.rootObjects();
    auto *window = roots.size() == 1 ? qobject_cast<QQuickWindow *>(roots.first()) : nullptr;
    if (!window || window->objectName() != QStringLiteral("portalWindow")) {
        f135::publish({{"e", "error"}, {"stage", "module"},
                       {"reason", "Compiled Gxde.Desktop PortalWindow did not load"}});
        return 2;
    }
    Source source(app, store, platform, extensions, window, testCase);
    QTimer::singleShot(0, &source, [&source] { source.prepare(); });
    return app.exec();
}
