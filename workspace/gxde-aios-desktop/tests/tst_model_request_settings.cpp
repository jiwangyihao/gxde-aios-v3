#include "HttpPeer.h"
#include "net/DshTransport.h"
#include "preferences/ModelRequestSettings.h"
#include <QJsonArray>
#include <QJsonDocument>
#include <QTest>

namespace {
// Only public field kinds from the pinned pi-ai form; the real Host and its
// full descriptor are exercised separately by model_request_settings_x11.
QJsonObject modelForm() {
    return QJsonDocument::fromJson(R"({"uid":1,"refs":{
        "1":{"type":"object","dict":{"providers":2}},"2":{"type":"dict","inner":3},
        "3":{"type":"object","dict":{"apiKeyEnv":4,"api":5,"compat":6,"models":7,"modelOverrides":8,"defaultMaxTokens":9,"defaultContextWindow":9}},
        "4":{"type":"string","meta":{"role":"credential-ref"}},"5":{"type":"union"},"6":{"type":"object"},
        "7":{"type":"array","inner":10},"8":{"type":"dict","inner":11},"9":{"type":"number","meta":{"min":1,"step":1}},
        "10":{"type":"object","dict":{"id":12,"maxTokens":9,"contextWindow":9,"reasoningEfforts":5}},
        "11":{"type":"object","dict":{"maxTokens":9,"contextWindow":9}},"12":{"type":"string","meta":{"required":true}}
    }})").object();
}

struct SettingsPeer : HttpPeer {
    const QString ns = QStringLiteral("local-adapter"), provider = QStringLiteral("test-route");
    QJsonArray models{QJsonObject{{"id","paper"},{"maxTokens",41}}, QJsonObject{{"id","spare"},{"maxTokens",29}}};
    int revision = 3, writes = 0;
    bool raceOnWrite = false, writable = true;
    std::function<void(QJsonObject &)> alterReceipt;

    QJsonObject section() const {
        return {{"ns",ns}, {"schema",modelForm()}, {"applies","live"}, {"revision",revision},
                {"value",QJsonObject{{"providers",QJsonObject{{provider,QJsonObject{{"models",models}}}}}}}};
    }
    void externalEdit() {
        models = QJsonArray{models.last(), QJsonObject{{"id","paper"},{"maxTokens",57}}};
        ++revision;
    }
    SettingsPeer() {
        handler = [this](const HttpMessage &msg) -> HttpAnswer {
            if (msg.method == "GET") return login();
            const auto env = QJsonDocument::fromJson(msg.body).object();
            const auto method = env.value("method").toString();
            const auto args = env.value("payload").toObject().value("args").toObject();
            QJsonValue value;
            QString refusal;
            if (method == "llm/listConfigurableProviders") {
                value = QJsonArray{QJsonObject{{"provider",provider},{"settingsNs",ns},
                    {"declared",true},{"settingsPath",QJsonArray{"providers",provider}}}};
            } else if (method == "settings/describe") {
                value = QJsonObject{{"writable",writable},{"namespaces",QJsonArray{section()}}};
            } else if (method == "settings/mutate") {
                ++writes;
                if (raceOnWrite) { externalEdit(); raceOnWrite = false; }
                const auto ops = args.value("ops").toArray();
                const auto op = ops.isEmpty() ? QJsonObject{} : ops.first().toObject();
                const auto path = op.value("path").toArray();
                bool ok = false;
                const int row = path.at(3).toString().toInt(&ok);
                if (args.value("expectedRevision").toInt(-1) != revision) refusal = "settings/conflict";
                else if (!writable || args.value("ns").toString() != ns || ops.size() != 1 || op.value("op") != "set" || !ok
                    || row < 0 || row >= models.size() || path != QJsonArray{"providers",provider,"models",QString::number(row),"maxTokens"})
                    refusal = "settings/rejected";
                else {
                    auto current = models.at(row).toObject(); current.insert("maxTokens",op.value("value"));
                    models[row] = current; ++revision;
                    auto receipt = section();
                    if (alterReceipt) alterReceipt(receipt);
                    value = receipt;
                }
            } else refusal = "unknown-method";
            const QJsonObject result = refusal.isEmpty() ? QJsonObject{{"ok",true},{"value",value}}
                : QJsonObject{{"ok",false},{"error",QJsonObject{{"code",refusal},{"message","request refused"}}}};
            return {200,QJsonDocument(QJsonObject{{"type","server-response"},{"rpcId",env.value("rpcId")},
                {"result",result}}).toJson(QJsonDocument::Compact),{}};
        };
    }
};
}

