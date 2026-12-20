#include "../f135/isolation.h"
#include "../../../gxde-aios-desktop/tests/PortalServiceFixture.h"

#include "desk/DeskDragSource.h"
#include "desk/DeskStore.h"
#include "extensions/ExtensionHost.h"
#include "platform/PlatformBridge.h"

#include <QApplication>
#include <QCryptographicHash>
#include <QElapsedTimer>
#include <QEventPoint>
#include <QHash>
#include <QJSValue>
#include <QJsonArray>
#include <QPointer>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSocketNotifier>
#include <QThread>
#include <QTimer>
#include <QTouchEvent>
#include <QtQml/qqmlextensionplugin.h>

#include <array>
#include <cerrno>
#include <functional>
#include <optional>
#include <unistd.h>

Q_IMPORT_QML_PLUGIN(GxdeNativePlugin)
Q_IMPORT_QML_PLUGIN(GxdeDesktopPlugin)

namespace {

QObject *objectProperty(const QObject *object, const char *name)
{
    if (!object)
        return nullptr;
    QVariant value = object->property(name);
    if (value.metaType() == QMetaType::fromType<QJSValue>())
        value = value.value<QJSValue>().toVariant();
    return value.value<QObject *>();
}

QQuickItem *visualItem(QQuickItem *root, const QString &name)
{
    if (!root)
        return nullptr;
    if (root->objectName() == name)
        return root;
    for (auto *child : root->childItems()) {
        if (auto *found = visualItem(child, name))
            return found;
    }
    return nullptr;
}

// The delivery which emitted dragStarted cannot return until the production
// QDrag::exec and completeDrag have returned, even if the delegate was destroyed.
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

class ReuseSource final : public QObject
{
public:
    ReuseSource(ObservedApplication &app, DeskStore &store, PlatformBridge &platform,
                ExtensionHost &extensions, QQuickWindow *window)
        : m_app(app), m_store(store), m_platform(platform), m_extensions(extensions),
          m_window(window), m_input(STDIN_FILENO, QSocketNotifier::Read, this)
    {
        m_app.deliveryReturned = [this](quint64 delivery) { deliveryReturned(delivery); };
        connect(&m_input, &QSocketNotifier::activated, this, [this] { readControl(); });
        connect(&m_readiness, &QTimer::timeout, this, [this] { checkReadiness(); });
        connect(&m_store, &DeskStore::itemsChanged, this, [this] {
            // ListView can replace delegates after the model notification returns.
            QTimer::singleShot(0, this, [this] { refreshRows(); });
        });
        m_window->installEventFilter(this);
    }

    ~ReuseSource() override
    {
        m_app.deliveryReturned = {};
        m_window->removeEventFilter(this);
    }

    void prepare(const std::array<QByteArray, 2> &samples)
    {
        if (m_stopping)
            return;
        if (!m_store.error().isEmpty() || !m_store.items().isEmpty()) {
            fail("profile", QStringLiteral("Expected an empty readable private DeskStore: ") + m_store.error());
            return;
        }
        if (objectProperty(m_window, "store") != &m_store
            || objectProperty(m_window, "platform") != &m_platform
            || objectProperty(m_window, "extensions") != &m_extensions) {
            fail("portal", QStringLiteral("Compiled PortalWindow did not retain the real production dependencies"));
            return;
        }
        for (size_t i = 0; i < m_rows.size(); ++i) {
            const auto ids = PortalTest::stage(m_store, {QVariantMap{
                {QStringLiteral("name"), i == 0 ? QStringLiteral("F133 A") : QStringLiteral("F133 B")},
                {QStringLiteral("text"), QString::fromUtf8(samples[i])}}});
            if (ids.size() != 1 || ids.first().isEmpty()) {
                fail("seed", QStringLiteral("Real addAttachments did not create one row: ") + m_store.error());
                return;
            }
            m_rows[i].id = ids.first();
            const auto row = m_store.item(m_rows[i].id);
            if (row.value(QStringLiteral("text")).toString().toUtf8() != samples[i]
                || row.value(QStringLiteral("mime")).toString() != QStringLiteral("text/plain")
                || row.value(QStringLiteral("pinned")).toBool()
                || !row.value(QStringLiteral("available")).toBool()) {
                fail("seed", QStringLiteral("DeskStore did not preserve the exact available, unpinned UTF-8 row"));
                return;
            }
        }
        if (m_rows[0].id == m_rows[1].id || m_store.items().size() != 2 || !m_store.error().isEmpty()) {
            fail("seed", QStringLiteral("The two samples did not produce independent real rows"));
            return;
        }

        // The compiled root is our ordinary owned toplevel, not a native overlay.
        // Selection stays entirely under the production controls' touch handling.
        m_window->setFlags(Qt::Window);
        m_window->show();
        m_wait.start();
        m_readiness.start(10);
        checkReadiness();
    }

private:
    struct Attempt {
        quint64 delivery;
        int generation;
        QPointer<DeskDragSource> source;
        bool returned = false;
        bool lost = false;
        std::optional<bool> confirmedExternal;
    };
    struct Row {
        QString id;
        QPointer<QQuickItem> tile;
        QPointer<QQuickItem> selectArea;
        QPointer<DeskDragSource> handle;
        int starts = 0;
        int finishes = 0;
        int returns = 0;
        std::optional<Attempt> attempt;
    };

