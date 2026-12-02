// Optional integration test against the installed, unmodified DSH and remote
// plugin. Uses a private home, no provider credentials, no prompt or cloud pairing.
#include "engine/ChatEngine.h"
#include "net/DshTransport.h"
#include "remote/RemoteController.h"
#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QProcess>
#include <QRegularExpression>
#include <QFileInfo>
#include <QTemporaryDir>
#include <QTest>

class LiveTest : public QObject {
    Q_OBJECT
private slots:
    void loggedInHostAndRemote() {
        QTemporaryDir tmp; QVERIFY(tmp.isValid());
        const auto node = qEnvironmentVariable("GXDE_TEST_DSH_NODE");
        const auto entry = qEnvironmentVariable("GXDE_TEST_DSH_ENTRY");
        const auto remoteEntry = qEnvironmentVariable("GXDE_TEST_REMOTE_ENTRY");
        QProcessEnvironment env;
        env.insert("HOME",tmp.path()); env.insert("USERPROFILE",tmp.path()); env.insert("DSH_HOME",tmp.filePath("host"));
        env.insert("PATH",QFileInfo(node).absolutePath()+QDir::listSeparator()+qEnvironmentVariable("PATH"));
        env.insert("XDG_CONFIG_HOME",tmp.filePath("config")); env.insert("XDG_DATA_HOME",tmp.filePath("data"));
        if (qEnvironmentVariableIsSet("SystemRoot")) env.insert("SystemRoot",qEnvironmentVariable("SystemRoot"));
        env.insert("DSH_TELEMETRY_DISABLED","1");
        // Cordis accepts a JSON patch list (YAML superset). Use the installed module's absolute entry,
        // no mutation of the shared installation or any user's DSH profile.
        QFile patch(tmp.filePath("remote.patch.yml")); QVERIFY(patch.open(QIODevice::WriteOnly));
        const QJsonObject config{{"enabled",true},{"role","host"},{"serverUrl","http://127.0.0.1:9"},{"codex",QJsonObject{{"enabled",false}}}};
        patch.write(QJsonDocument(QJsonArray{QJsonObject{{"insert",QJsonArray{QJsonObject{{"id","ds-harness-remote"},{"name",remoteEntry},{"inject",QJsonArray{"webServer"}},{"config",config}}}}}}).toJson());
        patch.close();
        QProcess server; server.setProcessEnvironment(env); server.setWorkingDirectory(tmp.path()); server.setProcessChannelMode(QProcess::MergedChannels);
        QByteArray output; QUrl launch;
        auto takeLog=[&] {
            output += server.readAllStandardOutput();
            static const QRegularExpression link(QStringLiteral(R"(http://127\.0\.0\.1:[0-9]+/\?token=[A-Za-z0-9_-]+)"));
            const auto m=link.match(QString::fromUtf8(output)); if (m.hasMatch()) launch=QUrl(m.captured());
            if (output.size()>128*1024) output=output.right(64*1024);
        };
        connect(&server,&QProcess::readyReadStandardOutput,this,takeLog);
        server.start(node,{entry,"web","--patch",patch.fileName(),"--host","127.0.0.1","--port","0","--no-open"});
        QVERIFY(server.waitForStarted());
        struct Stop { QProcess &p; ~Stop(){ if(p.state()!=QProcess::NotRunning){p.terminate(); if(!p.waitForFinished(1500)){p.kill();p.waitForFinished();}} } } stop{server};
        QTRY_VERIFY_WITH_TIMEOUT(!launch.isEmpty() || server.state()==QProcess::NotRunning,20000);
        if (launch.isEmpty()) { const auto safe=QString::fromUtf8(output).replace(QRegularExpression("token=[^\\s]*"),"token=<redacted>"); QFAIL(qPrintable(safe.right(4000))); }
        DshTransport client; ChatEngine engine(&client); RemoteController remote(&client); remote.start(); client.login(launch);
        QTRY_VERIFY2_WITH_TIMEOUT(client.authenticated(),qPrintable(client.statusText()),5000);
        QTRY_VERIFY2_WITH_TIMEOUT(engine.connected(),qPrintable(engine.connectionState()+": "+engine.error()),6000);
        QTRY_VERIFY2_WITH_TIMEOUT(remote.available(),qPrintable(remote.errorText()),6000);
        QVERIFY(!remote.online()); // A clean, unpaired host must not invent peers.
        const auto dirA=tmp.filePath("workspace-A"), dirB=tmp.filePath("workspace-B");
        QVERIFY(QDir().mkpath(dirA)); QVERIFY(QDir().mkpath(dirB));
        engine.createWorkspace(dirA); engine.createWorkspace(dirB);
        auto workspaceId=[&](const QString &path) {
            for(const auto &w:engine.workspaces()) if(w.toMap().value("path").toString()==path) return w.toMap().value("workspaceId").toString();
            return QString{};
        };
        QTRY_VERIFY2_WITH_TIMEOUT(!workspaceId(dirA).isEmpty() && !workspaceId(dirB).isEmpty(),qPrintable(engine.error()),6000);
        engine.createSession(workspaceId(dirA)); QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(),8000);
        auto *first=engine.selectedSession(); const auto firstId=first->sessionId(); QVERIFY(!firstId.isEmpty());
        engine.createSession(workspaceId(dirB)); QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()!=first && engine.selectedSession()->ready(),8000);
        auto *second=engine.selectedSession(); QVERIFY(second->sessionId()!=firstId); QVERIFY(first->ready());
        QTRY_COMPARE(first->workspaceId(),workspaceId(dirA)); QTRY_COMPARE(second->workspaceId(),workspaceId(dirB));
        int acknowledged=0; QStringList errors;
        auto rename=[&](const QString &id,const QString &title){
            client.rpc("session/rename",{{"request",QJsonObject{{"sessionId",id},{"title",title}}}},this,
                [&](QJsonValue,QString err){++acknowledged; if(!err.isEmpty()) errors << err;});
        };
        rename(firstId,"W4 live A"); rename(second->sessionId(),"W4 live B");
        QTRY_COMPARE(acknowledged,2); QVERIFY2(errors.isEmpty(),qPrintable(errors.join(';')));
        QTRY_COMPARE_WITH_TIMEOUT(first->title(),QStringLiteral("W4 live A"),5000);
        QTRY_COMPARE_WITH_TIMEOUT(second->title(),QStringLiteral("W4 live B"),5000);
        QCOMPARE(engine.selectedSession(),second);
        engine.selectSession(firstId); QCOMPARE(engine.selectedSession(),first); QVERIFY(second->ready());
        client.logout(); QVERIFY(!engine.connected()); QVERIFY(!remote.available());
    }
};
QTEST_GUILESS_MAIN(LiveTest)
#include "tst_live.moc"
