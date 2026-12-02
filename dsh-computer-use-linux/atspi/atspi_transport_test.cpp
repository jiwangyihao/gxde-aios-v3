#include "../native_channel.h"
#include "atspi_wire.h"

#include <QCoreApplication>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusPendingCall>
#include <QDBusReply>
#include <QDBusVariant>
#include <QDBusVirtualObject>
#include <QElapsedTimer>
#include <QProcess>
#include <QSet>
#include <QTest>
#include <QTextStream>
#include <memory>
#include <limits>

using namespace gxde::platform;
using namespace gxde::platform::detail;
using namespace gxde::platform::detail::atspi;

namespace {
const QString FixtureService = QStringLiteral("org.gxde.AtSpiFixture");
const QString FixturePath = QStringLiteral("/org/gxde/AtSpiFixture");
const QString FixtureInterface = QStringLiteral("org.gxde.AtSpiFixture");
const QString Prefix = QStringLiteral("/org/a11y/atspi/accessible/");
QString path(const char *name) { return Prefix + QString::fromLatin1(name); }
Ref reference(const QString &owner, const QString &object) { return {owner, QDBusObjectPath(object)}; }
States visibleStates(bool editable = false)
{
    States states{uint((1U << Enabled) | (1U << Sensitive) | (1U << Showing) | (1U << Visible)), 0};
    if (editable) states[0] |= 1U << Editable;
    return states;
}

struct Node {
    uint role = 43;
    QString name, parent;
    QStringList children;
    States states = visibleStates();
    bool action = false, edit = false, text = false;
    int y = 0;
};

// A separate process supplies genuine D-Bus objects, never a transport substitute.
// It runs on the test's private session bus and a second private accessibility bus.
class Fixture final : public QDBusVirtualObject {
public:
    explicit Fixture(QString address) : address_(std::move(address)), session_(QDBusConnection::sessionBus()),
        registry_(QDBusConnection::connectToBus(address_, QStringLiteral("fixture-registry"))),
        appA_(QDBusConnection::connectToBus(address_, QStringLiteral("fixture-app-a-0"))),
        appB_(QDBusConnection::connectToBus(address_, QStringLiteral("fixture-app-b")))
    {
        registerWireTypes();
        ready_ = session_.registerService(QStringLiteral("org.a11y.Bus")) && session_.registerService(FixtureService) &&
                 session_.registerVirtualObject(QStringLiteral("/org/a11y/bus"), this) &&
                 session_.registerVirtualObject(FixturePath, this) &&
                 registry_.registerService(QString::fromLatin1(Registry)) &&
                 registry_.registerVirtualObject(QStringLiteral("/org/a11y/atspi"), this, QDBusConnection::SubPath) &&
                 appA_.registerService(QStringLiteral("org.gxde.AtSpiApplication")) &&
                 appA_.registerVirtualObject(QStringLiteral("/org/a11y/atspi"), this, QDBusConnection::SubPath) &&
                 appB_.registerVirtualObject(QStringLiteral("/org/a11y/atspi"), this, QDBusConnection::SubPath);
        reset();
    }
    bool ready() const { return ready_; }
    QString introspect(const QString &) const override { return {}; }
    bool handleMessage(const QDBusMessage &message, const QDBusConnection &connection) override;

private:
    void reset();
    void event(const QDBusConnection &connection, const QString &object, const char *member,
               const QString &detail, const QVariant &payload, int enabled = 0);
    bool reply(const QDBusConnection &connection, const QDBusMessage &message, const QVariant &value)
    { return connection.send(message.createReply({value})); }
    bool error(const QDBusConnection &connection, const QDBusMessage &message, const char *name)
    { return connection.send(message.createErrorReply(QString::fromLatin1(name), QStringLiteral("PRIVATE-CREDENTIAL-DO-NOT-RETURN"))); }
    bool property(const QDBusConnection &connection, const QDBusMessage &message, const QVariant &value)
    { return reply(connection, message, QVariant::fromValue(QDBusVariant(value))); }
    QVariantMap stats() const;

