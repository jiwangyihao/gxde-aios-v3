#pragma once

#include "desk/DeskStore.h"
#include "desk/PortalStagingClient.h"
#include "net/DshTransport.h"
#include <QCryptographicHash>
#include <QDir>
#include <QElapsedTimer>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QSignalSpy>
#include <QTest>
#include <QUuid>
#include <memory>
#include <optional>

// Only for consumer tests: operations and cold restores go through the real installed
// Portal plugin, DSH web server, cookie exchange and Qt transport, never a local substitute.
namespace PortalTest {
inline bool idle(DeskStore &store) {
    return QTest::qWaitFor([&] { return !store.portalBusy(); }, 6000);
}
inline bool prepare(DeskStore &store, const QString &id) {
    auto result = std::make_shared<std::optional<bool>>();
    if (!store.prepareItem(id, [result](bool ok) { *result = ok; })) return false;
    return QTest::qWaitFor([&] { return result->has_value(); }, 6000) && **result;
}
inline QStringList stage(DeskStore &store, const QVariantList &items) {
    if (!idle(store)) return {};
    const QString token = QUuid::createUuid().toString(QUuid::WithoutBraces);
    QSignalSpy accepted(&store, &DeskStore::attachmentsStaged), denied(&store, &DeskStore::attachmentsStageFailed);
    if (!store.addAttachments(items, token)) return {};
    if (!QTest::qWaitFor([&] { return !accepted.isEmpty() || !denied.isEmpty(); }, 6000) || accepted.size() != 1) return {};
    const auto event = accepted.constFirst();
    if (event.at(1).toString() != token) return {};
    const auto ids = event.first().toStringList();
    for (const auto &id : ids) prepare(store, id);
    return ids;
}
struct Host {
    QProcess process;
    QString home, runtime, node, script;
    QUrl url;
    static QString runtimeDirectory() {
        const auto explicitRuntime = qEnvironmentVariable("GXDE_PORTAL_TEST_RUNTIME");
        return explicitRuntime.isEmpty() ? QDir(QFileInfo(QString::fromUtf8(__FILE__)).absolutePath()).absoluteFilePath("../../gxde-aios-plugins") : explicitRuntime;
    }
    QProcessEnvironment environment() const {
        QProcessEnvironment env;
        env.insert("PATH", QFileInfo(node).absolutePath() + QDir::listSeparator() + qEnvironmentVariable("PATH"));
#ifdef Q_OS_WIN
        env.insert("SystemRoot", qEnvironmentVariable("SystemRoot"));
#endif
        env.insert("HOME", home); env.insert("USERPROFILE", home);
        env.insert("DSH_HOME", home + "/dsh"); env.insert("DSH_AGENTS_HOME", home + "/agents");
        env.insert("OTEL_SDK_DISABLED", "true"); env.insert("CI", "true");
        return env;
    }
    explicit Host(const QString &dir) {
        home = QDir::cleanPath(QDir(dir).absoluteFilePath(".qt-portal-test"));
        if (!QDir().mkpath(home) || !QFile::setPermissions(home, QFileDevice::ReadOwner | QFileDevice::WriteOwner | QFileDevice::ExeOwner))
            qFatal("Could not create private Qt Portal regression host directory");
        home = QFileInfo(home).canonicalFilePath(); runtime = QDir::cleanPath(runtimeDirectory());
        node = QDir(runtime).filePath("node_modules/node/bin/node");
#ifdef Q_OS_WIN
        if (QFileInfo::exists(node + ".exe")) node += ".exe";
#endif
        script = QDir(runtime).filePath("packages/portal/test/qt-staging-client-host.mjs");
        if (qEnvironmentVariable("GXDE_PORTAL_TEST_PARENT_HOME") == home) {
            url = QUrl(qEnvironmentVariable("GXDE_PORTAL_TEST_PARENT_URL"));
        } else {
            process.setWorkingDirectory(home); process.setProcessEnvironment(environment());
            process.start(node, {script});
            if (!process.waitForStarted(6000)) qFatal("Cannot start pinned Node for the Portal regression host");
            QElapsedTimer timer; timer.start();
            while (timer.elapsed() < 12000 && url.isEmpty()) {
                if (!process.canReadLine() && !process.waitForReadyRead(qMax(1, int(12000 - timer.elapsed())))) break;
                while (process.canReadLine()) {
                    QByteArray line = process.readLine().trimmed();
                    if (line.startsWith("PORTAL_TEST_READY ")) {
                        url = QUrl(QJsonDocument::fromJson(line.mid(17)).object().value("url").toString());
                        break;
                    }
                }
            }
        }
        if (!url.isValid() || url.scheme() != "http" || url.host() != "127.0.0.1" || url.port() <= 0 || !url.hasQuery())
            qFatal("Real Qt Portal service did not supply a private loopback launch URL; build plugin dependencies first");
    }
    ~Host() {
        if (process.state() != QProcess::NotRunning) {
            process.closeWriteChannel();
            if (!process.waitForFinished(6000)) { process.kill(); process.waitForFinished(); }
        }
    }
    void attachEnvironment(QProcessEnvironment &env) const {
        env.insert("GXDE_PORTAL_TEST_PARENT_HOME", home);
        env.insert("GXDE_PORTAL_TEST_PARENT_URL", url.toString(QUrl::FullyEncoded));
    }
    bool competingWriterRefused() const {
        QProcess other; other.setWorkingDirectory(home); other.setProcessEnvironment(environment());
        other.start(node, {script, "--expect-busy"});
        other.closeWriteChannel();
        return other.waitForFinished(8000) && other.exitStatus() == QProcess::NormalExit && other.exitCode() == 0
            && other.readAllStandardOutput().split('\n').contains("PORTAL_TEST_WRITER_BUSY");
    }
    QString storeRoot() const {
        const auto id = QCryptographicHash::hash(QByteArrayLiteral("qt-portal-regression"), QCryptographicHash::Sha256).toHex();
        return home + "/store/hosts/" + QString::fromLatin1(id);
    }
};
inline std::shared_ptr<Host> acquire(const QString &directory) {
    static QHash<QString, std::weak_ptr<Host>> hosts;
    const auto key = QDir(directory).absolutePath();
    if (auto existing = hosts.value(key).lock()) return existing;
    auto next = std::make_shared<Host>(key); hosts.insert(key, next); return next;
}
}

