// Read-only real-Host actor. Launched only by test/parity-management-stock-host.mjs.
// Private launch URL and native IDs arrive on stdin, never argv or an evidence file.
#include "engine/ChatEngine.h"
#include "engine/DshManagement.h"
#include "net/DshTransport.h"

#include <QCoreApplication>
#include <QDir>
#include <QEventLoop>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTimer>
#include <QUrlQuery>
#include <cstdio>
#include <utility>

namespace {
void require(bool condition, const char *check)
{
    if (!condition) throw check;
}

template<typename Sender, typename Signal, typename Predicate>
bool until(Sender *sender, Signal signal, Predicate predicate)
{
    if (predicate()) return true;
    QEventLoop loop;
    QTimer deadline;
    deadline.setSingleShot(true);
    QObject::connect(sender, signal, &loop, [&] { if (predicate()) loop.quit(); });
    QObject::connect(&deadline, &QTimer::timeout, &loop, &QEventLoop::quit);
    deadline.start(4000);
    loop.exec();
    return predicate();
}

QJsonObject rpc(DshTransport &transport, const QString &method, const QString &sessionId)
{
    QEventLoop loop;
    QTimer deadline;
    deadline.setSingleShot(true);
    bool received = false;
    QJsonValue value;
    QString error;
    QObject::connect(&deadline, &QTimer::timeout, &loop, &QEventLoop::quit);
    transport.rpc(method, {{"request", QJsonObject{{"sessionId", sessionId}}}}, &loop,
        [&](QJsonValue result, QString failure) {
            received = true;
            value = std::move(result);
            error = std::move(failure);
            loop.quit();
        });
    deadline.start(4000);
    if (!received) loop.exec();
    require(received && error.isEmpty() && value.isObject(), "native-rpc");
    return value.toObject();
}

struct Scope {
    QString sessionId, workspaceId, cwd, preset;
};

Scope scope(const QJsonObject &input, const QString &home)
{
    Scope result{input.value("sessionId").toString(), input.value("workspaceId").toString(),
                 input.value("cwd").toString(), input.value("preset").toString()};
    require(!result.sessionId.isEmpty() && !result.workspaceId.isEmpty()
            && !result.preset.isEmpty() && result.cwd.startsWith(home + "/workspace/")
            && QDir::cleanPath(result.cwd) == result.cwd, "bootstrap-scope");
    return result;
}

QJsonObject state(const DshManagement &management, const QString &phase)
{
    return {{"phase", phase}, {"scopeRevision", qint64(management.scopeRevision())},
            {"skillsState", management.skillsState()}, {"skillsAvailable", management.skillsAvailable()},
            {"busy", management.busy()}, {"memoryAvailable", management.memoryAvailable()},
            {"skillsWritable", management.skillsWritable()},
            {"visibleRows", QJsonArray::fromVariantList(management.skills())}};
}

QJsonObject run(const QJsonObject &bootstrap)
{
    const auto home = qEnvironmentVariable("HOME");
    require(!home.isEmpty() && QDir::currentPath() == home
            && qEnvironmentVariable("DSH_HOME") == home + "/dsh"
            && qEnvironmentVariable("DSH_AGENTS_HOME") == home + "/agents", "isolated-home");
    const QUrl launchUrl(bootstrap.value("url").toString(), QUrl::StrictMode);
    const QUrlQuery query(launchUrl);
    require(launchUrl.isValid() && launchUrl.scheme() == "http" && launchUrl.host() == "127.0.0.1"
            && launchUrl.port() > 0 && launchUrl.path() == "/" && launchUrl.userInfo().isEmpty()
            && !launchUrl.hasFragment() && query.queryItems().size() == 1
            && !query.queryItemValue("token").isEmpty(), "private-loopback");
    const auto a = scope(bootstrap.value("A").toObject(), home);
    const auto b = scope(bootstrap.value("B").toObject(), home);
    require(a.sessionId != b.sessionId && a.workspaceId != b.workspaceId && a.cwd != b.cwd,
            "distinct-native-scopes");

    DshTransport transport;
    DshTransport unconnectedTarget;
    ChatEngine chat(&transport);
    DshManagement management;
    management.setTransport(&transport);
    QObject::connect(&chat, &ChatEngine::selectedSessionChanged, &management,
                     [&] { management.setSession(chat.selectedSession()); });
    quint64 lastRevision = management.scopeRevision();
    bool monotonic = true;
    QObject::connect(&management, &DshManagement::changed, &management, [&] {
        const auto revision = management.scopeRevision();
        monotonic = monotonic && revision >= lastRevision;
        lastRevision = revision;
    });
    QJsonArray reads, clears;
    const auto cleared = [&](const QString &phase, quint64 previous) {
        require(management.scopeRevision() > previous && management.skills().isEmpty()
                && !management.skillsAvailable() && !management.busy()
                && management.skillsState() == "unknown", "scope-not-cleared");
        clears.append(state(management, phase));
    };
    const auto authenticate = [&] {
        transport.login(launchUrl);
        require(until(&transport, &DshTransport::authenticatedChanged,
                      [&] { return transport.authenticated(); }), "loopback-login");
        require(until(&chat, &ChatEngine::sessionInventoryReady, [&] {
            return chat.connected() && chat.hasVerifiedSession(a.sessionId) && chat.hasVerifiedSession(b.sessionId);
        }), "native-inventory");
        // Do not depend on which inventory row ChatEngine initially selects.
        chat.selectSession({});
    };
    const auto select = [&](const Scope &selected, const QString &phase) {
        const auto previous = management.scopeRevision();
        chat.selectSession(selected.sessionId);
        require(chat.selectedSessionId() == selected.sessionId
                && management.session() == chat.selectedSession(), "selected-session-binding");
        cleared(phase + "-select", previous);
        auto *session = chat.selectedSession();
        require(session && until(session, &ChatSession::changed, [&] {
            return session->ready() && session->workspaceId() == selected.workspaceId
                && session->cwd() == selected.cwd && session->agentPreset() == selected.preset;
        }), "projection-ready");
        require(until(&management, &DshManagement::changed, [&] {
            const auto current = management.skillsState();
            return current == "ready" || current == "error" || current == "unsupported";
        }), "catalog-ready");
        require(management.skillsState() == "ready" && management.skillsAvailable()
                && !management.busy() && management.error().isEmpty(), "catalog-not-ready");
        require(!management.memoryAvailable() && !management.skillsWritable(), "unsupported-writes-exposed");
        const auto revision = management.scopeRevision();
        const auto raw = rpc(transport, QStringLiteral("skills/list"), selected.sessionId);
        const auto projection = rpc(transport, QStringLiteral("session/projections"), selected.sessionId);
        require(projection.value("kind") == "sequenced"
                && projection.value("values").toObject().value("agentPreset") == selected.preset,
                "native-projection-mismatch");
        const auto cwd = projection.value("values").toObject().value("workingDirectory");
        require(cwd.isUndefined() || cwd == session->cwd(), "native-cwd-mismatch");
        require(management.scopeRevision() == revision && management.session() == session
                && session->ready(), "catalog-scope-changed");
        require(raw.value("skills").isArray(), "catalog-shape");
        const auto nativeRows = raw.value("skills").toArray();
        auto visibleRows = QJsonArray::fromVariantList(management.skills());
        require(visibleRows.size() == nativeRows.size(), "catalog-row-mismatch");
        for (qsizetype index = 0; index < visibleRows.size(); ++index) {
            auto row = visibleRows.at(index).toObject();
            require(row.take("id") == row.value("name") && row == nativeRows.at(index).toObject(),
                    "catalog-value-mismatch");
        }
        auto receipt = state(management, phase);
        receipt.insert("sessionReady", session->ready());
        receipt.insert("nativeCatalog", raw); // Preserve native data, not a boolean catalog echo.
        receipt.insert("nativeProjection", QJsonObject{{"kind", projection.value("kind")},
            {"asOfSeq", projection.value("asOfSeq")}, {"agentPreset", session->agentPreset()}});
        reads.append(receipt);
        return revision;
    };

    authenticate();
    management.open();
    const auto first = select(a, QStringLiteral("A"));
    const auto second = select(b, QStringLiteral("B"));
    const auto returned = select(a, QStringLiteral("A-return"));
    require(first < second && second < returned, "scope-reused");

    auto previous = management.scopeRevision();
    chat.selectSession({});
    cleared(QStringLiteral("no-selected-session"), previous);
    require(!management.session(), "deselection-target");
    select(a, QStringLiteral("A-after-deselect"));

    previous = management.scopeRevision();
    transport.logout();
    cleared(QStringLiteral("logout"), previous);
    require(!transport.authenticated() && !management.session() && !chat.selectedSession(), "logout-target");
    authenticate();
    select(a, QStringLiteral("A-after-login"));

    // A real controller binding replacement must clear even before the new target authenticates.
    // This proves target retirement, not connectivity to a second host authority.
    previous = management.scopeRevision();
    management.setTransport(&unconnectedTarget);
    cleared(QStringLiteral("unconnected-transport-switch"), previous);
    require(management.transport() == &unconnectedTarget && !unconnectedTarget.authenticated(), "transport-target");
    require(monotonic, "scope-decreased");
    management.close();
    transport.logout();
    return {{"reads", reads}, {"clears", clears}, {"scopeRevisionMonotonic", monotonic}};
}
}

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    QCoreApplication::setApplicationName(QStringLiteral("gxde-parity-management"));
    // Diagnostics remain private even if a native dependency logs during a failed read.
    qInstallMessageHandler([](QtMsgType, const QMessageLogContext &, const QString &) {});
    try {
        QFile input;
        require(input.open(stdin, QIODevice::ReadOnly), "bootstrap-input");
        auto bytes = input.read(64 * 1024 + 1);
        require(bytes.size() <= 64 * 1024, "bootstrap-size");
        QJsonParseError error;
        const auto document = QJsonDocument::fromJson(bytes, &error);
        bytes.fill('\0');
        require(error.error == QJsonParseError::NoError && document.isObject(), "bootstrap-json");
        const auto report = QJsonDocument(run(document.object())).toJson(QJsonDocument::Compact);
        std::fputs("GXDE_MANAGEMENT_QT_PROOF ", stdout);
        std::fwrite(report.constData(), 1, size_t(report.size()), stdout);
        std::fputc('\n', stdout);
        return 0;
    } catch (const char *check) {
        std::fprintf(stderr, "GXDE_CONTEXT_CHECK_FAILED management-qt-%s\n", check);
    } catch (...) {
        std::fputs("GXDE_CONTEXT_CHECK_FAILED management-qt-unexpected\n", stderr);
    }
    return 1;
}