    QString address_;
    QDBusConnection session_, registry_, appA_, appB_;
    QHash<QString, Node> nodes_;
    QString mode_, selfOwner_, lastPath_, lastOwner_, lastText_;
    QString pendingConnection_;
    QDBusMessage pendingReply_;
    int getAddress_ = 0, clicks_ = 0, writes_ = 0, privateReads_ = 0, textReads_ = 0, registrations_ = 0, generation_ = 0;
    bool ready_ = false;
};

void Fixture::reset()
{
    mode_.clear(); selfOwner_.clear(); lastPath_.clear(); lastOwner_.clear(); lastText_.clear();
    getAddress_ = clicks_ = writes_ = privateReads_ = textReads_ = registrations_ = 0;
    nodes_.clear();
    Node root;
    root.role = RoleApplication; root.name = QStringLiteral("Fixture A"); root.children = {path("window1"), path("window2")};
    nodes_.insert(QString::fromLatin1(Root), root);
    Node window;
    window.role = RoleFrame; window.parent = QString::fromLatin1(Root); window.name = QStringLiteral("Selected");
    window.children = {path("button"), path("entry"), path("password"), path("readonly"), path("disabled"), path("panel")};
    nodes_.insert(path("window1"), window);
    window.name = QStringLiteral("Other"); window.children = {path("otherButton")};
    nodes_.insert(path("window2"), window);
    Node button;
    button.name = QStringLiteral("Activate"); button.parent = path("window1"); button.action = true; button.y = 10;
    nodes_.insert(path("button"), button);
    button.name = QStringLiteral("Other action"); button.parent = path("window2");
    nodes_.insert(path("otherButton"), button);
    button.name = QStringLiteral("Disabled"); button.parent = path("window1"); button.states[0] &= ~(1U << Sensitive); button.y = 150;
    nodes_.insert(path("disabled"), button);
    Node entry;
    entry.role = RoleEntry; entry.name = QStringLiteral("PRIVATE-CREDENTIAL-DO-NOT-RETURN"); entry.parent = path("window1");
    entry.edit = true; entry.text = true; entry.states = visibleStates(true); entry.y = 50;
    nodes_.insert(path("entry"), entry);
    entry.role = RolePassword; entry.y = 80; entry.children = {path("passwordChild")};
    nodes_.insert(path("password"), entry);
    entry.role = RoleEntry; entry.y = 110; entry.children.clear(); entry.states[1] |= 1U << (ReadOnly - 32);
    nodes_.insert(path("readonly"), entry);
    Node secret;
    secret.role = 29; secret.name = QStringLiteral("PRIVATE-CREDENTIAL-DO-NOT-RETURN"); secret.parent = path("password");
    nodes_.insert(path("passwordChild"), secret);
    Node panel;
    panel.role = 39; panel.name = QStringLiteral("Panel"); panel.parent = path("window1"); panel.y = 180;
    nodes_.insert(path("panel"), panel);
}

QVariantMap Fixture::stats() const
{
    return {{QStringLiteral("getAddress"), getAddress_}, {QStringLiteral("clicks"), clicks_}, {QStringLiteral("writes"), writes_},
            {QStringLiteral("privateReads"), privateReads_}, {QStringLiteral("textReads"), textReads_},
            {QStringLiteral("registrations"), registrations_},
            {QStringLiteral("lastPath"), lastPath_}, {QStringLiteral("lastOwner"), lastOwner_},
            {QStringLiteral("lastText"), lastText_}, {QStringLiteral("appA"), appA_.baseService()}, {QStringLiteral("appB"), appB_.baseService()}};
}

void Fixture::event(const QDBusConnection &connection, const QString &object, const char *member,
                    const QString &detail, const QVariant &payload, int enabled)
{
    QDBusMessage signal = QDBusMessage::createSignal(object, QStringLiteral("org.a11y.atspi.Event.Object"), QString::fromLatin1(member));
    signal.setArguments({detail, enabled, 0, QVariant::fromValue(QDBusVariant(payload)), QVariantMap{}});
    connection.send(signal);
}

bool Fixture::handleMessage(const QDBusMessage &message, const QDBusConnection &connection)
{
    const QString member = message.member();
    const QVariantList arguments = message.arguments();
    if (message.interface() == QLatin1String("org.a11y.Bus") && member == QLatin1String("GetAddress")) {
        ++getAddress_;
        return reply(connection, message, address_);
    }
    if (message.interface() == FixtureInterface) {
        if (member == QLatin1String("Stats")) return reply(connection, message, stats());
        if (member == QLatin1String("Reset")) reset();
        else if (member == QLatin1String("SetMode")) {
            mode_ = arguments.value(0).toString();
            if (mode_ == QLatin1String("deep")) {
                nodes_[path("window1")].children = {Prefix + QStringLiteral("level0")};
                for (int i = 0; i < 34; ++i) {
                    Node nested;
                    nested.role = 39;
                    nested.name = QStringLiteral("Nested panel");
                    nested.parent = i == 0 ? path("window1") : Prefix + QStringLiteral("level") + QString::number(i - 1);
                    if (i < 33) nested.children = {Prefix + QStringLiteral("level") + QString::number(i + 1)};
                    nodes_.insert(Prefix + QStringLiteral("level") + QString::number(i), nested);
                }
            }
        }
        else if (member == QLatin1String("SetSelfOwner")) selfOwner_ = arguments.value(0).toString();
        else if (member == QLatin1String("Reparent")) {
            nodes_[path("window1")].children.removeAll(path("button"));
            nodes_[path("window2")].children.append(path("button"));
            nodes_[path("button")].parent = path("window2");
        } else if (member == QLatin1String("ReplaceNode")) {
            const QVariant child = QVariant::fromValue(reference(appA_.baseService(), path("button")));
            event(appA_, path("window1"), "ChildrenChanged", QStringLiteral("remove"), child);
            event(appA_, path("window1"), "ChildrenChanged", QStringLiteral("add"), child);
        } else if (member == QLatin1String("ReplaceWindow")) {
            const QVariant child = QVariant::fromValue(reference(appA_.baseService(), path("window1")));
            event(appA_, QString::fromLatin1(Root), "ChildrenChanged", QStringLiteral("remove"), child);
            event(appA_, QString::fromLatin1(Root), "ChildrenChanged", QStringLiteral("add"), child);
        } else if (member == QLatin1String("DeleteNode")) {
            nodes_.remove(path("button"));
        } else if (member == QLatin1String("DeleteWindowWithoutEvent")) {
            nodes_.remove(path("window1"));
        } else if (member == QLatin1String("OccludeWindow")) {
            nodes_[path("window1")].states[0] &= ~(1U << Showing);
            event(appA_, path("window1"), "StateChanged", QStringLiteral("showing"), false, 0);
        } else if (member == QLatin1String("PasswordNow")) {
            nodes_[path("entry")].role = RolePassword;
        } else if (member == QLatin1String("DisableNow")) {
            nodes_[path("button")].states[0] &= ~(1U << Enabled);
        } else if (member == QLatin1String("LoseApplication")) {
            const QString old = appA_.name();
            appA_.unregisterService(QStringLiteral("org.gxde.AtSpiApplication"));
            QDBusConnection::disconnectFromBus(old);
            appA_ = QDBusConnection::connectToBus(address_, QStringLiteral("fixture-app-a-") + QString::number(++generation_));
            if (!appA_.registerService(QStringLiteral("org.gxde.AtSpiApplication")) ||
                !appA_.registerVirtualObject(QStringLiteral("/org/a11y/atspi"), this, QDBusConnection::SubPath))
                return error(connection, message, "org.freedesktop.DBus.Error.Failed");
        } else if (member == QLatin1String("LoseRegistry")) {
            const QString old = registry_.name();
            registry_.unregisterService(QString::fromLatin1(Registry));
            QDBusConnection::disconnectFromBus(old);
            registry_ = QDBusConnection::connectToBus(address_, QStringLiteral("fixture-registry-") + QString::number(++generation_));
            if (!registry_.registerService(QString::fromLatin1(Registry)) ||
                !registry_.registerVirtualObject(QStringLiteral("/org/a11y/atspi"), this, QDBusConnection::SubPath))
                return error(connection, message, "org.freedesktop.DBus.Error.Failed");
        } else if (member == QLatin1String("ReleaseBarrier")) {
            QDBusConnection(pendingConnection_).send(pendingReply_);
            pendingConnection_.clear();
        } else if (member != QLatin1String("Reset")) {
            return error(connection, message, "org.freedesktop.DBus.Error.UnknownMethod");
        }
        return connection.send(message.createReply());
    }
    if (message.interface() == QLatin1String(Registry) && member == QLatin1String("RegisterEvent")) {
        if (message.signature() != QLatin1String("sass")) return error(connection, message, "org.freedesktop.DBus.Error.InvalidArgs");
        ++registrations_;
        return connection.send(message.createReply());
    }
    const bool registry = connection.name() == registry_.name();
    const bool foreign = connection.name() == appB_.name();
    const QString object = message.path();
    if (registry) {
        if (member == QLatin1String("GetRole")) return reply(connection, message, uint(14));
        if (member == QLatin1String("Get") && arguments.value(1).toString() == QLatin1String("ChildCount"))
            return property(connection, message, selfOwner_.isEmpty() ? 2 : 3);
        if (member == QLatin1String("GetChildAtIndex")) {
            const int index = arguments.value(0).toInt();
            // One reference uses a well-known name; the channel must pin its unique owner.
            const QString owner = index == 0 ? QStringLiteral("org.gxde.AtSpiApplication") : index == 1 ? appB_.baseService() : selfOwner_;
            return reply(connection, message, QVariant::fromValue(reference(owner, QString::fromLatin1(Root))));
        }
        return error(connection, message, "org.freedesktop.DBus.Error.UnknownMethod");
    }
    if (!nodes_.contains(object)) return error(connection, message, "org.freedesktop.DBus.Error.UnknownObject");
    Node node = nodes_.value(object);
    if (foreign) {
        if (object == QLatin1String(Root)) { node.name = QStringLiteral("Fixture B"); node.children = {path("window1")}; }
        if (object == path("window1")) { node.name = QStringLiteral("Foreign"); node.children = {path("button")}; }
    }
    if (mode_ == QLatin1String("timeout") && member == QLatin1String("GetRole")) return true;
    if (mode_ == QLatin1String("denied") && object == path("button") && member == QLatin1String("GetState"))
        return error(connection, message, "org.freedesktop.DBus.Error.AccessDenied");
    if (mode_ == QLatin1String("malformed") && object == path("button") && member == QLatin1String("GetState"))
        return reply(connection, message, QStringLiteral("not a state array"));
    if (message.interface() == QLatin1String(Properties) && member == QLatin1String("Get")) {
        const QString propertyName = arguments.value(1).toString();
        if (propertyName == QLatin1String("Name")) {
            if (node.text || object == path("passwordChild")) ++privateReads_;
            return property(connection, message, node.name);
        }
        if (propertyName == QLatin1String("ChildCount"))
            return property(connection, message, mode_ == QLatin1String("oversize") && object == path("window1") ? 1000000 : int(node.children.size()));
        if (propertyName == QLatin1String("Parent")) {
            const bool embedded = foreign && object == path("button") && mode_ == QLatin1String("foreignEmbedded");
            return property(connection, message, QVariant::fromValue(reference(embedded ? appA_.baseService() : connection.baseService(), node.parent)));
        }
        if (propertyName == QLatin1String("NActions")) {
            if (mode_ == QLatin1String("barrier")) {
                mode_.clear();
                pendingConnection_ = connection.name();
                pendingReply_ = message.createReply({QVariant::fromValue(QDBusVariant(node.action ? 1 : 0))});
                session_.send(QDBusMessage::createSignal(FixturePath, FixtureInterface, QStringLiteral("ReadBarrier")));
                return true;
            }
            return property(connection, message, node.action ? 1 : 0);
        }
    }
    if (message.interface() == QLatin1String(Accessible)) {
        if (member == QLatin1String("GetRole")) return reply(connection, message, node.role);
        if (member == QLatin1String("GetState")) return reply(connection, message, QVariant::fromValue(node.states));
        if (member == QLatin1String("GetRoleName")) {
            QString role = QStringLiteral("push button");
            if (node.role == RoleEntry) role = QStringLiteral("entry");
            else if (node.role == RoleFrame) role = QStringLiteral("frame");
            else if (node.role == 39) role = QStringLiteral("panel");
            return reply(connection, message, role);
        }
        if (member == QLatin1String("GetInterfaces")) {
            QStringList interfaces{QString::fromLatin1(Accessible), QString::fromLatin1(Component)};
            if (node.action) interfaces.append(QString::fromLatin1(Action));
            if (node.edit) interfaces.append(QString::fromLatin1(EditableText));
            if (node.text) interfaces.append(QString::fromLatin1(Text));
            return reply(connection, message, interfaces);
        }
        if (member == QLatin1String("GetIndexInParent"))
            return reply(connection, message, int(nodes_.value(node.parent).children.indexOf(object)));
        if (member == QLatin1String("GetChildAtIndex")) {
            const int index = arguments.value(0).toInt();
            if (index < 0 || index >= node.children.size()) return error(connection, message, "org.freedesktop.DBus.Error.UnknownObject");
            const bool foreignChild = (mode_ == QLatin1String("foreignChild") || mode_ == QLatin1String("foreignEmbedded")) &&
                                      object == path("window1") && index == 0;
            return reply(connection, message, QVariant::fromValue(reference(foreignChild ? appB_.baseService() : connection.baseService(), node.children.at(index))));
        }
    }
    if (message.interface() == QLatin1String(Component) && member == QLatin1String("GetExtents")) {
        if (mode_ == QLatin1String("emptyBounds"))
            return reply(connection, message, QVariant::fromValue(Extents{std::numeric_limits<int>::min(), std::numeric_limits<int>::min(), 0, 0}));
        return reply(connection, message, QVariant::fromValue(Extents{10, node.y, 100, 25}));
    }
    if (message.interface() == QLatin1String(Text)) {
        ++textReads_;
        return error(connection, message, "org.freedesktop.DBus.Error.AccessDenied");
    }
    if ((message.interface() == QLatin1String(Action) && member == QLatin1String("DoAction")) ||
        (message.interface() == QLatin1String(EditableText) && member == QLatin1String("SetTextContents"))) {
        if (mode_ == QLatin1String("remoteError")) return error(connection, message, "org.freedesktop.DBus.Error.Failed");
        if (mode_ == QLatin1String("rejected")) return reply(connection, message, false);
        if (mode_ == QLatin1String("badMutationReply")) return reply(connection, message, QStringLiteral("PRIVATE-CREDENTIAL-DO-NOT-RETURN"));
        if (member == QLatin1String("DoAction")) {
            if (message.signature() != QLatin1String("i") || arguments.value(0).toInt() != 0)
                return error(connection, message, "org.freedesktop.DBus.Error.InvalidArgs");
            ++clicks_;
        } else {
            if (message.signature() != QLatin1String("s")) return error(connection, message, "org.freedesktop.DBus.Error.InvalidArgs");
            ++writes_;
            lastText_ = arguments.value(0).toString();
        }
        lastPath_ = object;
        lastOwner_ = connection.baseService();
        if (mode_ == QLatin1String("mutationEvent"))
            event(connection, object, "StateChanged", QStringLiteral("checked"), false, 1);
        return reply(connection, message, true);
    }
    return error(connection, message, "org.freedesktop.DBus.Error.UnknownMethod");
}
} // namespace

