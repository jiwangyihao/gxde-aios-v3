// Linux, headless real-Host witness. Launch only through test/parity-header-stock.test.mjs.
// Production dependencies (no private access, fake Session, or replacement Host):
// net/DshTransport, input/SelectedFilePolicy, history/MessageVersionIndex,
// platform/DesktopDataPaths, engine/{ChatEngine,ChatSession,ChatMessageModel},
// extensions/{ExtensionHost,KitDocument,MascotPacks}; Qt Core/Gui/Network/WebSockets/Qml/Quick/Test.
// Generate the ordinary production QObject moc files and FrozenSlots.h from contracts/ui/slots.json.
// The single argv is the actual qml/ChatHeaderData.qml. Authentication arrives only on a bounded stdin pipe.
#include "engine/ChatEngine.h"
#include "extensions/ExtensionHost.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJSValue>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QRegularExpression>
#include <QSocketNotifier>
#include <QUrlQuery>
#include <QtTest>
#include <cerrno>
#include <cstdio>
#include <fcntl.h>
#include <memory>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
const QString Package = QStringLiteral("gxde-plugin-balance");
const QString Panel = QStringLiteral("balance");
const QString KnownProvider = QStringLiteral("deepseek-header-synthetic");
const QString UnknownProvider = QStringLiteral("header-undeclared");
const QString Model = QStringLiteral("deepseek-header-model");
const QString Unknown = QStringLiteral("—");
const QString UnknownPercent = QStringLiteral("—%");
const char *stage = "bootstrap";
struct Failure {};
void require(bool value) { if (!value) throw Failure{}; }
template<class Predicate> void until(Predicate predicate)
{
    require(QTest::qWaitFor(predicate, 4000));
}

// The actor's private stream stays open during the witness. Bound each message and keep
// processing the real Qt sockets while waiting for a native-store operation.
class Input final : public QObject {
public:
    Input() : notifier(STDIN_FILENO, QSocketNotifier::Read, this)
    {
        struct stat info {};
        require(::fstat(STDIN_FILENO, &info) == 0);
        if (S_ISSOCK(info.st_mode)) {
            // Node/libuv implements stdio 'pipe' with a Unix stream socketpair on Linux.
            int type = 0;
            socklen_t typeLength = sizeof type;
            sockaddr_storage peer {};
            socklen_t peerLength = sizeof peer;
            require(::getsockopt(STDIN_FILENO, SOL_SOCKET, SO_TYPE, &type, &typeLength) == 0 && type == SOCK_STREAM);
            require(::getpeername(STDIN_FILENO, reinterpret_cast<sockaddr *>(&peer), &peerLength) == 0
                && peer.ss_family == AF_UNIX);
        } else require(S_ISFIFO(info.st_mode));
        const int flags = ::fcntl(STDIN_FILENO, F_GETFL);
        require(flags >= 0 && ::fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK) == 0);
        connect(&notifier, &QSocketNotifier::activated, this, [this] { receive(); });
    }
    QJsonObject next(const QString &step)
    {
        until([&] { return bad || ended || !frames.isEmpty(); });
        require(!bad && !frames.isEmpty());
        auto frame = frames.takeFirst();
        require(frame.value("step").toString() == step);
        return frame;
    }
private:
    void receive()
    {
        char chunk[4096];
        while (true) {
            const auto count = ::read(STDIN_FILENO, chunk, sizeof chunk);
            if (count < 0 && errno == EINTR) continue;
            if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) break;
            if (count <= 0) { ended = true; bad |= count < 0; notifier.setEnabled(false); break; }
            buffer.append(chunk, count);
            if (buffer.size() > 16384) { bad = true; notifier.setEnabled(false); break; }
            qsizetype end;
            while ((end = buffer.indexOf('\n')) >= 0) {
                auto line = buffer.first(end);
                buffer.remove(0, end + 1);
                QJsonParseError error;
                const auto document = QJsonDocument::fromJson(line, &error);
                line.fill('\0');
                if (error.error != QJsonParseError::NoError || !document.isObject() || frames.size() >= 2) {
                    bad = true; notifier.setEnabled(false); return;
                }
                frames.append(document.object());
            }
        }
    }
    QSocketNotifier notifier;
    QByteArray buffer;
    QList<QJsonObject> frames;
    bool ended = false, bad = false;
};