class PortalTestSession {
    std::shared_ptr<PortalTest::Host> host;
    DshTransport transport;
    PortalStagingClient client{transport};
    QPointer<DeskStore> bound;
public:
    explicit PortalTestSession(const QString &directory) : host(PortalTest::acquire(directory)) {}
    ~PortalTestSession() { if (bound) bound->bindPortal(nullptr); }
    void bind(DeskStore &store) {
        bound = &store; store.bindPortal(&client); transport.login(host->url);
        if (!QTest::qWaitFor([&] { return store.portalReady(); }, 6000)) qFatal("Native Portal regression login/read did not complete");
    }
    bool refreshAndWait() {
        if (!bound || !PortalTest::idle(*bound)) return false;
        QSignalSpy snapshot(&client, &PortalStagingClient::snapshotChanged), failed(&client, &PortalStagingClient::operationFailed);
        bound->refreshAvailability();
        return QTest::qWaitFor([&] { return !snapshot.isEmpty() || !failed.isEmpty(); }, 6000)
            && !snapshot.isEmpty() && PortalTest::idle(*bound) && bound->portalReady();
    }
    void attachEnvironment(QProcessEnvironment &env) const { host->attachEnvironment(env); }
    bool competingWriterRefused() const { return host->competingWriterRefused(); }
    QString serviceManifest() const { return host->storeRoot() + "/index.json"; }
    QString serviceBlob(const QString &sha256) const { return host->storeRoot() + "/blobs/" + sha256; }
};

class PortalTestStore : public DeskStore {
    PortalTestSession session;
    bool settled(bool sent) { return sent && PortalTest::idle(*this) && portalReady() && error().isEmpty(); }
public:
    explicit PortalTestStore(const QString &dir) : DeskStore(dir), session(dir) {
        session.bind(*this);
        for (const QVariant &v : items()) PortalTest::prepare(*this, v.toMap().value("id").toString());
    }
    QStringList stageAndWait(const QVariantList &items) { return PortalTest::stage(*this, items); }
    bool pinAndWait(const QString &id, bool pinned) { return settled(setPinned(id, pinned)); }
    bool moveAndWait(const QString &id, int index) { return settled(moveItem(id, index)); }
    bool removeAndWait(const QStringList &ids) { return settled(removeItems(ids)); }
    bool cleanAndWait() { return settled(removeMissing()); }
    bool dragAndWait(const QString &token, DragDelivery result) { return settled(completeDrag(token, result)); }
    bool reorderAndWait(const QString &marker, int index) { return settled(reorderDrop(marker, index)); }
    bool prepareAndWait(const QString &id) { return PortalTest::prepare(*this, id); }
    bool refreshAndWait() { return session.refreshAndWait(); }
    QString serviceManifest() const { return session.serviceManifest(); }
    QString serviceBlob(const QString &sha) const { return session.serviceBlob(sha); }
    void attachEnvironment(QProcessEnvironment &env) const { session.attachEnvironment(env); }
    bool competingWriterRefused() const { return session.competingWriterRefused(); }
};