class AtSpiTransportTest final : public QObject {
    Q_OBJECT
private slots:
    void initTestCase();
    void cleanupTestCase();
    void init();
    void cleanup();
    void lazyDiscoveryAndUniqueTargets();
    void treeAndPrivateText();
    void emptyBoundsDoNotInventGeometry();
    void actionAndTextTransport();
    void targetIsolation();
    void ownProcessExcluded();
    void observeAndUnsupportedInput();
    void protectedAndInsensitiveControls();
    void currentMembershipAndCapabilities();
    void snapshotReplacementAndServiceLoss();
    void preBindWindowReplacement();
    void observedWindowLossRetiresOffer_data();
    void observedWindowLossRetiresOffer();
    void foreignDescendantsFailClosed();
    void verifiedEmbeddedDescendants();
    void boundedAndErrorReplies_data();
    void boundedAndErrorReplies();
    void mutationErrors_data();
    void mutationErrors();
    void mutationEventDoesNotUndoSuccess();
    void revokedDuringRead();
    void registryServiceLoss();
    void idleTargetLoss_data();
    void idleTargetLoss();
    void occlusionAndNormalCloseDoNotRevoke();

public slots:
    void readBarrier();

private:
    QDBusMessage control(const char *member, const QVariantList &args = {});
    QVariantMap stats();
    Status bind(const QString &title = QStringLiteral("Selected"), LeaseLevel level = LeaseLevel::Control);
    Status inspect() { return channel_->inspect(nodes_, [this] { return permitted_; }); }
    QString node(int y) const;
    Status act(InputKind kind, const QString &id, const QString &text = {})
    { return channel_->act({kind, id, text, {}}, [this] { return permitted_; }); }
    QProcess daemon_, fixture_;
    std::unique_ptr<NativeChannel> channel_;
    QList<ComputerWindow> windows_;
    QList<AccessibleNode> nodes_;
    QString address_;
    bool permitted_ = true, barrierSeen_ = false;
    int lostCalls_ = 0;
};

