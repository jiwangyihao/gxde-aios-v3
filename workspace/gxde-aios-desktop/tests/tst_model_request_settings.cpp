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
    const QString ns = QStringLiteral("local-adapter"), provider = QStringLiteral("test-route"), otherProvider = QStringLiteral("zz-route");
    QJsonArray models{QJsonObject{{"id","paper"},{"maxTokens",41}}, QJsonObject{{"id","spare"},{"maxTokens",29}}};
    QJsonArray otherModels;
    QJsonArray directory{QJsonObject{{"provider",provider},{"settingsNs",ns},
        {"declared",true},{"settingsPath",QJsonArray{"providers",provider}}}};
    QJsonObject lastMutation;
    int revision = 3, writes = 0;
    bool raceOnWrite = false, writable = true, failAfterCommit = false;
    std::function<void(QJsonObject &)> alterReceipt;

    QJsonObject section() const {
        QJsonObject profiles{{provider,QJsonObject{{"models",models}}}};
        if (!otherModels.isEmpty()) profiles.insert(otherProvider,QJsonObject{{"models",otherModels}});
        return {{"ns",ns}, {"schema",modelForm()}, {"applies","live"}, {"revision",revision},
                {"value",QJsonObject{{"providers",profiles}}}};
    }
    void addOtherProvider() {
        otherModels = QJsonArray{QJsonObject{{"id","spare"},{"maxTokens",83}}};
        directory.append(QJsonObject{{"provider",otherProvider},{"settingsNs",ns},
            {"declared",true},{"settingsPath",QJsonArray{"providers",otherProvider}}});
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
                value = directory;
            } else if (method == "settings/describe") {
                value = QJsonObject{{"writable",writable},{"namespaces",QJsonArray{section()}}};
            } else if (method == "settings/mutate") {
                ++writes;
                lastMutation = args;
                if (raceOnWrite) { externalEdit(); raceOnWrite = false; }
                const auto ops = args.value("ops").toArray();
                const auto op = ops.isEmpty() ? QJsonObject{} : ops.first().toObject();
                const auto path = op.value("path").toArray();
                const auto requestedProvider = path.at(1).toString();
                auto &rows = requestedProvider == otherProvider ? otherModels : models;
                bool ok = false;
                const int row = path.at(3).toString().toInt(&ok);
                if (args.value("expectedRevision").toInt(-1) != revision) refusal = "settings/conflict";
                else if (!writable || args.value("ns").toString() != ns || ops.size() != 1 || op.value("op") != "set" || !ok
                    || (requestedProvider != provider && requestedProvider != otherProvider)
                    || row < 0 || row >= rows.size() || path != QJsonArray{"providers",requestedProvider,"models",QString::number(row),"maxTokens"})
                    refusal = "settings/rejected";
                else {
                    auto current = rows.at(row).toObject(); current.insert("maxTokens",op.value("value"));
                    rows[row] = current; ++revision;
                    auto receipt = section();
                    if (alterReceipt) alterReceipt(receipt);
                    value = receipt;
                    if (failAfterCommit) return {503, "unavailable", {}};
                }
            } else refusal = "unknown-method";
            const QJsonObject result = refusal.isEmpty() ? QJsonObject{{"ok",true},{"value",value}}
                : QJsonObject{{"ok",false},{"error",QJsonObject{{"code",refusal},{"message","request refused"}}}};
            return {200,QJsonDocument(QJsonObject{{"type","server-response"},{"rpcId",env.value("rpcId")},
                {"result",result}}).toJson(QJsonDocument::Compact),{}};
        };
    }
};