    void refreshRows()
    {
        for (auto &row : m_rows) {
            if (row.id.isEmpty())
                continue;
            row.tile = visualItem(m_window->contentItem(), QStringLiteral("deskItem_") + row.id);
            row.handle = qobject_cast<DeskDragSource *>(visualItem(row.tile, QStringLiteral("deskDrag_") + row.id));
            row.selectArea = nullptr;
            if (!row.tile || objectProperty(row.tile, "store") != &m_store)
                continue;
            auto *content = qobject_cast<QQuickItem *>(objectProperty(row.tile, "contentItem"));
            if (!content)
                continue;
            for (auto *child : content->childItems()) {
                if (child->inherits("QQuickMouseArea")
                    && (child->property("acceptedButtons").toInt() & int(Qt::LeftButton))) {
                    row.selectArea = child;
                    break;
                }
            }
            if (row.handle && row.handle->store() == &m_store && row.handle->itemId() == row.id)
                watch(row.handle);
        }
    }

    void watch(DeskDragSource *source)
    {
        if (m_watched.contains(source))
            return;
        const int generation = ++m_generation;
        m_watched.insert(source, generation);
        connect(source, &DeskDragSource::dragStarted, this,
                [this, source, generation] { started(source, generation); }, Qt::DirectConnection);
        connect(source, &DeskDragSource::dragFinished, this,
                [this, source, generation](bool confirmed) { finished(source, generation, confirmed); },
                Qt::DirectConnection);
        connect(source, &QObject::destroyed, this, [this, source, generation] {
            m_watched.remove(source);
            for (auto &row : m_rows) {
                if (!row.attempt || row.attempt->generation != generation)
                    continue;
                row.attempt->lost = true;
                f135::publish({{"e", "delegate-lost"}, {"id", row.id}, {"sequence", row.starts},
                               {"sourceGeneration", generation}, {"returned", row.attempt->returned},
                               {"finishedSignal", row.attempt->confirmedExternal.has_value()}});
            }
            QTimer::singleShot(0, this, [this] { refreshRows(); });
        });
    }

    void started(DeskDragSource *source, int generation)
    {
        for (auto &row : m_rows) {
            if (source->itemId() != row.id)
                continue;
            ++row.starts;
            if (row.attempt && !row.attempt->returned) {
                fail("observer", QStringLiteral("A row started another drag before its previous delivery returned"));
                return;
            }
            row.attempt = Attempt{m_app.delivery(), generation, source};
            f135::publish({{"e", "begin"}, {"id", row.id}, {"sequence", row.starts},
                           {"sourceGeneration", generation}, {"dragging", source->dragging()},
                           {"delivery", QString::number(m_app.delivery())},
                           {"deliveryType", m_app.deliveryType()},
                           {"deliverySpontaneous", m_app.deliverySpontaneous()},
                           {"currentId", m_window->property("currentId").toString()}});
            if (!m_app.delivery() || source->store() != &m_store)
                fail("observer", QStringLiteral("A real drag signal had no observable delivery or the wrong store"));
            return;
        }
        fail("observer", QStringLiteral("A production handle started with an unknown row ID"));
    }