QDBusMessage AtSpiTransportTest::control(const char *member, const QVariantList &args)
{
    QDBusMessage request = QDBusMessage::createMethodCall(FixtureService, FixturePath, FixtureInterface, QString::fromLatin1(member));
    request.setArguments(args);
    return QDBusConnection::sessionBus().call(request, QDBus::Block, 1000);
}

QVariantMap AtSpiTransportTest::stats()
{
    const QDBusReply<QVariantMap> reply(control("Stats"));
    return reply.value();
}

void AtSpiTransportTest::initTestCase()
{
    registerWireTypes();
    // The containing test is already launched by gxde_add_test in dbus-run-session.
    QVERIFY(QDBusConnection::sessionBus().isConnected());
}

void AtSpiTransportTest::cleanupTestCase() { cleanup(); }

void AtSpiTransportTest::init()
{
    daemon_.start(QStringLiteral(GXDE_ATSPI_DBUS_DAEMON), {QStringLiteral("--session"), QStringLiteral("--nofork"), QStringLiteral("--print-address=1")});
    QVERIFY(daemon_.waitForStarted(2000));
    while (!daemon_.canReadLine()) QVERIFY(daemon_.waitForReadyRead(2000));
    address_ = QString::fromUtf8(daemon_.readLine()).trimmed();
    QVERIFY(!address_.isEmpty());
    fixture_.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--atspi-fixture"), address_});
    QVERIFY(fixture_.waitForStarted(2000));
    while (!fixture_.canReadLine()) QVERIFY2(fixture_.waitForReadyRead(2000), fixture_.readAllStandardError().constData());
    QCOMPARE(fixture_.readLine().trimmed(), QByteArray("READY"));
    QVERIFY(QDBusConnection::sessionBus().connect(FixtureService, FixturePath, FixtureInterface, QStringLiteral("ReadBarrier"), this, SLOT(readBarrier())));
    permitted_ = true; barrierSeen_ = false;
    lostCalls_ = 0;
    channel_ = createAtSpiChannel();
    channel_->onTargetLost = [this] { ++lostCalls_; };
    windows_.clear(); nodes_.clear();
}

