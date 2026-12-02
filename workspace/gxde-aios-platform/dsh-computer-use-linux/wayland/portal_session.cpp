#include "portal_session.h"

#include <QDBusMetaType>
#include <QDBusObjectPath>
#include <QDBusPendingCallWatcher>
#include <QEventLoop>
#include <QHash>
#include <QUuid>
#include <limits>

namespace gxde::platform::detail {
namespace {
const QString service = QStringLiteral("org.freedesktop.portal.Desktop");
const QString desktop = QStringLiteral("/org/freedesktop/portal/desktop");
const QString screenCast = QStringLiteral("org.freedesktop.portal.ScreenCast");
const QString requestInterface = QStringLiteral("org.freedesktop.portal.Request");
const QString sessionInterface = QStringLiteral("org.freedesktop.portal.Session");

QString token()
{
    return QStringLiteral("gxde_") + QUuid::createUuid().toString(QUuid::Id128);
}

Status busError(const QDBusMessage &reply)
{
    const QString name = reply.errorName();
    Code code = Code::Failed;
    if (name.endsWith(QStringLiteral(".AccessDenied")) ||
        name.endsWith(QStringLiteral(".AuthFailed")) ||
        name.endsWith(QStringLiteral(".NotAllowed")))
        code = Code::Denied;
    else if (name.endsWith(QStringLiteral(".Cancelled")))
        code = Code::Cancelled;
    else if (name.endsWith(QStringLiteral(".ServiceUnknown")) ||
             name.endsWith(QStringLiteral(".NameHasNoOwner")) ||
             name.endsWith(QStringLiteral(".UnknownInterface")) ||
             name.endsWith(QStringLiteral(".UnknownMethod")) ||
             name.endsWith(QStringLiteral(".NotSupported")))
        code = Code::Unsupported;
    return {code, name + QStringLiteral(": ") + reply.errorMessage()};
}

bool unsignedValue(const QVariant &value, uint &number)
{
    if (value.metaType() != QMetaType::fromType<uint>())
        return false;
    number = value.toUInt();
    return true;
}
} // namespace

QDBusArgument &operator<<(QDBusArgument &argument, const PortalStream &stream)
{
    argument.beginStructure();
    argument << stream.node << stream.properties;
    argument.endStructure();
    return argument;
}

const QDBusArgument &operator>>(const QDBusArgument &argument, PortalStream &stream)
{
    argument.beginStructure();
    argument >> stream.node >> stream.properties;
    argument.endStructure();
    return argument;
}

// Listen before the method call, including when a portal returns a different
// request path. Only this unique bus client's request namespace is accepted.
class PortalResponse final : public QObject {
    Q_OBJECT
public:
    struct Result { uint code; QVariantMap values; };
    QString owner, prefix;
    QHash<QString, Result> replies;

signals:
    void received();

public slots:
    void response(uint code, const QVariantMap &values, const QDBusMessage &message)
    {
        if (message.service() != owner || !message.path().startsWith(prefix) ||
            replies.size() >= 16 || replies.contains(message.path()))
            return;
        replies.insert(message.path(), {code, values});
        emit received();
    }
};

PortalSession::PortalSession(QObject *parent) : QObject(parent)
{
    qDBusRegisterMetaType<PortalStream>();
    qDBusRegisterMetaType<PortalStreams>();
    permitTimer_.setInterval(20);
    connect(&permitTimer_, &QTimer::timeout, this, [this] { continuing(); });
}

PortalSession::~PortalSession()
{
    close();
}

QDBusMessage PortalSession::method(const QString &interface, const QString &name) const
{
    return QDBusMessage::createMethodCall(owner_, desktop, interface, name);
}

void PortalSession::invalidate(Status status)
{
    active_ = false;
    terminal_ = std::move(status);
    permitTimer_.stop();
    permit_ = {};
    if (bus_) {
        // Cleanup never needs an input permit. Also close the predicted paths:
        // the portal may have created them before returning its method reply.
        if (!owner_.isEmpty()) {
            for (const auto &path : requests_)
                bus_->send(QDBusMessage::createMethodCall(owner_, path,
                           requestInterface, QStringLiteral("Close")));
            if (!session_.isEmpty())
                bus_->send(QDBusMessage::createMethodCall(owner_, session_,
                           sessionInterface, QStringLiteral("Close")));
        }
        emit invalidated();
        // A serviceOwnerChanged handler may be on the watcher's emission stack.
        if (watcher_) {
            watcher_->disconnect(this);
            watcher_->deleteLater();
            watcher_ = nullptr;
        }
        QDBusConnection::disconnectFromBus(connectionName_);
        bus_.reset();
    }
    remote_ = QDBusUnixFileDescriptor();
    requests_.clear();
    owner_.clear();
    observedOwner_.reset();
    sender_.clear();
    session_.clear();
    connectionName_.clear();
    node_ = 0;
    serial_ = 0;
}

void PortalSession::close()
{
    invalidate({Code::Stopped, QStringLiteral("Portal window session is closed")});
}

Status PortalSession::continuing()
{
    if (!terminal_)
        return terminal_;
    if (!permit_ || !permit_()) {
        invalidate({Code::Stopped, QStringLiteral("Window-sharing permit was revoked")});
        return terminal_;
    }
    if (!bus_ || !bus_->isConnected()) {
        invalidate({Code::Stopped, QStringLiteral("Portal bus connection was lost")});
        emit revoked();
        return terminal_;
    }
    return {};
}

Status PortalSession::check(const Permit &allow)
{
    if (!allow || !allow()) {
        invalidate({Code::Stopped, QStringLiteral("Window-sharing permit was revoked")});
        return terminal_;
    }
    const Status status = continuing();
    if (!status)
        return status;
    if (!active_)
        return {Code::Stopped, QStringLiteral("No active portal window stream")};
    return {};
}

Status PortalSession::call(const QDBusMessage &message, QDBusMessage &reply, int timeoutMs)
{
    Status status = continuing();
    if (!status)
        return status;
    QDBusPendingCallWatcher pending(bus_->asyncCall(message, timeoutMs));
    QEventLoop loop;
    QTimer deadline;
    deadline.setSingleShot(true);
    bool expired = false;
    connect(&pending, &QDBusPendingCallWatcher::finished, &loop, &QEventLoop::quit);
    connect(this, &PortalSession::invalidated, &loop, &QEventLoop::quit);
    connect(&deadline, &QTimer::timeout, &loop, [&] { expired = true; loop.quit(); });
    deadline.start(timeoutMs);
    if (!pending.isFinished())
        loop.exec();
    status = continuing();
    if (!status)
        return status;
    if (expired || !pending.isFinished())
        return {Code::Failed, QStringLiteral("Portal method timed out")};
    reply = pending.reply();
    if (reply.type() == QDBusMessage::ErrorMessage)
        return busError(reply);
    return {};
}

Status PortalSession::connectPortal(const Permit &allow)
{
    close();
    if (!allow || !allow())
        return {Code::Stopped, QStringLiteral("Window-sharing permit was revoked")};
    terminal_ = {};
    permit_ = allow;
    connectionName_ = token();
    bus_.emplace(QDBusConnection::connectToBus(QDBusConnection::SessionBus, connectionName_));
    if (!bus_->isConnected()) {
        invalidate({Code::Unsupported, QStringLiteral("A session D-Bus is required for window sharing")});
        return terminal_;
    }
    if (!(bus_->connectionCapabilities() & QDBusConnection::UnixFileDescriptorPassing)) {
        invalidate({Code::Unsupported, QStringLiteral("Portal bus cannot pass PipeWire file descriptors")});
        return terminal_;
    }
    sender_ = bus_->baseService().mid(1);
    sender_.replace(QLatin1Char('.'), QLatin1Char('_'));
    permitTimer_.start();
    watcher_ = new QDBusServiceWatcher(service, *bus_,
                                      QDBusServiceWatcher::WatchForOwnerChange, this);
    connect(watcher_, &QDBusServiceWatcher::serviceOwnerChanged,
            this, &PortalSession::ownerChanged);

    auto ownerCall = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
        QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"),
        QStringLiteral("GetNameOwner"));
    ownerCall << service;
    QDBusMessage reply;
    Status status = call(ownerCall, reply);
    if (!status && reply.errorName() == QStringLiteral("org.freedesktop.DBus.Error.NameHasNoOwner")) {
        auto activate = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
            QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"),
            QStringLiteral("StartServiceByName"));
        activate << service << uint(0);
        status = call(activate, reply);
        if (status)
            status = call(ownerCall, reply);
    }
    if (!status)
        return status;
    if (reply.arguments().size() != 1 ||
        reply.arguments().front().metaType() != QMetaType::fromType<QString>() ||
        !reply.arguments().front().toString().startsWith(QLatin1Char(':')))
        return {Code::Failed, QStringLiteral("Portal has no unique bus owner")};
    owner_ = reply.arguments().front().toString();
    if (observedOwner_ && *observedOwner_ != owner_)
        return {Code::Stopped, QStringLiteral("Portal owner changed during discovery")};
    if (!bus_->connect(owner_, QString(), sessionInterface, QStringLiteral("Closed"),
                       this, SLOT(sessionClosed(QVariantMap,QDBusMessage))))
        return {Code::Failed, QStringLiteral("Cannot subscribe to portal session revocation")};
    return continuing();
}

