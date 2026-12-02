#include "native_channel.h"
#include "atspi_wire.h"

#include <QCoreApplication>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusVariant>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QHash>
#include <QScopedValueRollback>
#include <QSet>
#include <QUuid>
#include <algorithm>
#include <limits>

namespace gxde::platform::detail {
namespace {
using namespace atspi;
constexpr int MaxNodes = 256, MaxDepth = 32, MaxChildren = 256, MaxApps = 128;
constexpr int MaxCalls = 8192, OperationMs = 5000, CallMs = 600, MaxText = 4096;
const Ref BusDaemon{QStringLiteral("org.freedesktop.DBus"), QDBusObjectPath(QStringLiteral("/org/freedesktop/DBus"))};

Status denied() { return {Code::Denied, QStringLiteral("Accessibility authorization is no longer valid.")}; }
Status stale() { return {Code::NotFound, QStringLiteral("The accessibility target or snapshot is no longer current.")}; }
Status malformed() { return {Code::Failed, QStringLiteral("The accessibility service returned an invalid reply.")}; }
Status boundExceeded() { return {Code::Busy, QStringLiteral("The accessibility operation exceeded its traversal or time bound.")}; }
Status remoteError(const QDBusMessage &reply)
{
    // Never propagate a provider's error text: it can contain entered or private text.
    const QString name = reply.errorName();
    if (name == QLatin1String("org.freedesktop.DBus.Error.AccessDenied") ||
        name == QLatin1String("org.freedesktop.DBus.Error.AuthFailed"))
        return {Code::Denied, QStringLiteral("Accessibility access was denied by D-Bus.")};
    if (name == QLatin1String("org.freedesktop.DBus.Error.UnknownObject") ||
        name == QLatin1String("org.freedesktop.DBus.Error.ServiceUnknown") ||
        name == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner"))
        return stale();
    if (name == QLatin1String("org.freedesktop.DBus.Error.UnknownMethod") ||
        name == QLatin1String("org.freedesktop.DBus.Error.UnknownInterface"))
        return {Code::Unsupported, QStringLiteral("The required accessibility interface is unavailable.")};
    return {Code::Failed, QStringLiteral("The accessibility D-Bus request failed; input is never retried.")};
}

template<class T> bool decode(const QVariant &value, T &out)
{
    const char *signature = QDBusMetaType::typeToSignature(QMetaType::fromType<T>());
    if (!signature)
        return false;
    if (value.metaType() == QMetaType::fromType<QDBusArgument>()) {
        if (value.value<QDBusArgument>().currentSignature() != QLatin1String(signature))
            return false;
    } else if (value.metaType() != QMetaType::fromType<T>()) {
        return false;
    }
    out = qdbus_cast<T>(value);
    return true;
}

class AtSpiChannel final : public QObject, public NativeChannel {
    Q_OBJECT
public:
    AtSpiChannel() = default; // Deliberately does not connect to or activate either bus.
    ~AtSpiChannel() override { disconnectBus(); }
    Status list(QList<ComputerWindow> &out) override;
    Status bind(const ComputerWindow &target, LeaseLevel level, const Permit &allow) override;
    void close() override;
    Status inspect(QList<AccessibleNode> &out, const Permit &allow) override;
    Status capture(QImage &frame, const Permit &) override
    {
        frame = {};
        return {Code::Unsupported, QStringLiteral("AT-SPI does not provide window capture.")};
    }
    Status act(const Input &input, const Permit &allow) override;

private:
    struct Operation {
        Permit allow;
        quint64 revision;
        QElapsedTimer clock;
        int calls = 0;
        Operation(Permit permit, quint64 serial) : allow(std::move(permit)), revision(serial) { clock.start(); }
    };
    struct Target { Ref window, app; uint role = 0; };
    struct Metadata {
        uint role = 0;
        States states;
        QStringList interfaces;
        bool privateText = false, password = false, actionable = false, editable = false;
    };
    struct Snapshot { Ref ref, parent; QString parentId; uint role = 0; };

    Status guard(const Operation &op) const;
    Status invoke(const QDBusConnection &connection, const Ref &ref, const char *interface,
                  const char *member, const QVariantList &args, Operation &op,
                  QDBusMessage &reply, bool autoStart = false, bool mutation = false);
    template<class T> Status call(const Ref &ref, const char *interface, const char *member,
                                 const QVariantList &args, Operation &op, T &out, bool mutation = false)
    {
        QDBusMessage reply;
        Status status = invoke(*bus_, ref, interface, member, args, op, reply, false, mutation);
        if (!status) return status;
        if (reply.arguments().size() != 1 || !decode(reply.arguments().front(), out)) return malformed();
        return {};
    }
    template<class T> Status property(const Ref &ref, const char *interface, const char *name,
                                     Operation &op, T &out)
    {
        QDBusVariant value;
        Status status = call(ref, Properties, "Get", {QString::fromLatin1(interface), QString::fromLatin1(name)}, op, value);
        if (!status) return status;
        return decode(value.variant(), out) ? Status{} : malformed();
    }
    Status ensureBus(Operation &op);
    void disconnectBus();
    Status canonical(Ref &ref, Operation &op);
    Status child(const Ref &parent, int index, Operation &op, Ref &out);
    Status count(const Ref &ref, Operation &op, int &out, int maximum = MaxChildren);
    Status edge(const Ref &ref, const Ref &parent, Operation &op);
    Status contains(const Ref &parent, const Ref &ref, Operation &op);
    Status externalProcess(const QString &owner, Operation &op, bool *ownProcess = nullptr);
    Status basics(const Ref &ref, Operation &op, uint &role, States &states);
    Status metadata(const Ref &ref, Operation &op, Metadata &out);
    Status validate(const Target &target, Operation &op);
    QString windowId(const Ref &ref);
    void retire(const Ref &ref) { liveIds_.remove(ref.bus + QLatin1Char('\n') + ref.path.path()); }
    void invalidate() { snapshots_.clear(); ++revision_; }
    void targetLost(const Target *observed = nullptr);

private slots:
    void objectEvent(const QDBusMessage &message);
    void windowEvent(const QDBusMessage &message);
    void ownerChanged(const QString &name, const QString &oldOwner, const QString &newOwner);
    void busDisconnected();

private:
    std::unique_ptr<QDBusConnection> bus_;
    QString connectionName_, busEpoch_;
    Ref registry_;
    QHash<QString, Target> listed_;
    QHash<QString, QString> liveIds_;
    QHash<QString, Snapshot> snapshots_;
    QSet<QString> observedOwners_;
    QSet<QString> pendingOwners_; // External exporters whose references are in this discovery/bind.
    Target selected_;
    LeaseLevel level_ = LeaseLevel::Observe;
    quint64 revision_ = 0;
    bool bound_ = false, busy_ = false, busLost_ = false;
};

Status AtSpiChannel::guard(const Operation &op) const
{
    if (op.allow && !op.allow()) return denied();
    if (op.revision != revision_) return stale();
    if (op.clock.elapsed() >= OperationMs || op.calls >= MaxCalls) return boundExceeded();
    return {};
}

Status AtSpiChannel::invoke(const QDBusConnection &connection, const Ref &ref, const char *interface,
                           const char *member, const QVariantList &args, Operation &op,
                           QDBusMessage &reply, bool autoStart, bool mutation)
{
    Status status = guard(op);
    if (!status) return status;
    if (!connection.isConnected()) {
        if (bus_ && connection.name() == bus_->name()) busDisconnected();
        return {Code::NotFound, QStringLiteral("The accessibility bus disconnected.")};
    }
    QDBusMessage message = QDBusMessage::createMethodCall(ref.bus, ref.path.path(), QString::fromLatin1(interface), QString::fromLatin1(member));
    message.setAutoStartService(autoStart);
    message.setArguments(args);
    ++op.calls;
    // The permit is checked after all blocking reads and immediately before sending
    // any request, including DoAction and SetTextContents. Nested dispatch is denied.
    status = guard(op);
    if (!status) return status;
    QDBusPendingCallWatcher pending(connection.asyncCall(message, std::min(CallMs, OperationMs - int(op.clock.elapsed()))));
    QEventLoop loop;
    QObject::connect(&pending, &QDBusPendingCallWatcher::finished, &loop, &QEventLoop::quit);
    if (!pending.isFinished()) loop.exec(QEventLoop::ExcludeUserInputEvents);
    // A successful mutation normally changes the tree and can destroy its own
    // node. Those events invalidate future input, not the provider's reply.
    status = mutation ? (op.allow && !op.allow() ? denied() : Status{}) : guard(op);
    if (!status) return status;
    reply = pending.reply();
    if (reply.type() == QDBusMessage::ErrorMessage) {
        const QString error = reply.errorName();
        const bool serviceGone = error == QLatin1String("org.freedesktop.DBus.Error.ServiceUnknown") ||
                                 error == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner");
        const bool windowGone = error == QLatin1String("org.freedesktop.DBus.Error.UnknownObject") && ref == selected_.window;
        if (bound_ && (windowGone || (serviceGone && (observedOwners_.contains(ref.bus) || ref.bus == registry_.bus)))) targetLost();
        return remoteError(reply);
    }
    return reply.type() == QDBusMessage::ReplyMessage ? Status{} : malformed();
}

void AtSpiChannel::disconnectBus()
{
    close();
    listed_.clear();
    liveIds_.clear();
    bus_.reset();
    if (!connectionName_.isEmpty()) QDBusConnection::disconnectFromBus(connectionName_);
    connectionName_.clear();
}

Status AtSpiChannel::ensureBus(Operation &op)
{
    if (bus_ && bus_->isConnected() && !busLost_) return {};
    disconnectBus();
    op.revision = revision_;
    registerWireTypes();
    QDBusMessage reply;
    const Ref launcher{QStringLiteral("org.a11y.Bus"), QDBusObjectPath(QStringLiteral("/org/a11y/bus"))};
    Status status = invoke(QDBusConnection::sessionBus(), launcher, "org.a11y.Bus", "GetAddress", {}, op, reply, true);
    if (!status) {
        if (status.code == Code::NotFound) return {Code::Unsupported, QStringLiteral("No AT-SPI accessibility bus is available.")};
        return status;
    }
    QString address;
    if (reply.arguments().size() != 1 || !decode(reply.arguments().front(), address) || address.isEmpty() || address.size() > 4096)
        return malformed();
    connectionName_ = QStringLiteral("gxde-atspi-") + QUuid::createUuid().toString(QUuid::WithoutBraces);
    busEpoch_ = QUuid::createUuid().toString(QUuid::WithoutBraces);
    bus_ = std::make_unique<QDBusConnection>(QDBusConnection::connectToBus(address, connectionName_));
    if (!bus_->isConnected()) {
        disconnectBus();
        return {Code::Failed, QStringLiteral("Could not connect to the AT-SPI accessibility bus.")};
    }
    busLost_ = false;
    registry_ = {QString::fromLatin1(Registry), QDBusObjectPath(QString::fromLatin1(Root))};
    // Activating the registry is permitted only during explicit discovery.
    status = invoke(*bus_, registry_, Accessible, "GetRole", {}, op, reply, true);
    if (status) status = canonical(registry_, op);
    if (!status) { disconnectBus(); return status; }
    bool subscribed = bus_->connect(QStringLiteral("org.freedesktop.DBus"), QStringLiteral("/org/freedesktop/DBus"),
                                    QStringLiteral("org.freedesktop.DBus"), QStringLiteral("NameOwnerChanged"),
                                    this, SLOT(ownerChanged(QString,QString,QString)));
    subscribed = bus_->connect({}, QStringLiteral("/org/freedesktop/DBus/Local"), QStringLiteral("org.freedesktop.DBus.Local"),
                               QStringLiteral("Disconnected"), this, SLOT(busDisconnected())) && subscribed;
    for (const char *member : {"ChildrenChanged", "StateChanged", "PropertyChange", "AttributesChanged"})
        subscribed = bus_->connect({}, {}, QStringLiteral("org.a11y.atspi.Event.Object"), QString::fromLatin1(member),
                                   this, SLOT(objectEvent(QDBusMessage))) && subscribed;
    for (const char *member : {"Destroy", "Close", "Reparent"})
        subscribed = bus_->connect({}, {}, QStringLiteral("org.a11y.atspi.Event.Window"), QString::fromLatin1(member),
                                   this, SLOT(windowEvent(QDBusMessage))) && subscribed;
    if (!subscribed) {
        disconnectBus();
        return {Code::Failed, QStringLiteral("Could not subscribe to accessibility lifetime events.")};
    }
    // Registration makes providers emit events; merely adding a bus match is not enough.
    const Ref registryService{registry_.bus, QDBusObjectPath(QStringLiteral("/org/a11y/atspi/registry"))};
    for (const char *event : {"object:children-changed", "object:state-changed", "object:property-change", "object:attributes-changed",
                              "window:destroy", "window:close", "window:reparent"}) {
        status = invoke(*bus_, registryService, Registry, "RegisterEvent", {QString::fromLatin1(event), QStringList{}, QString{}}, op, reply);
        if (!status || !reply.arguments().isEmpty()) {
            disconnectBus();
            return status ? malformed() : status;
        }
    }
    return {};
}

Status AtSpiChannel::canonical(Ref &ref, Operation &op)
{
    if (ref.bus.isEmpty() || ref.bus.size() > 255 || ref.path.path() == QLatin1String(Null) || ref.path.path().size() > 2048)
        return stale();
    if (ref.bus.startsWith(QLatin1Char(':'))) return {};
    QString owner;
    Status status = call(BusDaemon, "org.freedesktop.DBus", "GetNameOwner", {ref.bus}, op, owner);
    if (!status) return status;
    if (!owner.startsWith(QLatin1Char(':'))) return malformed();
    ref.bus = owner;
    return {};
}

Status AtSpiChannel::child(const Ref &parent, int index, Operation &op, Ref &out)
{
    Status status = call(parent, Accessible, "GetChildAtIndex", {index}, op, out);
    return status ? canonical(out, op) : status;
}

Status AtSpiChannel::count(const Ref &ref, Operation &op, int &out, int maximum)
{
    Status status = property(ref, Accessible, "ChildCount", op, out);
    if (!status) return status;
    if (out < 0) return malformed();
    return out <= maximum ? Status{} : boundExceeded();
}

Status AtSpiChannel::edge(const Ref &ref, const Ref &parent, Operation &op)
{
    Ref actual;
    Status status = property(ref, Accessible, "Parent", op, actual);
    if (status) status = canonical(actual, op);
    if (!status) return status;
    if (actual != parent) return stale();
    int index = -1;
    status = call(ref, Accessible, "GetIndexInParent", {}, op, index);
    if (!status) return status;
    if (index < 0 || index >= MaxChildren) return stale();
    status = child(parent, index, op, actual);
    if (!status) return status;
    return actual == ref ? Status{} : stale();
}

Status AtSpiChannel::contains(const Ref &parent, const Ref &ref, Operation &op)
{
    int size = 0;
    Status status = count(parent, op, size, MaxApps);
    if (!status) return status;
    for (int i = 0; i < size; ++i) {
        Ref current;
        status = child(parent, i, op, current);
        if (!status) return status;
        if (current == ref) return {};
    }
    return stale();
}

Status AtSpiChannel::externalProcess(const QString &owner, Operation &op, bool *ownProcess)
{
    uint pid = 0;
    Status status = call(BusDaemon, "org.freedesktop.DBus", "GetConnectionUnixProcessID", {owner}, op, pid);
    if (!status) return status;
    if (!pid) return malformed();
    if (qint64(pid) == QCoreApplication::applicationPid()) {
        if (ownProcess) *ownProcess = true;
        return {Code::Denied, QStringLiteral("The assistant's own windows cannot be accessibility targets.")};
    }
    return {};
}

Status AtSpiChannel::basics(const Ref &ref, Operation &op, uint &role, States &states)
{
    Status status = call(ref, Accessible, "GetRole", {}, op, role);
    if (status) status = call(ref, Accessible, "GetState", {}, op, states);
    if (!status) return status;
    if (states.isEmpty() || states.size() > 8 || role == 0) return malformed();
    if (hasState(states, Defunct) || hasState(states, Stale)) return stale();
    return {};
}

Status AtSpiChannel::metadata(const Ref &ref, Operation &op, Metadata &out)
{
    Status status = basics(ref, op, out.role, out.states);
    if (status) status = call(ref, Accessible, "GetInterfaces", {}, op, out.interfaces);
    if (!status) return status;
    if (out.interfaces.size() > 32) return malformed();
    out.password = out.role == RolePassword;
    // Entry names can be the value rather than a label. Never fetch them, text
    // contents, descriptions, clipboard contents, or descendants of text controls.
    out.privateText = out.password || out.role == RoleText || out.role == RoleEntry ||
                      out.role == 11 || out.role == 52 || out.role == 60 || hasState(out.states, Editable) ||
                      out.interfaces.contains(QString::fromLatin1(Text)) || out.interfaces.contains(QString::fromLatin1(EditableText));
    const bool interactive = hasState(out.states, Enabled) && hasState(out.states, Sensitive) &&
                             hasState(out.states, Showing) && hasState(out.states, Visible) && !out.password;
    if (interactive && out.interfaces.contains(QString::fromLatin1(Action))) {
        int actions = 0;
        status = property(ref, Action, "NActions", op, actions);
        if (!status) return status;
        if (actions < 0 || actions > 64) return malformed();
        out.actionable = actions > 0;
    }
    out.editable = interactive && (out.role == RoleEntry || out.role == RoleText) &&
                   hasState(out.states, Editable) && !hasState(out.states, ReadOnly) &&
                   out.interfaces.contains(QString::fromLatin1(EditableText));
    return {};
}

Status AtSpiChannel::validate(const Target &target, Operation &op)
{
    if (!bus_ || !bus_->isConnected() || busLost_) { targetLost(&target); return stale(); }
    Status status = externalProcess(target.window.bus, op);
    if (status && target.app.bus != target.window.bus) status = externalProcess(target.app.bus, op);
    if (status) status = contains(registry_, target.app, op);
    if (status) status = edge(target.window, target.app, op);
    if (!status) {
        if (status.code == Code::NotFound && op.revision == revision_) targetLost(&target);
        return status;
    }
    uint role = 0;
    States states;
    status = basics(target.window, op, role, states);
    if (!status) {
        if (hasState(states, Defunct) ||
            (status.code == Code::NotFound && op.revision == revision_ && !hasState(states, Stale))) targetLost(&target);
        return status;
    }
    if (role != target.role || !windowRole(role)) { targetLost(&target); return stale(); }
    return {};
}

QString AtSpiChannel::windowId(const Ref &ref)
{
    const QString identity = ref.bus + QLatin1Char('\n') + ref.path.path();
    const auto existing = liveIds_.constFind(identity);
    if (existing != liveIds_.cend()) return existing.value();
    const QString id = QStringLiteral("ax:") + busEpoch_ + QLatin1Char(':') + QUuid::createUuid().toString(QUuid::WithoutBraces);
    liveIds_.insert(identity, id);
    return id;
}

Status AtSpiChannel::list(QList<ComputerWindow> &out)
{
    if (busy_) return {Code::Busy, QStringLiteral("An accessibility request is already in progress.")};
    QScopedValueRollback<bool> running(busy_, true);
    QScopedValueRollback<QSet<QString>> tracking(pendingOwners_, {});
    Operation op({}, revision_);
    Status status = ensureBus(op);
    if (!status) return status;
    listed_.clear();
    QHash<QString, Target> targets;
    QList<ComputerWindow> windows;
    int apps = 0;
    status = count(registry_, op, apps, MaxApps);
    if (!status) return status;
    QSet<QString> seen;
    for (int a = 0; a < apps; ++a) {
        Ref app;
        status = child(registry_, a, op, app);
        if (!status) return status;
        bool ownProcess = false;
        status = externalProcess(app.bus, op, &ownProcess);
        if (ownProcess) continue; // Never offer helper/consent/stop windows.
        if (!status) return status;
        pendingOwners_.insert(app.bus);
        uint role = 0;
        States states;
        status = basics(app, op, role, states);
        if (!status) return status;
        if (role != RoleApplication) return malformed();
        QString application;
        status = property(app, Accessible, "Name", op, application);
        int children = 0;
        if (status) status = count(app, op, children);
        if (!status) return status;
        for (int w = 0; w < children; ++w) {
            Ref window;
            status = child(app, w, op, window);
            if (!status) return status;
            if (window.bus != app.bus) {
                ownProcess = false;
                status = externalProcess(window.bus, op, &ownProcess);
                if (ownProcess) continue;
                if (!status) return status;
                pendingOwners_.insert(window.bus);
            }
            status = basics(window, op, role, states);
            if (!status) return status;
            if (!windowRole(role) || !hasState(states, Visible) || !hasState(states, Showing)) continue;
            status = edge(window, app, op);
            if (!status) return status;
            const QString id = windowId(window);
            if (seen.contains(id)) return malformed();
            seen.insert(id);
            if (windows.size() >= MaxNodes) return boundExceeded();
            QString title;
            status = property(window, Accessible, "Name", op, title);
            if (!status) return status;
            targets.insert(id, {window, app, role});
            windows.append({id, title.left(512), application.left(256), Channel::Accessibility});
        }
    }
    status = guard(op);
    if (!status) return status;
    listed_ = std::move(targets);
    out.append(windows);
    return {};
}

Status AtSpiChannel::bind(const ComputerWindow &target, LeaseLevel level, const Permit &allow)
{
    if (busy_) return {Code::Busy, QStringLiteral("An accessibility request is already in progress.")};
    QScopedValueRollback<bool> running(busy_, true);
    close();
    if (!allow || !allow()) return denied();
    if (level != LeaseLevel::Observe && level != LeaseLevel::Control) return {Code::Invalid, QStringLiteral("Invalid lease level.")};
    if (target.channel != Channel::Accessibility || !listed_.contains(target.id)) return stale();
    Operation op(allow, revision_);
    const Target selected = listed_.value(target.id);
    QScopedValueRollback<QSet<QString>> tracking(pendingOwners_, {selected.app.bus, selected.window.bus});
    Status status = validate(selected, op);
    if (!status) return status;
    status = guard(op);
    if (!status) return status;
    selected_ = selected;
    level_ = level;
    bound_ = true;
    observedOwners_ = {selected.window.bus, selected.app.bus};
    return {};
}

void AtSpiChannel::close()
{
    bound_ = false;
    selected_ = {};
    level_ = LeaseLevel::Observe;
    observedOwners_.clear();
    invalidate();
}

void AtSpiChannel::targetLost(const Target *observed)
{
    const bool notify = bound_;
    if (observed || notify) {
        const Ref &window = observed ? observed->window : selected_.window;
        retire(window);
        // bind() trusts this offer cache. Retiring only its ID-generation entry
        // would let a reused owner/path resurrect an old offer without relisting.
        for (auto it = listed_.begin(); it != listed_.end();) {
            if (it->window == window) it = listed_.erase(it); else ++it;
        }
    }
    close();
    // The backend may synchronously close the channel from its callback.
    const auto callback = onTargetLost;
    if (notify && callback) callback();
}

void AtSpiChannel::busDisconnected()
{
    // Ignore a queued local signal from an intentionally retired connection.
    if (bus_ && bus_->isConnected()) return;
    busLost_ = true;
    listed_.clear();
    liveIds_.clear();
    targetLost();
}

Status AtSpiChannel::inspect(QList<AccessibleNode> &out, const Permit &allow)
{
    out.clear();
    if (busy_) return {Code::Busy, QStringLiteral("An accessibility request is already in progress.")};
    QScopedValueRollback<bool> running(busy_, true);
    invalidate();
    if (!allow || !allow()) return denied();
    if (!bound_) return stale();
    Operation op(allow, revision_);
    const Target target = selected_;
    observedOwners_ = {target.window.bus, target.app.bus};
    Status status = validate(target, op);
    if (!status) return status;
    struct Work { Ref ref, parent; QString parentId; int depth; };
    QList<Work> pending{{target.window, target.app, {}, 0}};
    QSet<QString> seen;
    QSet<QString> checkedOwners{target.window.bus, target.app.bus};
    QHash<QString, Snapshot> snapshots;
    QList<AccessibleNode> result;
    const QString prefix = QStringLiteral("ax:node:") + QUuid::createUuid().toString(QUuid::WithoutBraces) + QLatin1Char(':');
    for (qsizetype index = 0; index < pending.size(); ++index) {
        const Work work = pending.at(index); // Appending may relocate the queue.
        if (!checkedOwners.contains(work.ref.bus)) {
            observedOwners_.insert(work.ref.bus);
            status = externalProcess(work.ref.bus, op);
            if (!status) return status;
            checkedOwners.insert(work.ref.bus);
        }
        const QString identity = work.ref.bus + QLatin1Char('\n') + work.ref.path.path();
        if (seen.contains(identity)) return malformed();
        seen.insert(identity);
        if (work.depth > MaxDepth) return boundExceeded();
        status = edge(work.ref, work.parent, op);
        Metadata data;
        if (status) status = metadata(work.ref, op, data);
        if (!status) return status;
        // A nested top-level window is a separate consent target, not a descendant.
        if (work.depth && windowRole(data.role)) continue;
        AccessibleNode node;
        node.id = prefix + QString::number(result.size());
        node.parent = work.parentId;
        if (data.password) {
            node.role = QStringLiteral("password text");
        } else {
            status = call(work.ref, Accessible, "GetRoleName", {}, op, node.role);
            if (!status) return status;
            node.role = node.role.left(128);
        }
        if (!data.privateText) {
            status = property(work.ref, Accessible, "Name", op, node.name);
            if (!status) return status;
            node.name = node.name.left(512);
        }
        if (data.interfaces.contains(QString::fromLatin1(Component))) {
            Extents rect;
            status = call(work.ref, Component, "GetExtents", {uint(0)}, op, rect);
            if (!status) return status;
            if (rect.width < 0 || rect.height < 0) return malformed();
            if (rect.width && rect.height) {
                if (qint64(rect.x) + rect.width - 1 > std::numeric_limits<int>::max() ||
                    qint64(rect.y) + rect.height - 1 > std::numeric_limits<int>::max()) return malformed();
                node.bounds = QRect(rect.x, rect.y, rect.width, rect.height);
            }
        }
        node.actionable = data.actionable;
        node.editable = data.editable;
        snapshots.insert(node.id, {work.ref, work.parent, work.parentId, data.role});
        result.append(node);
        if (data.privateText) continue;
        int children = 0;
        status = count(work.ref, op, children);
        if (!status) return status;
        if (pending.size() + children > MaxNodes) return boundExceeded();
        for (int i = 0; i < children; ++i) {
            Ref next;
            status = child(work.ref, i, op, next);
            if (!status) return status;
            pending.append({next, work.ref, node.id, work.depth + 1});
        }
    }
    status = guard(op);
    if (!status) return status;
    snapshots_ = std::move(snapshots);
    out = std::move(result);
    return {};
}

Status AtSpiChannel::act(const Input &input, const Permit &allow)
{
    if (busy_) return {Code::Busy, QStringLiteral("An accessibility request is already in progress.")};
    QScopedValueRollback<bool> running(busy_, true);
    if (!allow || !allow()) return denied();
    if (!bound_) return stale();
    if (level_ != LeaseLevel::Control) return {Code::Denied, QStringLiteral("The accessibility lease is observation-only.")};
    if (input.kind != InputKind::ClickElement && input.kind != InputKind::SetText)
        return {Code::Unsupported, QStringLiteral("AT-SPI accepts only node-scoped semantic actions and editable text.")};
    if (input.kind == InputKind::SetText && (input.text.size() > MaxText || input.text.contains(QChar(0)) || !input.text.isValidUtf16()))
        return {Code::Invalid, QStringLiteral("Accessibility text input is invalid or exceeds its bound.")};
    if (!snapshots_.contains(input.node)) return stale();
    const Snapshot snapshot = snapshots_.value(input.node);
    const Target target = selected_;
    Operation op(allow, revision_);
    Status status = validate(target, op);
    if (!status) return status;
    Metadata data;
    status = metadata(snapshot.ref, op, data);
    if (!status) return status;
    if (data.role != snapshot.role) return stale();
    if (data.password) return {Code::Denied, QStringLiteral("Password and protected controls cannot receive input.")};
    if ((input.kind == InputKind::SetText && !data.editable) || (input.kind == InputKind::ClickElement && !data.actionable))
        return {Code::Denied, QStringLiteral("The accessible control is not enabled for this operation.")};
    // Revalidate the entire ancestry after capability reads, not just the final
    // child edge. A container can have moved to another window in the meantime.
    Snapshot ancestor = snapshot;
    QSet<QString> checkedOwners{target.window.bus, target.app.bus};
    for (int depth = 0;; ++depth) {
        if (depth > MaxDepth) return stale();
        if (!checkedOwners.contains(ancestor.ref.bus)) {
            status = externalProcess(ancestor.ref.bus, op);
            if (!status) return status;
            checkedOwners.insert(ancestor.ref.bus);
        }
        status = edge(ancestor.ref, ancestor.parent, op);
        if (!status) return status;
        uint role = 0;
        States states;
        status = basics(ancestor.ref, op, role, states);
        if (!status) return status;
        if (role != ancestor.role) return stale();
        if (role == RolePassword) return {Code::Denied, QStringLiteral("Password and protected controls cannot receive input.")};
        if (ancestor.ref == target.window) break;
        if (windowRole(role) || ancestor.parentId.isEmpty() || !snapshots_.contains(ancestor.parentId)) return stale();
        ancestor = snapshots_.value(ancestor.parentId);
    }
    // Native events invalidate the generation throughout these reads; invoke
    // checks it and the atomic permit immediately before sending the input.
    bool accepted = false;
    if (input.kind == InputKind::SetText)
        status = call(snapshot.ref, EditableText, "SetTextContents", {input.text}, op, accepted, true);
    else
        // AT-SPI specifies action zero as the default; never synthesize a key or focus.
        status = call(snapshot.ref, Action, "DoAction", {0}, op, accepted, true);
    invalidate();
    if (!status) return status;
    return accepted ? Status{} : Status{Code::Failed, QStringLiteral("The accessibility provider rejected the input.")};
}

void AtSpiChannel::ownerChanged(const QString &name, const QString &oldOwner, const QString &newOwner)
{
    if (oldOwner.isEmpty() || oldOwner == newOwner) return;
    if (name == QLatin1String(Registry) || name == registry_.bus) {
        busLost_ = true;
        listed_.clear();
        liveIds_.clear();
        targetLost();
        return;
    }
    for (auto it = listed_.begin(); it != listed_.end();) {
        if (it->window.bus == oldOwner || it->app.bus == oldOwner) {
            retire(it->window);
            it = listed_.erase(it);
        } else ++it;
    }
    const QString ownerPrefix = oldOwner + QLatin1Char('\n');
    for (auto it = liveIds_.begin(); it != liveIds_.end();) {
        if (it.key().startsWith(ownerPrefix)) it = liveIds_.erase(it); else ++it;
    }
    if (bound_ && observedOwners_.contains(oldOwner)) targetLost();
    else if (pendingOwners_.contains(oldOwner)) invalidate();
}

void AtSpiChannel::objectEvent(const QDBusMessage &message)
{
    const QVariantList args = message.arguments();
    const bool children = message.member() == QLatin1String("ChildrenChanged");
    const bool dead = message.member() == QLatin1String("StateChanged") && args.size() >= 2 &&
                      args.at(1).toInt() != 0 && args.at(0).toString() == QLatin1String("defunct");
    const bool registryOwner = message.service() == registry_.bus;
    Ref affected;
    const bool identified = children && args.size() >= 4 && decode(args.at(3).value<QDBusVariant>().variant(), affected);
    // Retire even occluded windows that are not in the latest visible listing.
    if (identified) retire(affected);
    if (dead) retire({message.service(), QDBusObjectPath(message.path())});
    bool removed = false;
    for (auto it = listed_.begin(); it != listed_.end();) {
        const bool owner = message.service() == it->window.bus;
        const bool appOwner = message.service() == it->app.bus;
        const bool lostWindow = (owner && dead && message.path() == it->window.path.path()) ||
            (appOwner && children && message.path() == it->app.path.path() && (!identified || affected.path == it->window.path));
        const bool lostApp = registryOwner && children && (!identified || affected == it->app);
        if (lostWindow || lostApp) {
            retire(it->window);
            it = listed_.erase(it);
            removed = true;
        } else ++it;
    }
    // The local consent dialog may register an entirely different application
    // during discovery. Only a relevant (or ambiguous registry) event can
    // invalidate the references collected so far. Never ignore actual target loss.
    const bool relevant = registryOwner ? !identified || !affected.bus.startsWith(':') || pendingOwners_.contains(affected.bus)
                                        : pendingOwners_.contains(message.service());
    if (removed || (busy_ && !bound_ && (children || dead) && relevant)) invalidate();
    if (!bound_) return;
    const bool selectedOwner = message.service() == selected_.window.bus;
    const bool appOwner = message.service() == selected_.app.bus;
    const bool observedOwner = observedOwners_.contains(message.service());
    if (!observedOwner && !registryOwner) return;
    if (args.size() < 4) { invalidate(); return; }
    if (children && ((appOwner && message.path() == selected_.app.path.path() && (!identified || affected.path == selected_.window.path)) ||
                     (registryOwner && (!identified || affected == selected_.app)))) {
        targetLost();
        return;
    }
    if (selectedOwner && message.path() == selected_.window.path.path() && dead) {
        targetLost();
        return;
    }
    if (observedOwner) invalidate();
}

void AtSpiChannel::windowEvent(const QDBusMessage &message)
{
    // Reparenting can be a live window-manager operation, not window loss.
    if (message.member() == QLatin1String("Reparent")) {
        if (bound_ && observedOwners_.contains(message.service())) invalidate();
        return;
    }
    retire({message.service(), QDBusObjectPath(message.path())});
    bool removed = false;
    for (auto it = listed_.begin(); it != listed_.end();) {
        if (message.service() == it->window.bus && message.path() == it->window.path.path()) {
            it = listed_.erase(it);
            removed = true;
        } else ++it;
    }
    if (removed || pendingOwners_.contains(message.service())) invalidate();
    if (bound_ && message.service() == selected_.window.bus && message.path() == selected_.window.path.path()) targetLost();
}
} // namespace

std::unique_ptr<NativeChannel> createAtSpiChannel()
{
    return std::make_unique<AtSpiChannel>();
}
} // namespace gxde::platform::detail

#include "atspi_channel.moc"