void AtSpiTransportTest::cleanup()
{
    channel_.reset();
    QDBusConnection::sessionBus().disconnect(FixtureService, FixturePath, FixtureInterface, QStringLiteral("ReadBarrier"), this, SLOT(readBarrier()));
    for (QProcess *process : {&fixture_, &daemon_}) {
        if (process->state() == QProcess::NotRunning) continue;
        process->terminate();
        if (!process->waitForFinished(2000)) { process->kill(); process->waitForFinished(1000); }
    }
}

Status AtSpiTransportTest::bind(const QString &title, LeaseLevel level)
{
    windows_.clear();
    Status status = channel_->list(windows_);
    if (!status) return status;
    for (const auto &window : windows_) {
        if (window.title == title) return channel_->bind(window, level, [this] { return permitted_; });
    }
    return {Code::NotFound, QStringLiteral("The fixture window was not enumerated.")};
}

QString AtSpiTransportTest::node(int y) const
{
    for (const auto &entry : nodes_) if (entry.bounds.y() == y) return entry.id;
    return {};
}

void AtSpiTransportTest::lazyDiscoveryAndUniqueTargets()
{
    QCOMPARE(stats().value(QStringLiteral("getAddress")).toInt(), 0);
    auto unused = createAtSpiChannel();
    unused.reset();
    QCOMPARE(stats().value(QStringLiteral("getAddress")).toInt(), 0);
    const Status status = channel_->list(windows_);
    QVERIFY2(bool(status), qPrintable(status.message));
    QCOMPARE(windows_.size(), 3);
    QSet<QString> ids;
    for (const auto &window : windows_) { QVERIFY(window.id.startsWith(QStringLiteral("ax:"))); ids.insert(window.id); }
    QCOMPARE(ids.size(), 3); // Two applications expose the same object path.
    const auto first = windows_;
    windows_.clear();
    QVERIFY(bool(channel_->list(windows_)));
    for (int i = 0; i < first.size(); ++i) QCOMPARE(first.at(i).id, windows_.at(i).id);
    QCOMPARE(stats().value(QStringLiteral("getAddress")).toInt(), 1);
    QVERIFY(stats().value(QStringLiteral("registrations")).toInt() > 0);
}