Status PortalSession::capabilities(uint &version)
{
    auto get = method(QStringLiteral("org.freedesktop.DBus.Properties"), QStringLiteral("GetAll"));
    get << screenCast;
    QDBusMessage reply;
    const Status status = call(get, reply);
    if (!status)
        return status;
    if (reply.arguments().size() != 1)
        return {Code::Failed, QStringLiteral("Malformed ScreenCast properties")};
    const auto properties = qdbus_cast<QVariantMap>(reply.arguments().front());
    uint sources = 0;
    if (!unsignedValue(properties.value(QStringLiteral("version")), version) || version < 3 ||
        !unsignedValue(properties.value(QStringLiteral("AvailableSourceTypes")), sources) ||
        !(sources & 2u))
        return {Code::Unsupported,
                QStringLiteral("Compositor must support WINDOW streams with source_type metadata (ScreenCast v3+)")};
    return {};
}

Status PortalSession::available()
{
    Status status = connectPortal([] { return true; });
    uint version = 0;
    if (status)
        status = capabilities(version);
    close();
    return status;
}

Status PortalSession::request(const QString &name, QVariantList arguments,
                              QVariantMap options, QVariantMap &results)
{
    Status status = continuing();
    if (!status)
        return status;
    const QString prefix = desktop + QStringLiteral("/request/") + sender_ + QLatin1Char('/');
    const QString handleToken = token();
    const QString expected = prefix + handleToken;
    options.insert(QStringLiteral("handle_token"), handleToken);
    arguments.append(options);
    requests_.insert(expected);
    PortalResponse responses;
    responses.owner = owner_;
    responses.prefix = prefix;
    if (!bus_->connect(owner_, QString(), requestInterface, QStringLiteral("Response"),
                       &responses, SLOT(response(uint,QVariantMap,QDBusMessage))))
        return {Code::Failed, QStringLiteral("Cannot subscribe to portal request responses")};

    auto message = method(screenCast, name);
    message.setArguments(arguments);
    QDBusMessage reply;
    status = call(message, reply);
    if (!status)
        return status;
    if (reply.arguments().size() != 1 ||
        reply.arguments().front().metaType() != QMetaType::fromType<QDBusObjectPath>())
        return {Code::Failed, QStringLiteral("Portal returned an invalid request handle")};
    const QString actual = qvariant_cast<QDBusObjectPath>(reply.arguments().front()).path();
    if (!actual.startsWith(prefix))
        return {Code::Failed, QStringLiteral("Portal request is outside this client's namespace")};
    requests_.insert(actual);

    QEventLoop loop;
    QTimer deadline;
    deadline.setSingleShot(true);
    bool expired = false;
    connect(&responses, &PortalResponse::received, &loop, &QEventLoop::quit);
    connect(this, &PortalSession::invalidated, &loop, &QEventLoop::quit);
    connect(&deadline, &QTimer::timeout, &loop, [&] { expired = true; loop.quit(); });
    deadline.start(60000);
    while (!responses.replies.contains(actual) && !expired) {
        status = continuing();
        if (!status)
            return status;
        loop.exec();
    }
    status = continuing();
    if (!status)
        return status;
    if (expired)
        return {Code::Cancelled, QStringLiteral("Window-sharing chooser timed out")};
    requests_.remove(expected);
    requests_.remove(actual);
    const auto response = responses.replies.value(actual);
    if (response.code == 1)
        return {Code::Cancelled, QStringLiteral("Window-sharing chooser was cancelled")};
    if (response.code == 2)
        return {Code::Denied, QStringLiteral("Portal did not grant window sharing")};
    if (response.code != 0)
        return {Code::Failed, QStringLiteral("Portal returned an invalid response code")};
    results = response.values;
    return {};
}