    void finished(DeskDragSource *source, int generation, bool confirmed)
    {
        for (auto &row : m_rows) {
            if (!row.attempt || row.attempt->generation != generation
                || row.attempt->confirmedExternal.has_value())
                continue;
            ++row.finishes;
            row.attempt->confirmedExternal = confirmed;
            // This boolean is the production confirmation signal, not proof that a
            // target read bytes. Target-byte evidence belongs to the separate receiver.
            f135::publish({{"e", "end"}, {"id", row.id}, {"sequence", row.starts},
                           {"sourceGeneration", generation}, {"confirmedExternal", confirmed},
                           {"dragging", source->dragging()}, {"returned", row.attempt->returned}});
            return;
        }
        fail("observer", QStringLiteral("A dragFinished signal had no matching observed start"));
    }

    void deliveryReturned(quint64 delivery)
    {
        for (auto &row : m_rows) {
            if (!row.attempt || row.attempt->returned || row.attempt->delivery != delivery)
                continue;
            auto &attempt = *row.attempt;
            attempt.returned = true;
            ++row.returns;
            f135::publish({{"e", "return"}, {"id", row.id}, {"sequence", row.starts},
                           {"sourceGeneration", attempt.generation}, {"delivery", QString::number(delivery)},
                           {"returned", true}, {"lost", attempt.lost},
                           {"sourceAlive", !attempt.source.isNull()},
                           {"dragging", attempt.source ? QJsonValue(attempt.source->dragging()) : QJsonValue(QJsonValue::Null)},
                           {"finishedSignal", attempt.confirmedExternal.has_value()},
                           {"loopLevel", QThread::currentThread()->loopLevel()}});
        }
    }

    QJsonValue point(QQuickItem *item, const QPointF &local) const
    {
        if (!item || item->window() != m_window || !m_window->isVisible() || !m_window->isExposed()
            || item->width() <= 0 || item->height() <= 0 || !item->contains(local))
            return QJsonValue::Null;
        const auto scene = item->mapToScene(local);
        if (!QRectF(QPointF(), m_window->size()).contains(scene))
            return QJsonValue::Null;
        for (auto *ancestor = item; ancestor; ancestor = ancestor->parentItem()) {
            if (!ancestor->isVisible() || !ancestor->isEnabled()
                || (ancestor->clip() && !ancestor->contains(ancestor->mapFromScene(scene))))
                return QJsonValue::Null;
        }
        return QJsonArray{scene.x(), scene.y()};
    }

    QJsonObject state(const char *event) const
    {
        QJsonObject record{{"e", QLatin1String(event)}, {"ready", m_ready},
                           {"a", m_rows[0].id}, {"b", m_rows[1].id},
                           {"currentId", m_window->property("currentId").toString()},
                           {"width", m_window->width()}, {"height", m_window->height()},
                           {"devicePixelRatio", m_window->devicePixelRatio()},
                           {"automaticOpening", m_window->property("automaticOpening").toBool()},
                           {"storeError", m_store.error()}};
        for (size_t i = 0; i < m_rows.size(); ++i) {
            const auto &row = m_rows[i];
            const QString suffix = i == 0 ? QStringLiteral("A") : QStringLiteral("B");
            const auto stored = m_store.item(row.id);
            const bool validHandle = row.handle && row.handle->store() == &m_store && row.handle->itemId() == row.id;
            const bool active = row.attempt && !row.attempt->returned;
            // An active delegate disappearing is unknown dragging state, not a
            // cancellation or a successful return. Keep its attempt independently.
            const auto *dragSource = active ? row.attempt->source.data() : row.handle.data();
            record.insert("handle" + suffix, validHandle
                ? point(row.handle, row.handle->boundingRect().center()) : QJsonValue(QJsonValue::Null));
            record.insert("tap" + suffix, row.selectArea
                ? point(row.selectArea, row.selectArea->boundingRect().center()) : QJsonValue(QJsonValue::Null));
            record.insert("kept" + suffix, !stored.isEmpty());
            record.insert("hash" + suffix, stored.isEmpty() ? QJsonValue(QJsonValue::Null)
                : QJsonValue(QString::fromLatin1(QCryptographicHash::hash(
                    stored.value(QStringLiteral("text")).toString().toUtf8(), QCryptographicHash::Sha256).toHex())));
            record.insert("pinned" + suffix, stored.value(QStringLiteral("pinned")).toBool());
            record.insert("dragging" + suffix, dragSource ? QJsonValue(dragSource->dragging()) : QJsonValue(QJsonValue::Null));
            record.insert("sourceAlive" + suffix, !row.handle.isNull());
            record.insert("sourceGeneration" + suffix, m_watched.value(row.handle.data()));
            record.insert("active" + suffix, active);
            record.insert("returned" + suffix, row.attempt && row.attempt->returned);
            record.insert("lost" + suffix, row.attempt && row.attempt->lost);
            record.insert("starts" + suffix, row.starts);
            record.insert("finishes" + suffix, row.finishes);
            record.insert("returns" + suffix, row.returns);
        }
        return record;
    }