QJsonValue jsonProperty(const QObject &object, const char *name)
{
    auto value = object.property(name);
    if (value.metaType() == QMetaType::fromType<QJSValue>()) value = value.value<QJSValue>().toVariant();
    return QJsonValue::fromVariant(value);
}

QJsonObject pluginData(const QObject &header, const ExtensionHost &extensions)
{
    const auto token = header.property("_watchToken").toString();
    require(!token.isEmpty());
    return QJsonObject::fromVariantMap(extensions.panelData(token));
}

// Retain the real readback, with endpoint authorities removed from captions.
// No settings, credentials, launch URL, cookie, prompt, or session identifier is emitted.
QJsonObject safePluginData(QJsonObject data)
{
    static const QRegularExpression authority(QStringLiteral(R"(https?://[^/\s]+)"));
    for (const auto &source : {QStringLiteral("deepseek"), QStringLiteral("gateway")}) {
        auto row = data.value(source).toObject();
        if (row.contains("caption")) row.insert("caption", row.value("caption").toString().replace(authority, QStringLiteral("[source]")));
        data.insert(source, row);
    }
    return data;
}

QJsonObject snapshot(const QObject &header, const ChatSession &session, const ExtensionHost &extensions)
{
    QJsonObject context, balance;
    for (const auto *name : {"contextKnown", "contextRatio", "contextText", "contextSource"})
        context.insert(QString::fromLatin1(name), jsonProperty(header, name));
    for (const auto *name : {"balanceKnown", "balanceText", "balanceSource", "balanceCheckedAt", "balanceRows"})
        balance.insert(QString::fromLatin1(name), jsonProperty(header, name));
    return {{"context", context}, {"balance", balance},
        {"route", QJsonObject::fromVariantMap(session.model())},
        {"capacity", QJsonObject::fromVariantMap(session.contextCapacity())},
        {"requestAccounting", QJsonObject::fromVariantMap(session.requestAccounting())},
        {"usage", QJsonObject::fromVariantMap(session.usage())},
        {"pluginData", safePluginData(pluginData(header, extensions))}};
}

void emitFrame(const QString &step, QJsonObject value = {})
{
    value.insert("step", step);
    const auto bytes = QByteArrayLiteral("GXDE_HEADER_QT ") + QJsonDocument(value).toJson(QJsonDocument::Compact) + '\n';
    require(bytes.size() <= 32768);
    QFile output;
    require(output.open(stdout, QIODevice::WriteOnly));
    require(output.write(bytes) == bytes.size() && output.flush());
}

void unknownBalance(const QObject &header)
{
    require(!header.property("balanceKnown").toBool());
    require(header.property("balanceText").toString() == Unknown);
    require(header.property("balanceSource").toString().isEmpty());
    require(header.property("balanceCheckedAt").toDouble() == 0);
    require(jsonProperty(header, "balanceRows").toArray().isEmpty());
}

void knownBalance(const QObject &header, const ExtensionHost &extensions, double amount, const QString &unit)
{
    const auto rows = jsonProperty(header, "balanceRows").toArray();
    require(header.property("balanceKnown").toBool() && rows.size() == 1);
    require(rows.first().toObject().value("source").toString() == QStringLiteral("gateway"));
    require(header.property("balanceSource").toString() == QStringLiteral("中转令牌"));
    require(header.property("balanceText").toString() == QString::number(amount) + u' ' + unit);
    const auto data = pluginData(header, extensions);
    require(!data.value("deepseek").toObject().contains("summary"));
    const auto summary = data.value("gateway").toObject().value("summary").toObject();
    const auto remaining = summary.value("remaining").toArray();
    require(remaining.size() == 1 && remaining.first().toObject().value("amount").toDouble(-1) == amount);
    require(remaining.first().toObject().value("currency").toString() == unit);
    require(summary.value("checkedAt").toDouble() == header.property("balanceCheckedAt").toDouble());
    require(summary.value("checkedAt").toInteger() > 0); // Observation time, not a client-clock expiry test.
}

