#include "../../native_channel.h"
#include "../portal_session.h"
#include "../pipewire_capture.h"
#include <QColor>
#include <QDBusError>
#include <QDBusObjectPath>

#include <QDBusVirtualObject>
#include <QElapsedTimer>
#include <QProcess>
#include <QSignalSpy>
#include <QTest>
#include <QUuid>
#include <spa/buffer/meta.h>
#include <array>
#include <atomic>
#include <sys/socket.h>
#include <unistd.h>

using namespace gxde::platform;
using namespace gxde::platform::detail;
Q_DECLARE_METATYPE(gxde::platform::Code)

namespace {
const QString portalName = QStringLiteral("org.freedesktop.portal.Desktop");
const QString portalPath = QStringLiteral("/org/freedesktop/portal/desktop");
const QString screenCastName = QStringLiteral("org.freedesktop.portal.ScreenCast");
const QString requestName = QStringLiteral("org.freedesktop.portal.Request");
const QString sessionName = QStringLiteral("org.freedesktop.portal.Session");

QString uniqueName()
{
    return QStringLiteral("wayland_test_") + QUuid::createUuid().toString(QUuid::Id128);
}

ComputerWindow picker()
{
    return {QStringLiteral("portal:window-picker"), QString(), QString(), Channel::WaylandPortal};
}
} // namespace

class MockPortal final : public QDBusVirtualObject {
    Q_OBJECT
public:
    explicit MockPortal(QDBusConnection connection) : bus(std::move(connection)) {}
    QDBusConnection bus;
    uint version = 6, sources = 2, sourceType = 2, streamCount = 1, responseCode = 0;
    bool sourceTypePresent = true, serialPresent = true, malformedStreams = false;
    bool alternateHandle = false, foreignHandle = false, malformedSession = false, malformedFd = false;
    bool responseFirst = true;
    int replyDelay = 0, responseDelay = 0, remoteOpens = 0, sessionCloses = 0, requestCloses = 0;
    QString responseMethod = QStringLiteral("Start"), denyMethod, heldMethod, closeOnMethod;
    QString lastSession, lastRequest;
    QVariantMap createOptions, sourceOptions, startOptions;
    QStringList calls;
    QHash<QString, QString> sessions, requests;
    QHash<QString, QDBusUnixFileDescriptor> peers;
    QSet<QString> clients, vanishedClients;

    bool publish()
    {
        return bus.registerVirtualObject(portalPath, this, QDBusConnection::SubPath) &&
               bus.connect(QStringLiteral("org.freedesktop.DBus"), QStringLiteral("/org/freedesktop/DBus"),
                   QStringLiteral("org.freedesktop.DBus"), QStringLiteral("NameOwnerChanged"),
                   this, SLOT(ownerChanged(QString,QString,QString))) &&
               bus.registerService(portalName);
    }

    QString introspect(const QString &) const override
    {
        return QStringLiteral("<interface name=\"org.freedesktop.portal.ScreenCast\"/>"
                              "<interface name=\"org.freedesktop.portal.Request\"/>"
                              "<interface name=\"org.freedesktop.portal.Session\"/>");
    }

    void revoke(const QString &session)
    {
        sessions.remove(session);
        peers.remove(session);
        auto signal = QDBusMessage::createSignal(session, sessionName, QStringLiteral("Closed"));
        signal << QVariantMap();
        bus.send(signal);
    }

    void respond(const QString &request, uint code, const QVariantMap &values)
    {
        auto signal = QDBusMessage::createSignal(request, requestName, QStringLiteral("Response"));
        signal << code << values;
        bus.send(signal);
        requests.remove(request);
    }