    void checkReadiness()
    {
        if (m_stopping || m_ready)
            return;
        refreshRows();
        if (m_window->isExposed() && m_window->isVisible()) {
            auto record = state("ready");
            if (record.value("handleA").isArray() && record.value("handleB").isArray()
                && record.value("tapA").isArray() && record.value("tapB").isArray()) {
                m_ready = true;
                m_readiness.stop();
                record.insert("ready", true);
                record.insert("pid", qint64(QCoreApplication::applicationPid()));
                record.insert("qpa", QGuiApplication::platformName());
                record.insert("portalClass", QString::fromLatin1(m_window->metaObject()->className()));
                if (auto *context = QQmlEngine::contextForObject(m_window))
                    record.insert("portalQmlUrl", context->baseUrl().toString());
                record.insert("coordinates", "client-local Qt Quick scene; live production handles and tile MouseAreas");
                record.insert("setup", "real DeskStore.addAttachments; no selection or input injection");
                record.insert("storeDirectory", m_store.dataDirectory());
                f135::publish(record);
                return;
            }
        }
        if (m_wait.elapsed() >= 5000)
            fail("readiness", QStringLiteral("PortalWindow and both production handles/select areas did not become usable"));
    }

    bool eventFilter(QObject *object, QEvent *event) override
    {
        if (object != m_window)
            return false;
        switch (event->type()) {
        case QEvent::TouchBegin:
        case QEvent::TouchUpdate:
        case QEvent::TouchEnd:
        case QEvent::TouchCancel:
            break;
        default:
            return false;
        }
        // Bind replacement delegates before this real native delivery can use them.
        refreshRows();
        const auto *touch = static_cast<QTouchEvent *>(event);
        const bool touchscreen = touch->pointingDevice()
            && touch->pointingDevice()->type() == QInputDevice::DeviceType::TouchScreen;
        const auto publish = [&](const char *phase, int id, const QPointF &position, bool pointFromEvent) {
            f135::publish({{"e", "touch"}, {"phase", QLatin1String(phase)}, {"id", id},
                           {"spontaneous", event->spontaneous()}, {"touchscreen", touchscreen},
                           {"window", m_window->objectName()}, {"eventType", int(event->type())},
                           {"pointFromEvent", pointFromEvent}, {"x", position.x()}, {"y", position.y()}});
        };
        if (event->type() == QEvent::TouchCancel) {
            // Qt cancellation may carry no points. Correlate those IDs with the
            // previously observed contact, explicitly without claiming a Qt point.
            for (const auto &p : touch->points()) {
                publish("cancel", p.id(), p.position(), true);
                m_contacts.remove(p.id());
            }
            for (auto it = m_contacts.cbegin(); it != m_contacts.cend(); ++it)
                publish("cancel", it.key(), it.value(), false);
            if (touch->points().isEmpty() && m_contacts.isEmpty())
                publish("cancel", -1, QPointF(), false);
            m_contacts.clear();
            return false;
        }
        for (const auto &p : touch->points()) {
            const char *phase = nullptr;
            switch (p.state()) {
            case QEventPoint::State::Pressed: phase = "down"; break;
            case QEventPoint::State::Updated: phase = "motion"; break;
            case QEventPoint::State::Released: phase = "up"; break;
            default: continue;
            }
            publish(phase, p.id(), p.position(), true);
            if (p.state() == QEventPoint::State::Released)
                m_contacts.remove(p.id());
            else
                m_contacts.insert(p.id(), p.position());
        }
        return false;
    }