void AtSpiTransportTest::treeAndPrivateText()
{
    QVERIFY(bool(bind()));
    const Status status = inspect();
    QVERIFY2(bool(status), qPrintable(status.message));
    QCOMPARE(nodes_.size(), 7);
    QVERIFY(!node(10).isEmpty()); QVERIFY(!node(50).isEmpty());
    const QString root = nodes_.front().id;
    QVERIFY(nodes_.front().parent.isEmpty());
    for (const auto &entry : nodes_) {
        if (entry.id != root) QCOMPARE(entry.parent, root);
        QVERIFY(!entry.name.contains(QStringLiteral("PRIVATE")));
        if (entry.bounds.y() == 50 || entry.bounds.y() == 80 || entry.bounds.y() == 110) QVERIFY(entry.name.isEmpty());
        if (entry.bounds.y() == 50) QVERIFY(entry.editable);
        if (entry.bounds.y() == 80 || entry.bounds.y() == 110) QVERIFY(!entry.editable);
        if (entry.bounds.y() == 150) QVERIFY(!entry.actionable);
    }
    QCOMPARE(stats().value(QStringLiteral("privateReads")).toInt(), 0);
    QCOMPARE(stats().value(QStringLiteral("textReads")).toInt(), 0);
}

void AtSpiTransportTest::actionAndTextTransport()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QVERIFY(bool(act(InputKind::ClickElement, node(10))));
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 1);
    QCOMPARE(stats().value(QStringLiteral("lastPath")).toString(), path("button"));
    QCOMPARE(stats().value(QStringLiteral("lastOwner")), stats().value(QStringLiteral("appA")));
    QVERIFY(bool(inspect()));
    const QString text = QStringLiteral("café\n日本語");
    QVERIFY(bool(act(InputKind::SetText, node(50), text)));
    QCOMPARE(stats().value(QStringLiteral("writes")).toInt(), 1);
    QCOMPARE(stats().value(QStringLiteral("lastText")).toString(), text);
    QCOMPARE(stats().value(QStringLiteral("lastPath")).toString(), path("entry"));
    QCOMPARE(stats().value(QStringLiteral("privateReads")).toInt(), 0);
    QCOMPARE(stats().value(QStringLiteral("textReads")).toInt(), 0);
}

void AtSpiTransportTest::targetIsolation()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    auto other = createAtSpiChannel();
    QList<ComputerWindow> windows;
    QVERIFY(bool(other->list(windows)));
    for (const QString &title : {QStringLiteral("Other"), QStringLiteral("Foreign")}) {
        for (const auto &window : windows) {
            if (window.title != title) continue;
            QVERIFY(bool(other->bind(window, LeaseLevel::Control, [] { return true; })));
            QList<AccessibleNode> foreignNodes;
            QVERIFY(bool(other->inspect(foreignNodes, [] { return true; })));
            for (const auto &entry : foreignNodes) {
                if (!entry.actionable) continue;
                QCOMPARE(act(InputKind::ClickElement, entry.id).code, Code::NotFound);
            }
        }
    }
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
    QVERIFY(bool(act(InputKind::ClickElement, node(10))));
    QCOMPARE(stats().value(QStringLiteral("lastOwner")), stats().value(QStringLiteral("appA")));
}

void AtSpiTransportTest::ownProcessExcluded()
{
    auto self = QDBusConnection::connectToBus(address_, QStringLiteral("test-own-atspi-owner"));
    QVERIFY(self.isConnected());
    QCOMPARE(control("SetSelfOwner", {self.baseService()}).type(), QDBusMessage::ReplyMessage);
    QVERIFY(bool(channel_->list(windows_)));
    QCOMPARE(windows_.size(), 3);
    // The own-process application is rejected before any accessible object call.
    // It intentionally exports no object at all.
    QDBusConnection::disconnectFromBus(self.name());
}

void AtSpiTransportTest::observeAndUnsupportedInput()
{
    QVERIFY(bool(bind(QStringLiteral("Selected"), LeaseLevel::Observe))); QVERIFY(bool(inspect()));
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::Denied);
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(act(InputKind::Key, node(10), QStringLiteral("Enter")).code, Code::Unsupported);
    QCOMPARE(act(InputKind::ClickPoint, node(10)).code, Code::Unsupported);
    QImage image(1, 1, QImage::Format_ARGB32);
    QCOMPARE(channel_->capture(image, [] { return true; }).code, Code::Unsupported);
    QVERIFY(image.isNull());
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
}

void AtSpiTransportTest::protectedAndInsensitiveControls()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(act(InputKind::SetText, node(80), QStringLiteral("secret")).code, Code::Denied);
    QCOMPARE(act(InputKind::SetText, node(110), QStringLiteral("replacement")).code, Code::Denied);
    QCOMPARE(act(InputKind::ClickElement, node(150)).code, Code::Denied);
    QCOMPARE(act(InputKind::SetText, node(50), QString(4097, QLatin1Char('x'))).code, Code::Invalid);
    QCOMPARE(act(InputKind::SetText, node(50), QString(QChar(0))).code, Code::Invalid);
    QCOMPARE(stats().value(QStringLiteral("writes")).toInt(), 0);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
}

void AtSpiTransportTest::currentMembershipAndCapabilities()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(control("Reparent").type(), QDBusMessage::ReplyMessage);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::NotFound);
    QCOMPARE(control("Reset").type(), QDBusMessage::ReplyMessage);
    QVERIFY(bool(inspect()));
    QCOMPARE(control("PasswordNow").type(), QDBusMessage::ReplyMessage);
    const Status protectedStatus = act(InputKind::SetText, node(50), QStringLiteral("not sent"));
    QVERIFY(protectedStatus.code == Code::NotFound || protectedStatus.code == Code::Denied);
    QCOMPARE(control("DisableNow").type(), QDBusMessage::ReplyMessage);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::Denied);
    QCOMPARE(stats().value(QStringLiteral("writes")).toInt(), 0);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
}