    bool handleMessage(const QDBusMessage &message, const QDBusConnection &) override
    {
        const QString name = message.member();
        calls.append(message.interface() + QLatin1Char('.') + name);
        if (message.interface() == requestName && name == QStringLiteral("Close")) {
            requestCloses += requests.remove(message.path());
            bus.send(message.createReply());
            return true;
        }
        if (message.interface() == sessionName && name == QStringLiteral("Close")) {
            sessionCloses += sessions.remove(message.path());
            peers.remove(message.path());
            bus.send(message.createReply());
            return true;
        }
        if (name == denyMethod) {
            bus.send(message.createErrorReply(QStringLiteral("org.freedesktop.portal.Error.NotAllowed"),
                                               QStringLiteral("Denied by administrator")));
            return true;
        }
        if (message.interface() == QStringLiteral("org.freedesktop.DBus.Properties") &&
            name == QStringLiteral("GetAll")) {
            if (message.arguments().front().toString() != screenCastName) {
                bus.send(message.createErrorReply(QDBusError::UnknownInterface, QStringLiteral("No input portal")));
                return true;
            }
            const QVariantMap properties{{QStringLiteral("version"), version},
                {QStringLiteral("AvailableSourceTypes"), sources}};
            bus.send(message.createReply(QVariantList{properties}));
            return true;
        }
        if (message.interface() != screenCastName) {
            bus.send(message.createErrorReply(QDBusError::UnknownInterface, QStringLiteral("No such portal")));
            return true;
        }
        if (name == QStringLiteral("OpenPipeWireRemote")) {
            ++remoteOpens;
            if (malformedFd) {
                bus.send(message.createReply(QVariantList{uint(4)}));
                return true;
            }
            const QString session = qvariant_cast<QDBusObjectPath>(message.arguments().front()).path();
            int sockets[2];
            if (::socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, sockets) != 0) {
                bus.send(message.createErrorReply(QDBusError::Failed, QStringLiteral("socketpair failed")));
                return true;
            }
            QDBusUnixFileDescriptor client, peer;
            client.giveFileDescriptor(sockets[0]);
            peer.giveFileDescriptor(sockets[1]);
            peers.insert(session, peer);
            bus.send(message.createReply(QVariantList{QVariant::fromValue(client)}));
            return true;
        }
        if (name != QStringLiteral("CreateSession") && name != QStringLiteral("SelectSources") &&
            name != QStringLiteral("Start")) {
            bus.send(message.createErrorReply(QDBusError::UnknownMethod, QStringLiteral("No such method")));
            return true;
        }
        const auto options = qdbus_cast<QVariantMap>(message.arguments().back());
        QString sender = message.service().mid(1);
        sender.replace(QLatin1Char('.'), QLatin1Char('_'));
        QString path = portalPath + QStringLiteral("/request/") + sender + QLatin1Char('/') +
                       options.value(QStringLiteral("handle_token")).toString();
        if (alternateHandle)
            path += QStringLiteral("_returned");
        if (foreignHandle)
            path = portalPath + QStringLiteral("/request/foreign/not_owned");
        lastRequest = path;
        requests.insert(path, message.service());
        QVariantMap values;
        if (name == QStringLiteral("CreateSession")) {
            createOptions = options;
            const QString session = portalPath + QStringLiteral("/session/") + sender + QLatin1Char('/') +
                                    options.value(QStringLiteral("session_handle_token")).toString();
            lastSession = session;
            sessions.insert(session, message.service());
            clients.insert(message.service());
            values.insert(QStringLiteral("session_handle"), malformedSession ? session + QStringLiteral("_wrong") : session);
        } else if (name == QStringLiteral("SelectSources")) {
            sourceOptions = options;
        } else {
            startOptions = options;
            PortalStreams streams;
            for (uint i = 0; i < streamCount; ++i) {
                QVariantMap properties;
                if (sourceTypePresent)
                    properties.insert(QStringLiteral("source_type"), sourceType);
                if (serialPresent)
                    properties.insert(QStringLiteral("pipewire-serial"), quint64(424242 + i));
                streams.append({42 + i, properties});
            }
            values.insert(QStringLiteral("streams"), malformedStreams ? QVariant(QStringLiteral("bad")) :
                          QVariant::fromValue(streams));
        }
        emit requested(name);
        if (closeOnMethod == name)
            revoke(lastSession);
        const auto reply = message.createReply(QVariantList{QVariant::fromValue(QDBusObjectPath(path))});
        auto sendReply = [this, reply] { bus.send(reply); emit replied(); };
        auto sendResponse = [this, path, values, name] {
            respond(path, name == responseMethod ? responseCode : 0, values);
        };
        auto deliverResponse = [&] {
            if (heldMethod == name)
                return;
            if (responseDelay)
                QTimer::singleShot(responseDelay, this, sendResponse);
            else
                sendResponse();
        };
        if (responseFirst)
            deliverResponse();
        if (replyDelay)
            QTimer::singleShot(replyDelay, this, sendReply);
        else
            sendReply();
        if (!responseFirst)
            deliverResponse();
        return true;
    }