class ModelSettingsTest : public QObject {
    Q_OBJECT
private slots:
    void concurrentChange_data() {
        QTest::addColumn<bool>("duringWrite");
        QTest::newRow("editor-outdated-before-save") << false;
        QTest::newRow("owner-changes-after-version-read") << true;
    }
    void concurrentChange() {
        QFETCH(bool,duringWrite);
        SettingsPeer host; QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        if (duringWrite) host.raceOnWrite = true; else host.externalEdit();
        page.save("73"); QTRY_VERIFY(!page.busy());
        QVERIFY(!page.writable()); QVERIFY(page.statusText().contains(QStringLiteral("重新读取")));
        QCOMPARE(host.models.at(0).toObject(), (QJsonObject{{"id","spare"},{"maxTokens",29}}));
        QCOMPARE(host.models.at(1).toObject(), (QJsonObject{{"id","paper"},{"maxTokens",57}}));
        QCOMPARE(host.revision,4); QVERIFY(host.writes <= 1);
        if (duringWrite) QCOMPARE(host.writes,1);
        // Only an explicit reread and a new save may use the new row address.
        const int refusedWrites = host.writes;
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "57");
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.cap(),QStringLiteral("73")); QCOMPARE(host.writes,refusedWrites + 1);
        QCOMPARE(host.models.at(0).toObject().value("maxTokens").toInt(),29);
        QCOMPARE(host.models.at(1).toObject().value("maxTokens").toInt(),73);
    }
    void mismatchedReceipt_data() {
        QTest::addColumn<QString>("part");
        for (const auto field : {"namespace", "revision", "model", "cap"})
            QTest::newRow(field) << QString::fromLatin1(field);
    }
    void mismatchedReceipt() {
        QFETCH(QString,part);
        SettingsPeer host; QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        host.alterReceipt = [&](QJsonObject &receipt) {
            if (part == "namespace") receipt.insert("ns", "different-adapter");
            else if (part == "revision") receipt.insert("revision",host.revision - 1);
            else {
                auto rows = host.models;
                auto row = rows.first().toObject();
                if (part == "model") row.insert("id", "other-model"); else row.insert("maxTokens",55);
                rows[0] = row;
                receipt.insert("value",QJsonObject{{"providers",QJsonObject{{host.provider,QJsonObject{{"models",rows}}}}}});
            }
        };
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(host.models.first().toObject().value("maxTokens").toInt(),73);
        QCOMPARE(page.cap(),QStringLiteral("41")); QVERIFY(!page.writable());
        QVERIFY(page.statusText().contains(QStringLiteral("未确认保存")));
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "73");
        QCOMPARE(host.writes,1); // A reread reconciles the ambiguous outcome without resubmitting.
    }
    void invalidLimitsAndLostAuthorityCannotWrite() {
        SettingsPeer host; QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        for (const auto text : {"", "0", "1.5", "-2", "71x", "9007199254740992"}) {
            page.save(QString::fromLatin1(text)); QTRY_VERIFY(!page.busy());
            QCOMPARE(page.cap(),QStringLiteral("41")); QVERIFY(!page.statusText().isEmpty());
        }
        QCOMPARE(host.writes,0);
        page.save("73"); transport.logout();
        QVERIFY(!page.writable()); QVERIFY(page.targets().isEmpty()); QVERIFY(page.cap().isEmpty());
        host.writable = false;
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated() && !page.busy() && page.cap() == "41");
        QVERIFY(!page.writable()); page.save("73");
        QCOMPARE(host.revision,3); QCOMPARE(host.writes,0);
    }
};
QTEST_GUILESS_MAIN(ModelSettingsTest)
#include "tst_model_request_settings.moc"