Status PortalSession::open(const Permit &allow)
{
    auto fail = [this](Status status) { invalidate(status); return status; };
    Status status = connectPortal(allow);
    if (!status)
        return fail(status);
    uint version = 0;
    status = capabilities(version);
    if (!status)
        return fail(status);

    const QString sessionToken = token();
    session_ = desktop + QStringLiteral("/session/") + sender_ + QLatin1Char('/') + sessionToken;
    QVariantMap results;
    status = request(QStringLiteral("CreateSession"), {},
                     {{QStringLiteral("session_handle_token"), sessionToken}}, results);
    if (!status)
        return fail(status);
    const QVariant handle = results.value(QStringLiteral("session_handle"));
    // The portal specification deliberately retains type 's', not 'o'.
    if (handle.metaType() != QMetaType::fromType<QString>() || handle.toString() != session_)
        return fail({Code::Failed, QStringLiteral("Portal returned an unexpected session handle")});

    QVariantMap options{{QStringLiteral("types"), uint(2)},
                        {QStringLiteral("multiple"), false}};
    if (version >= 4)
        options.insert(QStringLiteral("persist_mode"), uint(0));
    status = request(QStringLiteral("SelectSources"),
                     {QVariant::fromValue(QDBusObjectPath(session_))}, options, results);
    if (!status)
        return fail(status);
    status = request(QStringLiteral("Start"),
                     {QVariant::fromValue(QDBusObjectPath(session_)), QString()}, {}, results);
    if (!status)
        return fail(status);
    const QVariant streamsValue = results.value(QStringLiteral("streams"));
    if (streamsValue.metaType() != QMetaType::fromType<QDBusArgument>() ||
        qvariant_cast<QDBusArgument>(streamsValue).currentSignature() != QStringLiteral("a(ua{sv})"))
        return fail({Code::Failed, QStringLiteral("Portal returned malformed stream metadata")});
    const auto streams = qdbus_cast<PortalStreams>(streamsValue);
    uint sourceType = 0;
    if (streams.size() != 1 || !streams.front().node ||
        streams.front().node == std::numeric_limits<uint>::max() ||
        !unsignedValue(streams.front().properties.value(QStringLiteral("source_type")), sourceType) ||
        sourceType != 2)
        return fail({Code::Unsupported, QStringLiteral("Portal must grant exactly one WINDOW stream; no desktop fallback")});
    node_ = streams.front().node;
    const auto serialValue = streams.front().properties.value(QStringLiteral("pipewire-serial"));
    if (serialValue.isValid()) {
        if (serialValue.metaType() != QMetaType::fromType<quint64>() || !serialValue.toULongLong())
            return fail({Code::Failed, QStringLiteral("Portal returned an invalid PipeWire object serial")});
        serial_ = serialValue.toULongLong();
    } else if (version >= 6) {
        return fail({Code::Unsupported, QStringLiteral("ScreenCast v6 must identify the window by PipeWire object serial")});
    }

    auto openRemote = method(screenCast, QStringLiteral("OpenPipeWireRemote"));
    openRemote << QVariant::fromValue(QDBusObjectPath(session_)) << QVariantMap();
    QDBusMessage reply;
    status = call(openRemote, reply);
    if (!status)
        return fail(status);
    if (reply.arguments().size() != 1 ||
        reply.arguments().front().metaType() != QMetaType::fromType<QDBusUnixFileDescriptor>())
        return fail({Code::Failed, QStringLiteral("Portal returned no PipeWire file descriptor")});
    remote_ = qvariant_cast<QDBusUnixFileDescriptor>(reply.arguments().front());
    if (!remote_.isValid())
        return fail({Code::Failed, QStringLiteral("Portal returned an invalid PipeWire file descriptor")});
    status = continuing();
    if (!status)
        return fail(status);
    active_ = true;
    return {};
}

void PortalSession::sessionClosed(const QVariantMap &, const QDBusMessage &message)
{
    if (message.service() == owner_ && message.path() == session_) {
        invalidate({Code::Stopped, QStringLiteral("Portal revoked the selected window session")});
        emit revoked();
    }
}

void PortalSession::ownerChanged(const QString &, const QString &, const QString &newOwner)
{
    observedOwner_ = newOwner;
    if (!owner_.isEmpty() && newOwner != owner_) {
        invalidate({Code::Stopped, QStringLiteral("Portal service owner changed; sharing was revoked")});
        emit revoked();
    }
}
} // namespace gxde::platform::detail

#include "portal_session.moc"