void AtSpiTransportTest::snapshotReplacementAndServiceLoss()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    const QString old = node(10);
    QVERIFY(bool(inspect()));
    QCOMPARE(act(InputKind::ClickElement, old).code, Code::NotFound);
    QCOMPARE(control("ReplaceNode").type(), QDBusMessage::ReplyMessage);
    // The next production read pumps the native event queue before dispatch.
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::NotFound);
    QVERIFY(bool(inspect()));
    QCOMPARE(control("DeleteNode").type(), QDBusMessage::ReplyMessage);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::NotFound);
    QCOMPARE(control("Reset").type(), QDBusMessage::ReplyMessage);
    QVERIFY(bool(inspect()));
    QCOMPARE(control("LoseApplication").type(), QDBusMessage::ReplyMessage);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::NotFound);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QVERIFY(bool(act(InputKind::ClickElement, node(10))));
}

void AtSpiTransportTest::preBindWindowReplacement()
{
    QVERIFY(bool(channel_->list(windows_)));
    const ComputerWindow offered = windows_.front();
    QCOMPARE(offered.title, QStringLiteral("Selected"));
    QCOMPARE(control("ReplaceWindow").type(), QDBusMessage::ReplyMessage);
    const Status status = channel_->bind(offered, LeaseLevel::Control, [] { return true; });
    QCOMPARE(status.code, Code::NotFound);
    windows_.clear();
    QVERIFY(bool(channel_->list(windows_)));
    QVERIFY(windows_.front().id != offered.id);
    QCOMPARE(channel_->bind(offered, LeaseLevel::Control, [] { return true; }).code, Code::NotFound);
    QVERIFY(bool(channel_->bind(windows_.front(), LeaseLevel::Control, [] { return true; })));
}

void AtSpiTransportTest::observedWindowLossRetiresOffer_data()
{
    QTest::addColumn<bool>("boundFirst");
    QTest::newRow("loss-during-initial-bind") << false;
    QTest::newRow("loss-during-bound-inspection") << true;
}

void AtSpiTransportTest::observedWindowLossRetiresOffer()
{
    QFETCH(bool, boundFirst);
    QVERIFY(bool(channel_->list(windows_)));
    const ComputerWindow offered = windows_.front();
    QCOMPARE(offered.title, QStringLiteral("Selected"));
    if (boundFirst) QVERIFY(bool(channel_->bind(offered, LeaseLevel::Control, [] { return true; })));
    QCOMPARE(control("DeleteWindowWithoutEvent").type(), QDBusMessage::ReplyMessage);
    const Status missing = boundFirst ? inspect() : channel_->bind(offered, LeaseLevel::Control, [] { return true; });
    QCOMPARE(missing.code, Code::NotFound);
    QCOMPARE(lostCalls_, boundFirst ? 1 : 0);
    // Reset restores the same owner/path without emitting lifetime events.
    QCOMPARE(control("Reset").type(), QDBusMessage::ReplyMessage);
    QCOMPARE(channel_->bind(offered, LeaseLevel::Control, [] { return true; }).code, Code::NotFound);
    windows_.clear();
    QVERIFY(bool(channel_->list(windows_)));
    QVERIFY(windows_.front().id != offered.id);
    QVERIFY(bool(channel_->bind(windows_.front(), LeaseLevel::Control, [] { return true; })));
}

void AtSpiTransportTest::foreignDescendantsFailClosed()
{
    QVERIFY(bool(bind()));
    QCOMPARE(control("SetMode", {QStringLiteral("foreignChild")}).type(), QDBusMessage::ReplyMessage);
    QCOMPARE(inspect().code, Code::NotFound);
    QVERIFY(nodes_.isEmpty());
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
}

void AtSpiTransportTest::verifiedEmbeddedDescendants()
{
    QVERIFY(bool(bind()));
    QCOMPARE(control("SetMode", {QStringLiteral("foreignEmbedded")}).type(), QDBusMessage::ReplyMessage);
    QVERIFY(bool(inspect()));
    QVERIFY(bool(act(InputKind::ClickElement, node(10))));
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 1);
    QCOMPARE(stats().value(QStringLiteral("lastOwner")), stats().value(QStringLiteral("appB")));
    QCOMPARE(stats().value(QStringLiteral("lastPath")).toString(), path("button"));
}

void AtSpiTransportTest::boundedAndErrorReplies_data()
{
    QTest::addColumn<QString>("mode"); QTest::addColumn<int>("expected");
    QTest::newRow("access-denied") << QStringLiteral("denied") << int(Code::Denied);
    QTest::newRow("wrong-wire-type") << QStringLiteral("malformed") << int(Code::Failed);
    QTest::newRow("bounded-children") << QStringLiteral("oversize") << int(Code::Busy);
    QTest::newRow("bounded-depth") << QStringLiteral("deep") << int(Code::Busy);
    QTest::newRow("unresponsive-service") << QStringLiteral("timeout") << int(Code::Failed);
}