QJsonObject queryAction(const QJsonObject &node)
{
    if (node.value("type").toString() == QStringLiteral("actions")) {
        for (const auto &item : node.value("items").toArray()) {
            const auto action = item.toObject().value("action").toObject();
            if (action.value("id").toString() == QStringLiteral("query")) return action;
        }
    }
    for (const auto &child : node.value("children").toArray()) {
        const auto action = queryAction(child.toObject());
        if (!action.isEmpty()) return action;
    }
    return {};
}

void query(ExtensionHost &extensions)
{
    const auto panel = extensions.panel();
    require(extensions.panelVisible() && !extensions.panelBusy() && !panel.contains("error"));
    require(panel.value("pkg").toString() == Package && panel.value("id").toString() == Panel);
    const auto action = queryAction(QJsonObject::fromVariantMap(panel.value("rendered").toMap()));
    require(!action.isEmpty() && action.value("args").toObject().isEmpty());
    const auto viewToken = panel.value("viewToken").toString();
    require(!viewToken.isEmpty());
    extensions.invokePanel(viewToken, action.value("id").toString(), action.value("args").toObject().toVariantMap());
}

void prove(const QString &qmlPath, Input &input)
{
    auto bootstrap = input.next(QStringLiteral("bootstrap"));
    QUrl launch(bootstrap.take("launchUrl").toString(), QUrl::StrictMode);
    const QUrlQuery queryItems(launch);
    require(launch.isValid() && launch.scheme() == QStringLiteral("http") && launch.host() == QStringLiteral("127.0.0.1")
        && launch.port() > 0 && launch.userInfo().isEmpty() && !launch.hasFragment() && launch.path() == QStringLiteral("/")
        && queryItems.queryItems().size() == 1 && !queryItems.queryItemValue(QStringLiteral("token")).isEmpty());
    const auto sessionId = bootstrap.take("sessionId").toString();
    require(!sessionId.isEmpty());
    bootstrap = {};

    DshTransport transport;
    ChatEngine chat(&transport);
    ExtensionHost extensions(&transport, nullptr, QDir::homePath() + QStringLiteral("/extensions.ini"));
    stage = "native-connect";
    transport.login(launch);
    launch.clear();
    until([&] { return transport.authenticated() && chat.connected() && chat.hasVerifiedSession(sessionId); });
    chat.selectSession(sessionId);
    auto *session = chat.selectedSession();
    require(session && session->sessionId() == sessionId);
    until([&] { return session->ready() && !extensions.busy() && !extensions.bridgeVersion().isEmpty(); });
    require(session->model().value("provider").toString() == KnownProvider && session->model().value("model").toString() == Model);
    stage = "enable-balance";
    extensions.setPluginEnabled(Package, true);
    require(extensions.lastError().isEmpty());

    stage = "actual-qml";
    QQmlEngine qml;
    qml.setOutputWarningsToStandardError(false);
    QQmlEngine::setObjectOwnership(&chat, QQmlEngine::CppOwnership);
    QQmlEngine::setObjectOwnership(session, QQmlEngine::CppOwnership);
    QQmlEngine::setObjectOwnership(&extensions, QQmlEngine::CppOwnership);
    QQmlComponent component(&qml, QUrl::fromLocalFile(qmlPath));
    require(component.status() == QQmlComponent::Ready);
    std::unique_ptr<QObject> header(component.createWithInitialProperties({
        {"engine", QVariant::fromValue(static_cast<QObject *>(&chat))},
        {"session", QVariant::fromValue(static_cast<QObject *>(session))},
        {"extensions", QVariant::fromValue(static_cast<QObject *>(&extensions))}}));
    require(bool(header));
    until([&] { return !header->property("_watchToken").toString().isEmpty() && !pluginData(*header, extensions).isEmpty(); });
    require(!header->property("contextKnown").toBool() && header->property("contextText").toString() == UnknownPercent);
    require(!session->contextCapacity().contains("reportedTokens"));
    unknownBalance(*header);
    require(!extensions.panelVisible());
    emitFrame(QStringLiteral("passive"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("prompt"));
    stage = "reported-input";
    require(session->send(QStringLiteral("Return one short synthetic header witness reply; do not use tools.")));
    until([&] { return !session->running() && !session->sending() && session->contextCapacity().value("reportedTokens").toLongLong() == 1024
        && session->contextCapacity().value("projectedTokens").toLongLong() > 1024
        && header->property("contextKnown").toBool(); });
    const auto capacity = session->contextCapacity();
    const auto usage = session->requestAccounting().value("usage").toMap();
    require(capacity.value("provider").toString() == KnownProvider && capacity.value("model").toString() == Model);
    require(capacity.value("window").toLongLong() == 8192 && capacity.value("windowSource").toString() == QStringLiteral("configuration"));
    require(usage.value("inputTokens").toLongLong() == 768 && usage.value("cacheReadTokens").toLongLong() == 256);
    require(usage.value("outputTokens").toLongLong() == 256 && usage.value("totalTokens").toLongLong() == 1280);
    require(capacity.value("projectedTokens").toLongLong() > 1024);
    require(header->property("contextRatio").toDouble() == 0.125 && header->property("contextText").toString() == QStringLiteral("12.5%"));
    require(header->property("contextSource").toString() == KnownProvider + QStringLiteral(" / ") + Model);
    unknownBalance(*header);
    emitFrame(QStringLiteral("context"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("open-panel"));
    stage = "passive-panel";
    require(QMetaObject::invokeMethod(header.get(), "openBalanceDetails"));
    until([&] { return extensions.panelVisible() && !extensions.panelBusy() && !extensions.panel().value("viewToken").toString().isEmpty(); });
    require(!queryAction(QJsonObject::fromVariantMap(extensions.panel().value("rendered").toMap())).isEmpty());
    unknownBalance(*header);
    emitFrame(QStringLiteral("panel"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("query-positive"));
    stage = "positive-balance";
    query(extensions);
    stage = "positive-panel-data";
    until([&] { return extensions.panel().value("data").toMap().value("gateway").toMap().contains("summary"); });
    stage = "positive-observer-data";
    until([&] { return pluginData(*header, extensions).value("gateway").toObject().contains("summary"); });
    stage = "positive-balance";
    until([&] { return header->property("balanceText").toString() == QStringLiteral("12.5 USD"); });
    stage = "positive-settlement";
    until([&] { return !extensions.actionBusy(Package, Panel, QStringLiteral("query")); });
    knownBalance(*header, extensions, 12.5, QStringLiteral("USD"));
    emitFrame(QStringLiteral("positive"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("credential-changed"));
    stage = "credential-change-retirement";
    until([&] { return !header->property("balanceKnown").toBool()
        && pluginData(*header, extensions).value("gateway").toObject().value("value").toString() == QStringLiteral("未查询，请显式查询"); });
    unknownBalance(*header);
    require(!pluginData(*header, extensions).value("gateway").toObject().contains("summary"));
    emitFrame(QStringLiteral("changed"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("query-zero"));
    stage = "zero-changed-unit";
    query(extensions); // Acquire the current document's viewToken again after the credential data patches.
    until([&] { return header->property("balanceText").toString() == QStringLiteral("0 CNY")
        && !extensions.actionBusy(Package, Panel, QStringLiteral("query")); });
    knownBalance(*header, extensions, 0, QStringLiteral("CNY"));
    emitFrame(QStringLiteral("zero"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("credential-unset"));
    stage = "credential-unset-retirement";
    until([&] { return !header->property("balanceKnown").toBool()
        && pluginData(*header, extensions).value("gateway").toObject().value("value").toString() == QStringLiteral("未配置"); });
    unknownBalance(*header);
    require(!pluginData(*header, extensions).value("gateway").toObject().contains("summary"));
    emitFrame(QStringLiteral("unset"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("undeclared-prompt"));
    stage = "same-model-other-route";
    session->setModel(UnknownProvider, Model);
    until([&] { return session->model().value("provider").toString() == UnknownProvider; });
    require(!header->property("contextKnown").toBool() && header->property("contextText").toString() == UnknownPercent);
    require(session->send(QStringLiteral("Return one short synthetic undeclared-window reply; do not use tools.")));
    stage = "undeclared-reported-input";
    const bool observed = QTest::qWaitFor([&] {
        const auto sample = session->contextCapacity();
        return !session->running() && !session->sending()
            && sample.value("provider").toString() == UnknownProvider
            && sample.value("reportedTokens").toLongLong() == 83;
    }, 4000);
    if (!observed) {
        auto error = session->error();
        error.replace(QRegularExpression(QStringLiteral(R"(https?://[^/\s]+)")), QStringLiteral("[source]"));
        emitFrame(QStringLiteral("failure-observation"), {{"model", QJsonObject::fromVariantMap(session->model())},
            {"capacity", QJsonObject::fromVariantMap(session->contextCapacity())},
            {"status", session->status()}, {"error", error}});
    }
    require(observed);
    stage = "undeclared-no-model-limit";
    require(!session->contextCapacity().contains("window"));
    stage = "undeclared-header-unknown";
    require(!header->property("contextKnown").toBool() && header->property("contextText").toString() == UnknownPercent);
    require(header->property("contextSource").toString().isEmpty());
    unknownBalance(*header);
    emitFrame(QStringLiteral("undeclared"), snapshot(*header, *session, extensions));

    input.next(QStringLiteral("finish"));
    stage = "disconnect";
    extensions.closePanel();
    transport.logout();
    until([&] { return !chat.connected() && !header->property("contextKnown").toBool() && !header->property("balanceKnown").toBool(); });
    require(header->property("contextText").toString() == UnknownPercent);
    unknownBalance(*header);
    header.reset();
    emitFrame(QStringLiteral("done"));
}
}

int main(int argc, char **argv)
{
    qInstallMessageHandler([](QtMsgType, const QMessageLogContext &, const QString &) {});
    try {
        require(argc == 2 && qEnvironmentVariable("GXDE_PARITY_HEADER_ISOLATED") == QStringLiteral("1")
            && qEnvironmentVariable("QT_QPA_PLATFORM") == QStringLiteral("offscreen"));
        const auto home = qEnvironmentVariable("HOME");
        require(QFileInfo(home).canonicalFilePath() == QDir::currentPath());
        require(qEnvironmentVariable("DSH_HOME") == home + QStringLiteral("/dsh"));
        require(qEnvironmentVariable("DSH_AGENTS_HOME") == home + QStringLiteral("/agents"));
        for (const auto *name : {"XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "TMPDIR"})
            require(qEnvironmentVariable(name).startsWith(home + u'/') && QFileInfo(qEnvironmentVariable(name)).isDir());
        for (const auto *name : {"DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "SSH_AUTH_SOCK"}) require(!qEnvironmentVariableIsSet(name));
        const auto qmlPath = QFileInfo(QString::fromLocal8Bit(argv[1])).canonicalFilePath();
        require(!qmlPath.isEmpty() && QFileInfo(qmlPath).fileName() == QStringLiteral("ChatHeaderData.qml"));
        QGuiApplication application(argc, argv);
        application.setQuitOnLastWindowClosed(false);
        QCoreApplication::setOrganizationName(QStringLiteral("GXDE-Test"));
        QCoreApplication::setApplicationName(QStringLiteral("parity-header-stock"));
        Input input;
        prove(qmlPath, input);
        return 0;
    } catch (...) {
        // Only a fixed stage token crosses the pipe on failure, never Qt/native diagnostics.
        std::fprintf(stderr, "GXDE_HEADER_QT_FAILED %s\n", stage);
        return 1;
    }
}