signals:
    void requested(const QString &method);
    void replied();

private slots:
    void ownerChanged(const QString &name, const QString &, const QString &next)
    {
        if (!name.startsWith(QLatin1Char(':')) || !next.isEmpty())
            return;
        vanishedClients.insert(name);
        for (auto it = sessions.begin(); it != sessions.end();) {
            if (it.value() == name) {
                peers.remove(it.key());
                it = sessions.erase(it);
            } else {
                ++it;
            }
        }
        for (auto it = requests.begin(); it != requests.end();) {
            if (it.value() == name)
                it = requests.erase(it);
            else
                ++it;
        }
    }
};

class WaylandPortalTest final : public QObject {
    Q_OBJECT
private:
    QProcess broker_;
    QByteArray oldAddress_, address_;
    bool hadAddress_ = false, expired_ = false;
    QString connectionName_;
    QTimer deadline_;
    std::unique_ptr<MockPortal> portal_;
    Permit permit() { return [this] { return !expired_; }; }

private slots:
    void initTestCase()
    {
        // Always create our own broker, even if this executable is invoked
        // without the CMake dbus-run-session wrapper. Never probe the desktop bus.
        broker_.start(QStringLiteral("dbus-daemon"),
                      {QStringLiteral("--session"), QStringLiteral("--nofork"),
                       QStringLiteral("--print-address=1"), QStringLiteral("--nopidfile")});
        QVERIFY2(broker_.waitForStarted(1000), qPrintable(broker_.errorString()));
        QElapsedTimer elapsed;
        elapsed.start();
        while (!broker_.canReadLine() && elapsed.elapsed() < 1000)
            broker_.waitForReadyRead(100);
        address_ = broker_.readLine().trimmed();
        QVERIFY2(address_.startsWith("unix:"), broker_.readAllStandardError().constData());
        hadAddress_ = qEnvironmentVariableIsSet("DBUS_SESSION_BUS_ADDRESS");
        oldAddress_ = qgetenv("DBUS_SESSION_BUS_ADDRESS");
        qputenv("DBUS_SESSION_BUS_ADDRESS", address_);
        deadline_.setSingleShot(true);
        connect(&deadline_, &QTimer::timeout, this, [this] { expired_ = true; });
    }

    void init()
    {
        expired_ = false;
        deadline_.start(2000); // A broken request race must fail, not hang for the UI timeout.
        connectionName_ = uniqueName();
        portal_ = std::make_unique<MockPortal>(QDBusConnection::connectToBus(
            QString::fromUtf8(address_), connectionName_));
        QVERIFY(portal_->bus.isConnected());
        QVERIFY(portal_->publish());
    }

    void cleanup()
    {
        deadline_.stop();
        if (portal_) {
            portal_->bus.unregisterService(portalName);
            portal_.reset();
        }
        QDBusConnection::disconnectFromBus(connectionName_);
    }

    void cleanupTestCase()
    {
        if (hadAddress_)
            qputenv("DBUS_SESSION_BUS_ADDRESS", oldAddress_);
        else
            qunsetenv("DBUS_SESSION_BUS_ADDRESS");
        broker_.terminate();
        if (!broker_.waitForFinished(1000)) {
            broker_.kill();
            broker_.waitForFinished(1000);
        }
    }

    void grantAndDispose_data()
    {
        QTest::addColumn<bool>("responseFirst");
        QTest::addColumn<bool>("alternate");
        QTest::newRow("response-before-reply") << true << false;
        QTest::newRow("reply-before-response") << false << false;
        QTest::newRow("early-response-alternate-handle") << true << true;
        QTest::newRow("late-response-alternate-handle") << false << true;
    }