void AtSpiTransportTest::boundedAndErrorReplies()
{
    QFETCH(QString, mode); QFETCH(int, expected);
    QVERIFY(bool(bind()));
    QCOMPARE(control("SetMode", {mode}).type(), QDBusMessage::ReplyMessage);
    QElapsedTimer timer; timer.start();
    const Status status = inspect();
    QCOMPARE(int(status.code), expected);
    if (mode == QLatin1String("timeout")) QVERIFY(timer.elapsed() < 2500);
    QVERIFY(nodes_.isEmpty());
    QVERIFY(!status.message.contains(QStringLiteral("PRIVATE")));
}

void AtSpiTransportTest::mutationErrors_data()
{
    QTest::addColumn<QString>("mode");
    QTest::newRow("provider-error") << QStringLiteral("remoteError");
    QTest::newRow("provider-refuses") << QStringLiteral("rejected");
    QTest::newRow("malformed-reply") << QStringLiteral("badMutationReply");
}

void AtSpiTransportTest::mutationErrors()
{
    QFETCH(QString, mode);
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(control("SetMode", {mode}).type(), QDBusMessage::ReplyMessage);
    const QString id = node(10);
    const Status status = act(InputKind::ClickElement, id);
    QCOMPARE(status.code, Code::Failed);
    QVERIFY(!status.message.contains(QStringLiteral("PRIVATE")));
    QCOMPARE(act(InputKind::ClickElement, id).code, Code::NotFound);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
}

void AtSpiTransportTest::mutationEventDoesNotUndoSuccess()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(control("SetMode", {QStringLiteral("mutationEvent")}).type(), QDBusMessage::ReplyMessage);
    QVERIFY(bool(act(InputKind::ClickElement, node(10))));
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 1);
}

void AtSpiTransportTest::readBarrier()
{
    barrierSeen_ = true;
    permitted_ = false;
    QDBusMessage release = QDBusMessage::createMethodCall(FixtureService, FixturePath, FixtureInterface, QStringLiteral("ReleaseBarrier"));
    QDBusConnection::sessionBus().asyncCall(release);
}

void AtSpiTransportTest::revokedDuringRead()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(control("SetMode", {QStringLiteral("barrier")}).type(), QDBusMessage::ReplyMessage);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::Denied);
    QVERIFY(barrierSeen_);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
    QCOMPARE(stats().value(QStringLiteral("writes")).toInt(), 0);
}

void AtSpiTransportTest::registryServiceLoss()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(control("LoseRegistry").type(), QDBusMessage::ReplyMessage);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::NotFound);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QVERIFY(bool(act(InputKind::ClickElement, node(10))));
}

void AtSpiTransportTest::idleTargetLoss_data()
{
    QTest::addColumn<QString>("operation");
    QTest::newRow("window-replaced") << QStringLiteral("ReplaceWindow");
    QTest::newRow("application-disconnected") << QStringLiteral("LoseApplication");
    QTest::newRow("registry-disconnected") << QStringLiteral("LoseRegistry");
    QTest::newRow("accessibility-bus-disconnected") << QStringLiteral("bus");
}

void AtSpiTransportTest::idleTargetLoss()
{
    QFETCH(QString, operation);
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    if (operation == QLatin1String("bus")) {
        daemon_.terminate();
        QVERIFY(daemon_.waitForFinished(2000));
    } else {
        QCOMPARE(control(operation.toLatin1().constData()).type(), QDBusMessage::ReplyMessage);
    }
    // No native request is outstanding: loss must reach the backend via events.
    QTRY_COMPARE_WITH_TIMEOUT(lostCalls_, 1, 2000);
    QCOMPARE(act(InputKind::ClickElement, node(10)).code, Code::NotFound);
    QCOMPARE(lostCalls_, 1);
    QCOMPARE(stats().value(QStringLiteral("clicks")).toInt(), 0);
}

void AtSpiTransportTest::occlusionAndNormalCloseDoNotRevoke()
{
    QVERIFY(bool(bind())); QVERIFY(bool(inspect()));
    QCOMPARE(control("OccludeWindow").type(), QDBusMessage::ReplyMessage);
    const Status observation = inspect();
    QVERIFY(observation.code == Code::Ok || observation.code == Code::NotFound);
    QCOMPARE(lostCalls_, 0);
    channel_->close();
    QCOMPARE(lostCalls_, 0);
    QCOMPARE(inspect().code, Code::NotFound);
}

void AtSpiTransportTest::emptyBoundsDoNotInventGeometry()
{
    QVERIFY(bool(bind()));
    QCOMPARE(control("SetMode", {QStringLiteral("emptyBounds")}).type(), QDBusMessage::ReplyMessage);
    QVERIFY(bool(inspect()));
    for (const auto &entry : nodes_) QVERIFY(entry.bounds.isEmpty());
}

int main(int argc, char **argv)
{
    QCoreApplication application(argc, argv);
    const QStringList arguments = application.arguments();
    if (arguments.size() == 3 && arguments.at(1) == QLatin1String("--atspi-fixture")) {
        Fixture fixture(arguments.at(2));
        if (!fixture.ready()) return 2;
        QTextStream stream(stdout);
        stream << "READY\n"; stream.flush();
        return application.exec();
    }
    AtSpiTransportTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "atspi_transport_test.moc"