int targetIndex(const ModelRequestSettings &page, const QString &provider, const QString &model) {
    const auto targets = page.targets();
    for (qsizetype index = 0; index < targets.size(); ++index) {
        const auto target = targets.at(index).toMap();
        if (target.value("provider").toString() == provider && target.value("model").toString() == model) return int(index);
    }
    return -1;
}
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
    void unconfirmedSaveRequiresReread() {
        SettingsPeer host; QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        host.failAfterCommit = true;
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 1);
        QCOMPARE(host.models.first().toObject().value("maxTokens").toInt(), 73);
        QCOMPARE(host.models.last().toObject().value("maxTokens").toInt(), 29);
        QCOMPARE(page.cap(), QStringLiteral("41"));
        QVERIFY(!page.writable());
        QVERIFY(page.statusText().contains(QStringLiteral("未确认")));
        QVERIFY(page.statusText().contains(QStringLiteral("重新读取")));
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "73");
        QCOMPARE(host.writes, 1);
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
    void selectedIdentitySurvivesReorder() {
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        const auto oldIndex = targetIndex(page,host.provider,QStringLiteral("spare"));
        QVERIFY(oldIndex >= 0);
        page.select(oldIndex); QTRY_VERIFY(!page.busy() && page.cap() == "29");
        QCOMPARE(host.writes,0);

        host.models = QJsonArray{host.models.last(), QJsonObject{{"id","ahead"},{"maxTokens",17}}, host.models.first()};
        host.directory = QJsonArray{host.directory.last(),host.directory.first()};
        ++host.revision;
        page.open(); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.selectedIndex(),targetIndex(page,host.provider,QStringLiteral("spare")));
        QVERIFY(page.selectedIndex() != oldIndex);
        QCOMPARE(page.cap(),QStringLiteral("29")); QVERIFY(page.writable());
        QCOMPARE(host.writes,0);

        const int revision = host.revision;
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(page.cap(),QStringLiteral("73"));
        QCOMPARE(host.lastMutation.value("ns").toString(),host.ns);
        QCOMPARE(host.lastMutation.value("expectedRevision").toInt(),revision);
        QCOMPARE(host.lastMutation.value("ops").toArray(),
                 (QJsonArray{QJsonObject{{"op","set"},{"path",QJsonArray{"providers",host.provider,"models","0","maxTokens"}},{"value",73}}}));
        QCOMPARE(host.models,(QJsonArray{QJsonObject{{"id","spare"},{"maxTokens",73}},
            QJsonObject{{"id","ahead"},{"maxTokens",17}}, QJsonObject{{"id","paper"},{"maxTokens",41}}}));
        QCOMPARE(host.otherModels,(QJsonArray{QJsonObject{{"id","spare"},{"maxTokens",83}}}));
    }
    void missingTargetNeverFallsBack_data() {
        QTest::addColumn<QString>("change");
        QTest::addColumn<bool>("pending");
        for (const auto change : {"model-removed", "provider-removed", "provider-unavailable", "empty-snapshot"}) {
            for (const bool pending : {false,true}) {
                QTest::newRow((QByteArray(change) + (pending ? "-pending" : "-selected")).constData())
                    << QString::fromLatin1(change) << pending;
            }
        }
    }
    void missingTargetNeverFallsBack() {
        QFETCH(QString,change);
        QFETCH(bool,pending);
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        const auto index = targetIndex(page,host.provider,QStringLiteral("spare"));
        QVERIFY(index >= 0);
        page.select(index);
        QVERIFY(page.busy());
        if (!pending) { QTRY_VERIFY(!page.busy() && page.cap() == "29"); }
        // In the pending case, change the real reply before select()'s fresh read completes.
        if (change == "model-removed") host.models.removeAt(1);
        else if (change == "provider-removed") host.directory.removeAt(0);
        else if (change == "provider-unavailable") {
            auto owner = host.directory.first().toObject();
            owner.insert("error","provider-unavailable");
            host.directory[0] = owner;
        } else {
            host.models = {};
            host.otherModels = {};
        }
        ++host.revision;
        if (!pending) page.open();
        QTRY_VERIFY(!page.busy());
        if (change == "empty-snapshot") {
            QCOMPARE(page.selectedIndex(),-1); QVERIFY(!page.writable());
            page.save("73"); QTRY_VERIFY(!page.busy());
            QCOMPARE(host.writes,0);
            // A later snapshot containing only another provider must not forget the lost identity.
            host.otherModels = QJsonArray{QJsonObject{{"id","spare"},{"maxTokens",83}}};
            ++host.revision;
            page.open(); QTRY_VERIFY(!page.busy());
        }
        const auto unchanged = host.section();
        for (int reload = 0; reload < 2; ++reload) {
            if (reload) { page.open(); QTRY_VERIFY(!page.busy()); }
            QCOMPARE(host.writes,0); // Neither snapshot adoption nor a repeated read is a write.
            page.save("73"); QTRY_VERIFY(!page.busy());
            QCOMPARE(host.writes,0); // The old input must not be saved into a fallback target.
            QCOMPARE(host.section(),unchanged);
            QCOMPARE(page.selectedIndex(),-1); QVERIFY(!page.writable()); QVERIFY(page.cap().isEmpty());
        }

        const auto otherIndex = targetIndex(page,host.otherProvider,QStringLiteral("spare"));
        QVERIFY(otherIndex >= 0);
        page.select(otherIndex); QTRY_VERIFY(!page.busy() && page.writable() && page.cap() == "83");
        QCOMPARE(host.writes,0);
        const auto untouchedModels = host.models;
        const int revision = host.revision;
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(page.cap(),QStringLiteral("73"));
        QCOMPARE(host.lastMutation.value("ns").toString(),host.ns);
        QCOMPARE(host.lastMutation.value("expectedRevision").toInt(),revision);
        QCOMPARE(host.lastMutation.value("ops").toArray(),
                 (QJsonArray{QJsonObject{{"op","set"},{"path",QJsonArray{"providers",host.otherProvider,"models","0","maxTokens"}},{"value",73}}}));
        QCOMPARE(host.otherModels,(QJsonArray{QJsonObject{{"id","spare"},{"maxTokens",73}}}));
        QCOMPARE(host.models,untouchedModels);
    }
    void unwritableSnapshotKeepsIdentity_data() {
        QTest::addColumn<bool>("readOnly");
        QTest::addColumn<bool>("refresh");
        QTest::newRow("read-only-refresh") << true << true;
        QTest::newRow("read-only-save-preflight") << true << false;
        QTest::newRow("invalid-cap-refresh") << false << true;
        QTest::newRow("invalid-cap-save-preflight") << false << false;
    }
    void unwritableSnapshotKeepsIdentity() {
        QFETCH(bool,readOnly);
        QFETCH(bool,refresh);
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        const auto index = targetIndex(page,host.provider,QStringLiteral("spare"));
        QVERIFY(index >= 0);
        page.select(index); QTRY_VERIFY(!page.busy() && page.cap() == "29");
        const auto validModels = host.models;
        if (readOnly) host.writable = false;
        else {
            host.models[1] = QJsonObject{{"id","spare"},{"maxTokens",0}};
            ++host.revision;
        }
        if (refresh) { page.open(); QTRY_VERIFY(!page.busy()); }
        QCOMPARE(host.writes,0);
        const auto unchanged = host.section();
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,0); QVERIFY(!page.writable());
        QVERIFY(page.selectedIndex() >= 0);
        QCOMPARE(page.selectedIndex(),targetIndex(page,host.provider,QStringLiteral("spare")));
        page.save("74"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,0); QCOMPARE(host.section(),unchanged);

        host.writable = true;
        if (!readOnly) { host.models = validModels; ++host.revision; }
        const auto otherIndex = targetIndex(page,host.otherProvider,QStringLiteral("spare"));
        QVERIFY(otherIndex >= 0);
        page.select(otherIndex); QTRY_VERIFY(!page.busy() && page.writable() && page.cap() == "83");
        QCOMPARE(host.writes,0);
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(page.cap(),QStringLiteral("73"));
        QCOMPARE(host.lastMutation.value("ops").toArray(),
                 (QJsonArray{QJsonObject{{"op","set"},{"path",QJsonArray{"providers",host.otherProvider,"models","0","maxTokens"}},{"value",73}}}));
        QCOMPARE(host.otherModels,(QJsonArray{QJsonObject{{"id","spare"},{"maxTokens",73}}}));
        QCOMPARE(host.models,validModels);
    }
    void retainedIdentityFollowsHostOwnership() {
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable() && page.cap() == "41");
        const auto index = targetIndex(page,host.provider,QStringLiteral("spare"));
        QVERIFY(index >= 0);
        page.select(index); QTRY_VERIFY(!page.busy() && page.cap() == "29");

        const auto availableDirectory = host.directory;
        page.close();
        QVERIFY(page.targets().isEmpty()); QVERIFY(page.cap().isEmpty()); QVERIFY(!page.writable());
        host.directory.removeAt(0);
        ++host.revision;
        page.open(); QTRY_VERIFY(!page.busy());
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,0); QCOMPARE(page.selectedIndex(),-1); QVERIFY(!page.writable());

        // Closing an editor is not a host change: a returning target still owns its selection.
        page.close();
        host.directory = availableDirectory;
        ++host.revision;
        page.open(); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.selectedIndex(),targetIndex(page,host.provider,QStringLiteral("spare")));
        QCOMPARE(page.cap(),QStringLiteral("29")); QVERIFY(page.writable());
        QCOMPARE(host.writes,0);

        // Closing during a fresh selection read also retains only that explicit identity.
        const auto otherIndex = targetIndex(page,host.otherProvider,QStringLiteral("spare"));
        QVERIFY(otherIndex >= 0);
        page.select(otherIndex); QVERIFY(page.busy());
        page.close();
        QVERIFY(page.targets().isEmpty()); QVERIFY(!page.writable());
        page.open(); QTRY_VERIFY(!page.busy() && page.writable() && page.cap() == "83");
        QCOMPARE(page.selectedIndex(),targetIndex(page,host.otherProvider,QStringLiteral("spare")));
        QCOMPARE(host.writes,0);

        // A real connection boundary clears the old host's retained target, even while closed.
        page.close();
        transport.logout();
        SettingsPeer nextHost; QVERIFY(nextHost.listen(QHostAddress::LocalHost));
        transport.login(nextHost.launch()); QTRY_VERIFY(transport.authenticated());
        QVERIFY(page.targets().isEmpty()); QVERIFY(!page.writable());
        page.open(); QTRY_VERIFY(!page.busy() && page.writable() && page.cap() == "41");
        QCOMPARE(page.selectedIndex(),targetIndex(page,nextHost.provider,QStringLiteral("paper")));
        QCOMPARE(host.writes,0); QCOMPARE(nextHost.writes,0);
    }
};
QTEST_GUILESS_MAIN(ModelSettingsTest)
#include "tst_model_request_settings.moc"