    void readControl()
    {
        char bytes[64];
        ssize_t size;
        do {
            size = ::read(STDIN_FILENO, bytes, sizeof bytes);
        } while (size < 0 && errno == EINTR);
        if (size == 0) {
            stop(0);
            return;
        }
        if (size < 0) {
            if (errno != EAGAIN && errno != EWOULDBLOCK)
                fail("control", QStringLiteral("Could not read the private control pipe"));
            return;
        }
        for (ssize_t i = 0; i < size && !m_stopping; ++i) {
            switch (bytes[i]) {
            case 'p':
                refreshRows();
                f135::publish(state("state"));
                break;
            case 'q':
                stop(0);
                break;
            case ' ': case '\t': case '\r': case '\n':
                break;
            default:
                fail("control", QStringLiteral("Only p and q are accepted control commands"));
                break;
            }
        }
    }

    void fail(const char *stage, const QString &reason)
    {
        f135::publish({{"e", "error"}, {"stage", QLatin1String(stage)}, {"reason", reason}});
        stop(2);
    }

    void stop(int code)
    {
        m_stopping = true;
        m_input.setEnabled(false);
        m_readiness.stop();
        // Process shutdown only: no drag start, cancel, or fabricated input request.
        m_app.exit(code);
    }

    ObservedApplication &m_app;
    DeskStore &m_store;
    PlatformBridge &m_platform;
    ExtensionHost &m_extensions;
    QQuickWindow *m_window;
    QSocketNotifier m_input;
    QTimer m_readiness;
    QElapsedTimer m_wait;
    std::array<Row, 2> m_rows;
    QHash<DeskDragSource *, int> m_watched;
    QHash<int, QPointF> m_contacts;
    int m_generation = 0;
    bool m_ready = false;
    bool m_stopping = false;
};

} // namespace

int main(int argc, char **argv)
{
    // Guard before QApplication and every real production service constructor.
    if (!f135::isolated() || qgetenv("QT_QPA_PLATFORM") != "wayland"
        || qgetenv("WAYLAND_DISPLAY") != "f135-reuse" || !qEnvironmentVariableIsEmpty("WAYLAND_SOCKET")
        || qgetenv("QT_SCALE_FACTOR") != "1" || qEnvironmentVariableIsEmpty("XDG_CONFIG_HOME")
        || qEnvironmentVariableIsEmpty("XDG_DATA_HOME") || qEnvironmentVariableIsEmpty("XDG_CACHE_HOME")) {
        std::fputs("F133 reuse source refuses to run outside the private Wayland sandbox/profile\n", stderr);
        return 77;
    }
    if (argc != 2 || QByteArray(argv[1]) != "reuse") {
        std::fputs("usage: reuse-source reuse\n", stderr);
        return 2;
    }
    const std::array<QByteArray, 2> samples{qgetenv("F133_SAMPLE_A"), qgetenv("F133_SAMPLE_B")};
    if (samples[0].isEmpty() || samples[1].isEmpty() || samples[0] == samples[1]
        || QString::fromUtf8(samples[0]).toUtf8() != samples[0]
        || QString::fromUtf8(samples[1]).toUtf8() != samples[1]) {
        f135::publish({{"e", "error"}, {"stage", "samples"},
                       {"reason", "F133_SAMPLE_A and F133_SAMPLE_B must contain distinct nonempty valid UTF-8"}});
        return 2;
    }

    ObservedApplication app(argc, argv);
    QCoreApplication::setOrganizationName(QStringLiteral("W5-F133"));
    QCoreApplication::setApplicationName(QStringLiteral("f133-reuse-source"));
    app.setQuitOnLastWindowClosed(false);
    DeskStore store;
    PortalTestSession session(QDir::homePath());
    session.bind(store);
    PlatformBridge platform;
    ExtensionHost extensions;
    QQmlApplicationEngine engine;
    engine.setInitialProperties({{"store", QVariant::fromValue(&store)},
                                 {"platform", QVariant::fromValue(&platform)},
                                 {"extensions", QVariant::fromValue(&extensions)},
                                 {"preferredManualSize", QSize(940, 720)}});
    engine.loadFromModule("Gxde.Desktop", "PortalWindow");
    const auto roots = engine.rootObjects();
    auto *window = roots.size() == 1 ? qobject_cast<QQuickWindow *>(roots.first()) : nullptr;
    if (!window || window->objectName() != QStringLiteral("portalWindow")) {
        f135::publish({{"e", "error"}, {"stage", "module"},
                       {"reason", "Compiled Gxde.Desktop PortalWindow did not load"}});
        return 2;
    }
    ReuseSource source(app, store, platform, extensions, window);
    QTimer::singleShot(0, &source, [&source, &samples] { source.prepare(samples); });
    return app.exec();
}