    void grantAndDispose()
    {
        QFETCH(bool, responseFirst);
        QFETCH(bool, alternate);
        portal_->responseFirst = responseFirst;
        portal_->alternateHandle = alternate;
        if (responseFirst)
            portal_->replyDelay = 5;
        else
            portal_->responseDelay = 5;
        PortalSession session;
        QSignalSpy lost(&session, &PortalSession::revoked);
        const Status status = session.open(permit());
        QVERIFY2(bool(status), qPrintable(status.message));
        QVERIFY(session.active());
        QCOMPARE(session.node(), 42u);
        QCOMPARE(session.serial(), quint64(424242));
        QVERIFY(session.remote().isValid());
        QCOMPARE(portal_->sourceOptions.value(QStringLiteral("types")).toUInt(), 2u);
        QCOMPARE(portal_->sourceOptions.value(QStringLiteral("multiple")), QVariant(false));
        QCOMPARE(portal_->sourceOptions.value(QStringLiteral("persist_mode")), QVariant(uint(0)));
        QVERIFY(!portal_->sourceOptions.contains(QStringLiteral("restore_token")));
        QVERIFY(!portal_->createOptions.contains(QStringLiteral("restore_token")));
        QVERIFY(!portal_->startOptions.contains(QStringLiteral("restore_token")));
        session.close();
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->requests.size(), 0, 500);
        QVERIFY(!session.remote().isValid());
        QVERIFY(!session.active());
        QCOMPARE(lost.size(), 0);
    }

    void observeUsesNoInputPortal()
    {
        int lost = 0;
        auto channel = createWaylandChannel();
        channel->onTargetLost = [&lost] { ++lost; };
        QList<ComputerWindow> windows;
        const Status listed = channel->list(windows);
        QVERIFY2(bool(listed), qPrintable(listed.message));
        QCOMPARE(windows.size(), 1);
        QCOMPARE(windows.front().id, picker().id);
        const Status granted = channel->bind(windows.front(), LeaseLevel::Observe, permit());
        QVERIFY2(bool(granted), qPrintable(granted.message));
        Input click{InputKind::ClickPoint, {}, {}, QPoint(0, 0)};
        QCOMPARE(channel->act(click, permit()).code, Code::Unsupported);
        for (const QString &call : portal_->calls) {
            QVERIFY(!call.contains(QStringLiteral("RemoteDesktop")));
            QVERIFY(!call.contains(QStringLiteral("Notify")));
        }
        portal_->revoke(portal_->lastSession);
        QTRY_COMPARE_WITH_TIMEOUT(lost, 1, 500);
        QImage frame(1, 1, QImage::Format_RGBA8888);
        QCOMPARE(channel->capture(frame, permit()).code, Code::Stopped);
        QVERIFY(frame.isNull());
    }

    void explicitCloseDuringChooser()
    {
        portal_->heldMethod = QStringLiteral("Start");
        PortalSession session;
        QSignalSpy lost(&session, &PortalSession::revoked);
        connect(portal_.get(), &MockPortal::requested, &session, [&](const QString &method) {
            if (method == QStringLiteral("Start"))
                QTimer::singleShot(5, &session, &PortalSession::close);
        });
        QCOMPARE(session.open(permit()).code, Code::Stopped);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->requests.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QCOMPARE(lost.size(), 0);
    }

    void anotherBusOwnerCannotForgeGrant()
    {
        portal_->heldMethod = QStringLiteral("Start");
        const QString attackerName = uniqueName();
        {
            const auto attacker = QDBusConnection::connectToBus(QString::fromUtf8(address_), attackerName);
            QVERIFY(attacker.isConnected());
            PortalSession session;
            connect(portal_.get(), &MockPortal::requested, &session, [&](const QString &method) {
                if (method != QStringLiteral("Start"))
                    return;
                const QString request = portal_->lastRequest;
                PortalStreams streams{{42, {{QStringLiteral("source_type"), uint(2)},
                                             {QStringLiteral("pipewire-serial"), quint64(424242)}}}};
                auto forged = QDBusMessage::createSignal(request, requestName, QStringLiteral("Response"));
                forged << uint(0) << QVariantMap{{QStringLiteral("streams"), QVariant::fromValue(streams)}};
                attacker.send(forged);
                QTimer::singleShot(20, portal_.get(), [this, request] { portal_->respond(request, 1, {}); });
            });
            QCOMPARE(session.open(permit()).code, Code::Cancelled);
            QCOMPARE(portal_->remoteOpens, 0);
            QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        }
        QDBusConnection::disconnectFromBus(attackerName);
    }

    void revokedPermitCannotOpenChooser()
    {
        auto channel = createWaylandChannel();
        QCOMPARE(channel->bind(picker(), LeaseLevel::Observe, [] { return false; }).code, Code::Stopped);
        QVERIFY(portal_->calls.isEmpty());
    }

    void controlIsRejectedBeforeChooser()
    {
        auto channel = createWaylandChannel();
        QCOMPARE(channel->bind(picker(), LeaseLevel::Control, permit()).code, Code::Unsupported);
        QVERIFY(portal_->calls.isEmpty());
        QVERIFY(portal_->sessions.isEmpty());
    }

    void denial_data()
    {
        QTest::addColumn<QString>("stage");
        QTest::addColumn<uint>("response");
        QTest::addColumn<Code>("expected");
        QTest::newRow("create-cancelled") << QStringLiteral("CreateSession") << uint(1) << Code::Cancelled;
        QTest::newRow("sources-denied") << QStringLiteral("SelectSources") << uint(2) << Code::Denied;
        QTest::newRow("chooser-cancelled") << QStringLiteral("Start") << uint(1) << Code::Cancelled;
        QTest::newRow("chooser-denied") << QStringLiteral("Start") << uint(2) << Code::Denied;
    }

    void denial()
    {
        QFETCH(QString, stage);
        QFETCH(uint, response);
        QFETCH(Code, expected);
        portal_->responseMethod = stage;
        portal_->responseCode = response;
        PortalSession session;
        QCOMPARE(session.open(permit()).code, expected);
        QVERIFY(!session.active());
        QCOMPARE(portal_->remoteOpens, 0);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->requests.size(), 0, 500);
    }

    void administratorDenial()
    {
        portal_->denyMethod = QStringLiteral("Start");
        PortalSession session;
        QCOMPARE(session.open(permit()).code, Code::Denied);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QCOMPARE(portal_->remoteOpens, 0);
    }

    void revokedBeforeCreateReply()
    {
        portal_->closeOnMethod = QStringLiteral("CreateSession");
        portal_->replyDelay = 20;
        PortalSession session;
        QCOMPARE(session.open(permit()).code, Code::Stopped);
        QVERIFY(!session.active());
        QVERIFY(portal_->sourceOptions.isEmpty());
        QCOMPARE(portal_->remoteOpens, 0);
    }

    void permitLostDuringChooser()
    {
        portal_->heldMethod = QStringLiteral("Start");
        std::atomic_bool allowed{true};
        QObject callbackContext;
        connect(portal_.get(), &MockPortal::requested, &callbackContext, [&](const QString &method) {
            if (method == QStringLiteral("Start"))
                QTimer::singleShot(5, &callbackContext, [&] { allowed.store(false); });
        });
        PortalSession session;
        QCOMPARE(session.open([&] { return allowed.load() && !expired_; }).code, Code::Stopped);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->requests.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QCOMPARE(portal_->remoteOpens, 0);
    }

    void permitLostBeforeMethodReply()
    {
        portal_->replyDelay = 80;
        portal_->responseDelay = 60;
        bool allowed = true;
        QObject callbackContext;
        connect(portal_.get(), &MockPortal::requested, &callbackContext, [&](const QString &) {
            QTimer::singleShot(5, &callbackContext, [&] { allowed = false; });
        });
        QSignalSpy reply(portal_.get(), &MockPortal::replied);
        PortalSession session;
        QCOMPARE(session.open([&] { return allowed && !expired_; }).code, Code::Stopped);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->requests.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(reply.size(), 1, 500);
        QVERIFY(!session.active());
        QCOMPARE(portal_->remoteOpens, 0);
    }

    void permitLossClosesIdleSession()
    {
        bool allowed = true;
        PortalSession session;
        QVERIFY(bool(session.open([&] { return allowed && !expired_; })));
        allowed = false;
        QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QVERIFY(!session.remote().isValid());
    }

    void uniqueClientsCannotRevokeEachOther()
    {
        PortalSession first, second;
        QVERIFY(bool(first.open(permit())));
        const QString firstPath = portal_->lastSession;
        QVERIFY(bool(second.open(permit())));
        const QString secondPath = portal_->lastSession;
        QVERIFY(firstPath != secondPath);
        QCOMPARE(portal_->clients.size(), 2);
        portal_->revoke(firstPath);
        QTRY_VERIFY_WITH_TIMEOUT(!first.active(), 500);
        QVERIFY(second.active());
        QVERIFY(bool(second.check(permit())));
        second.close();
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
    }

    void changedPortalOwnerRevokesGrant()
    {
        PortalSession session;
        QVERIFY(bool(session.open(permit())));
        QVERIFY(portal_->bus.unregisterService(portalName));
        const QString replacementName = uniqueName();
        {
            MockPortal replacement(QDBusConnection::connectToBus(QString::fromUtf8(address_), replacementName));
            QVERIFY(replacement.publish());
            QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 500);
            QCOMPARE(session.check(permit()).code, Code::Stopped);
            QVERIFY(replacement.calls.isEmpty());
            QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
            replacement.bus.unregisterService(portalName);
        }
        QDBusConnection::disconnectFromBus(replacementName);
    }

    void sourceCapabilities_data()
    {
        QTest::addColumn<uint>("version");
        QTest::addColumn<uint>("sources");
        QTest::newRow("old-portal-cannot-prove-window") << uint(2) << uint(2);
        QTest::newRow("monitor-only") << uint(6) << uint(1);
        QTest::newRow("no-sources") << uint(6) << uint(0);
    }

    void sourceCapabilities()
    {
        QFETCH(uint, version);
        QFETCH(uint, sources);
        portal_->version = version;
        portal_->sources = sources;
        PortalSession session;
        QCOMPARE(session.open(permit()).code, Code::Unsupported);
        QVERIFY(portal_->createOptions.isEmpty());
        QCOMPARE(portal_->remoteOpens, 0);
    }

    void versionThreeDefaultsToNonpersistent()
    {
        portal_->version = 3;
        portal_->serialPresent = false;
        PortalSession session;
        QVERIFY(bool(session.open(permit())));
        QCOMPARE(session.serial(), quint64(0));
        QVERIFY(!portal_->sourceOptions.contains(QStringLiteral("persist_mode")));
        QVERIFY(!portal_->sourceOptions.contains(QStringLiteral("restore_token")));
    }

    void rejectsUnscopedStreams_data()
    {
        QTest::addColumn<QString>("caseName");
        QTest::addColumn<Code>("expected");
        QTest::newRow("no-stream") << QStringLiteral("none") << Code::Unsupported;
        QTest::newRow("two-windows") << QStringLiteral("multiple") << Code::Unsupported;
        QTest::newRow("monitor") << QStringLiteral("monitor") << Code::Unsupported;
        QTest::newRow("virtual-monitor") << QStringLiteral("virtual") << Code::Unsupported;
        QTest::newRow("no-source-type") << QStringLiteral("unknown") << Code::Unsupported;
        QTest::newRow("bad-stream-signature") << QStringLiteral("malformed") << Code::Failed;
        QTest::newRow("missing-v6-serial") << QStringLiteral("serial") << Code::Unsupported;
        QTest::newRow("foreign-request") << QStringLiteral("request") << Code::Failed;
        QTest::newRow("wrong-session") << QStringLiteral("session") << Code::Failed;
        QTest::newRow("wrong-fd-type") << QStringLiteral("fd") << Code::Failed;
    }

    void rejectsUnscopedStreams()
    {
        QFETCH(QString, caseName);
        QFETCH(Code, expected);
        if (caseName == QStringLiteral("none")) portal_->streamCount = 0;
        if (caseName == QStringLiteral("multiple")) portal_->streamCount = 2;
        if (caseName == QStringLiteral("monitor")) portal_->sourceType = 1;
        if (caseName == QStringLiteral("virtual")) portal_->sourceType = 4;
        if (caseName == QStringLiteral("unknown")) portal_->sourceTypePresent = false;
        if (caseName == QStringLiteral("malformed")) portal_->malformedStreams = true;
        if (caseName == QStringLiteral("serial")) portal_->serialPresent = false;
        if (caseName == QStringLiteral("request")) portal_->foreignHandle = true;
        if (caseName == QStringLiteral("session")) portal_->malformedSession = true;
        if (caseName == QStringLiteral("fd")) portal_->malformedFd = true;
        PortalSession session;
        QCOMPARE(session.open(permit()).code, expected);
        QVERIFY(!session.active());
        QVERIFY(!session.remote().isValid());
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
        QTRY_COMPARE_WITH_TIMEOUT(portal_->requests.size(), 0, 500);
        QCOMPARE(portal_->remoteOpens, caseName == QStringLiteral("fd") ? 1 : 0);
    }

    void nonresponsivePipeWireIsRevocable()
    {
        auto channel = createWaylandChannel();
        bool allowed = true;
        QObject callbackContext;
        const Permit allow = [&] { return allowed && !expired_; };
        QVERIFY(bool(channel->bind(picker(), LeaseLevel::Observe, allow)));
        // The mock endpoint deliberately speaks no PipeWire protocol. A stalled
        // native negotiation must still service the GUI's lease revocation.
        QTimer::singleShot(20, &callbackContext, [&] { allowed = false; });
        QImage frame;
        QCOMPARE(channel->capture(frame, allow).code, Code::Stopped);
        QVERIFY(frame.isNull());
        QTRY_COMPARE_WITH_TIMEOUT(portal_->sessions.size(), 0, 500);
    }

    void mappedPixelsRespectStrideAndCrop()
    {
        std::array<uchar, 24> pixels{{3, 2, 1, 0, 6, 5, 4, 0, 99, 99, 99, 99,
                                    9, 8, 7, 0, 12, 11, 10, 0, 99, 99, 99, 99}};
        spa_chunk chunk{};
        chunk.size = uint32_t(pixels.size());
        chunk.stride = 12;
        spa_data data{};
        data.type = SPA_DATA_MemPtr;
        data.maxsize = uint32_t(pixels.size());
        data.data = pixels.data();
        data.chunk = &chunk;
        spa_meta_region crop{};
        crop.region.position = {1, 0};
        crop.region.size = {1, 2};
        spa_meta metadata{};
        metadata.type = SPA_META_VideoCrop;
        metadata.size = sizeof(crop);
        metadata.data = &crop;
        spa_buffer buffer{};
        buffer.n_datas = 1;
        buffer.datas = &data;
        buffer.n_metas = 1;
        buffer.metas = &metadata;
        spa_video_info_raw format{};
        format.format = SPA_VIDEO_FORMAT_BGRx;
        format.size = {2, 2};
        QImage frame;
        const Status status = copyPipeWireFrame(buffer, format, frame);
        QVERIFY2(bool(status), qPrintable(status.message));
        QCOMPARE(frame.size(), QSize(1, 2));
        QCOMPARE(frame.pixelColor(0, 0), QColor(4, 5, 6, 255));
        QCOMPARE(frame.pixelColor(0, 1), QColor(10, 11, 12, 255));
    }

    void invalidBufferNeverPublishesPixels_data()
    {
        QTest::addColumn<QString>("caseName");
        for (const auto &name : {"short-stride", "short-chunk", "offset-overrun", "corrupted",
                                  "dmabuf", "oversized", "negative-crop", "unmapped"})
            QTest::newRow(name) << QString::fromLatin1(name);
    }

    void invalidBufferNeverPublishesPixels()
    {
        QFETCH(QString, caseName);
        std::array<uchar, 16> pixels{};
        spa_chunk chunk{};
        chunk.size = 16;
        chunk.stride = 8;
        spa_data data{};
        data.type = SPA_DATA_MemPtr;
        data.data = pixels.data();
        data.maxsize = 16;
        data.chunk = &chunk;
        spa_video_info_raw format{};
        format.format = SPA_VIDEO_FORMAT_RGBA;
        format.size = {2, 2};
        spa_meta_region crop{};
        crop.region.position = {-1, 0};
        crop.region.size = {1, 1};
        spa_meta metadata{};
        metadata.type = SPA_META_VideoCrop;
        metadata.size = sizeof(crop);
        metadata.data = &crop;
        spa_buffer buffer{};
        buffer.n_datas = 1;
        buffer.datas = &data;
        if (caseName == QStringLiteral("short-stride")) chunk.stride = 4;
        if (caseName == QStringLiteral("short-chunk")) chunk.size = 15;
        if (caseName == QStringLiteral("offset-overrun")) chunk.offset = 8;
        if (caseName == QStringLiteral("corrupted")) chunk.flags = SPA_CHUNK_FLAG_CORRUPTED;
        if (caseName == QStringLiteral("dmabuf")) data.type = SPA_DATA_DmaBuf;
        if (caseName == QStringLiteral("oversized")) format.size = {8192, 8192};
        if (caseName == QStringLiteral("unmapped")) data.data = nullptr;
        if (caseName == QStringLiteral("negative-crop")) {
            buffer.n_metas = 1;
            buffer.metas = &metadata;
        }
        QImage frame(1, 1, QImage::Format_RGBA8888);
        QVERIFY(!copyPipeWireFrame(buffer, format, frame));
        QVERIFY(frame.isNull());
    }
};

QTEST_GUILESS_MAIN(WaylandPortalTest)
#include "wayland_portal_test.moc"
