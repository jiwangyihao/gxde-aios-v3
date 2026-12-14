#include "HttpPeer.h"
#include "net/DshTransport.h"
#include "preferences/AccountSettings.h"
#include "preferences/ModelRequestSettings.h"
#include <QJsonArray>
#include <QJsonDocument>
#include <QSignalSpy>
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
        "10":{"type":"object","dict":{"id":12,"maxTokens":9,"contextWindow":9,"reasoningEfforts":5,"pricing":13}},
        "11":{"type":"object","dict":{"maxTokens":9,"contextWindow":9}},"12":{"type":"string","meta":{"required":true}},
        "13":{"type":"object","dict":{"origin":17,"currency":14,"revision":14,"source":5,"perTokens":9,"input":16,"output":16,"cachedRead":16,"cachedWrite":16}},
        "14":{"type":"string"},"15":{"type":"number"},"16":{"type":"transform","inner":15},"17":{"type":"transform","inner":14}
    }})").object();
}

struct SettingsPeer : HttpPeer {
    const QString ns = QStringLiteral("local-adapter");
    QString provider = QStringLiteral("test-route"), otherProvider = QStringLiteral("zz-route");
    QJsonArray models{QJsonObject{{"id","paper"},{"maxTokens",41}}, QJsonObject{{"id","spare"},{"maxTokens",29}}};
    QJsonArray otherModels;
    QJsonArray directory{QJsonObject{{"provider",provider},{"settingsNs",ns},
        {"declared",true},{"settingsPath",QJsonArray{"providers",provider}}}};
    QJsonObject overrides, profileFields, base, user;
    QString otherDisplayName;
    bool keyed = false, userIsValue = true, dropEmptyOverride = false;
    QJsonObject lastMutation;
    int revision = 3, writes = 0;
    bool raceOnWrite = false, writable = true, failAfterCommit = false;
    std::function<void(QJsonObject &)> alterReceipt;

    QJsonObject configuration() const {
        auto profile = profileFields;
        if (keyed) profile.insert("modelOverrides",overrides); else profile.insert("models",models);
        QJsonObject profiles{{provider,profile}};
        if (!otherModels.isEmpty()) {
            QJsonObject other{{"models",otherModels}};
            if (!otherDisplayName.isEmpty()) other.insert("displayName",otherDisplayName);
            profiles.insert(otherProvider,other);
        }
        return {{"providers",profiles}};
    }
    QJsonObject section() const {
        const auto value = configuration();
        return {{"ns",ns}, {"schema",modelForm()}, {"applies","live"}, {"revision",revision},
                {"value",value}, {"base",base}, {"user",userIsValue ? value : user}};
    }
    void useKeyedModels() {
        keyed = true;
        for (const auto &value : models) {
            auto row = value.toObject();
            const auto id = row.take("id").toString();
            overrides.insert(id,row);
        }
        models = {};
        auto owner = directory.first().toObject(); owner.insert("declared",false); directory[0] = owner;
    }
    QJsonObject targetRow() const { return keyed ? overrides.value("paper").toObject() : models.first().toObject(); }
    void setTargetRow(const QJsonObject &row) { if (keyed) overrides.insert("paper",row); else models[0] = row; }
    QJsonArray contextPath() const {
        return {"providers",provider,keyed ? "modelOverrides" : "models",keyed ? "paper" : "0","contextWindow"};
    }
    void setReceiptRow(QJsonObject &receipt, const QString &layer, const QJsonObject &row) const {
        auto config = receipt.value(layer).toObject(), profiles = config.value("providers").toObject();
        auto profile = profiles.value(provider).toObject();
        if (keyed) {
            auto rows = profile.value("modelOverrides").toObject(); rows.insert("paper",row); profile.insert("modelOverrides",rows);
        } else {
            auto rows = profile.value("models").toArray();
            if (rows.isEmpty()) rows.append(row); else rows[0] = row;
            profile.insert("models",rows);
        }
        profiles.insert(provider,profile); config.insert("providers",profiles); receipt.insert(layer,config);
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
            } else if (method == "session/modelCatalog") {
                value = QJsonObject{{"groups",QJsonArray{QJsonObject{{"id",provider},{"models",QJsonArray{
                    QJsonObject{{"id","paper"},{"contextWindow",1000000}}, QJsonObject{{"id","spare"},{"contextWindow",96000}}}}}}}};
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
                const bool keyedPath = keyed && requestedProvider == provider;
                auto &rows = requestedProvider == otherProvider ? otherModels : models;
                bool ok = false;
                const int index = path.at(3).toString().toInt(&ok);
                const auto field = path.at(4).toString();
                const bool unset = op.value("op") == "unset";
                if (args.value("expectedRevision").toInt(-1) != revision) refusal = "settings/conflict";
                else if (!writable || args.value("ns").toString() != ns || ops.size() != 1
                    || (op.value("op") != "set" && !unset) || (unset && field != "contextWindow")
                    || (field != "maxTokens" && field != "contextWindow" && field != "pricing")
                    || (requestedProvider != provider && requestedProvider != otherProvider)
                    || (keyedPath ? path.at(3) != "paper" && path.at(3) != "spare" : !ok || index < 0 || index >= rows.size())
                    || path != QJsonArray{"providers",requestedProvider,keyedPath ? "modelOverrides" : "models",path.at(3),field})
                    refusal = "settings/rejected";
                else {
                    const auto before = configuration();
                    auto current = keyedPath ? overrides.value(path.at(3).toString()).toObject() : rows.at(index).toObject();
                    if (unset) {
                        const auto inheritedProfile = base.value("providers").toObject().value(requestedProvider).toObject();
                        const auto inheritedRows = inheritedProfile.value("models").toArray();
                        const auto inherited = keyedPath ? inheritedProfile.value("modelOverrides").toObject().value(path.at(3).toString()).toObject()
                            : index < inheritedRows.size() ? inheritedRows.at(index).toObject() : QJsonObject{};
                        if (inherited.contains(field)) current.insert(field,inherited.value(field)); else current.remove(field);
                    } else current.insert(field,op.value("value"));
                    if (keyedPath) {
                        if (dropEmptyOverride && current.isEmpty()) overrides.remove(path.at(3).toString());
                        else overrides.insert(path.at(3).toString(),current);
                    } else rows[index] = current;
                    if (configuration() != before) ++revision;
                    userIsValue = configuration() != base;
                    user = {};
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

static constexpr auto AccountSnapshotPath = "/api/gxde/accounts?catalog=1&selection=1";

static HttpAnswer accountList(const QString &id, int revision) {
    const QJsonObject row{{"id",id},{"name","Twin"},{"model","paper"},
                          {"models",QJsonArray{"paper"}},{"baseURL","https://example.invalid/v1"},{"configured",true}};
    const QJsonObject state{{"revision",revision},{"defaultRevision",1},
                            {"defaultSelection",QJsonObject{{"provider","other"},{"model","paper"}}},
                            {"activeId",""},{"accounts",QJsonArray{row}}};
    return {200,QJsonDocument(state).toJson(QJsonDocument::Compact),{}};
}

class ModelSettingsTest : public QObject {
    Q_OBJECT
private slots:
    void cancelDeleteRechecksOriginalId_data() {
        QTest::addColumn<bool>("replaced");
        QTest::addColumn<bool>("failedRead");
        QTest::newRow("unchanged") << false << false;
        QTest::newRow("same-name-new-id") << true << false;
        QTest::newRow("unavailable") << false << true;
    }
    void cancelDeleteRechecksOriginalId() {
        QFETCH(bool, replaced);
        QFETCH(bool, failedRead);
        const QString original = QStringLiteral("gxde-account-00000000-0000-4000-8000-000001abcdef");
        const QString replacement = QStringLiteral("gxde-account-00000000-0000-4000-8000-000002abcdef");
        HttpPeer host;
        int reads = 0, writes = 0;
        host.handler = [&](const HttpMessage &msg) -> HttpAnswer {
            if (msg.target != AccountSnapshotPath) return HttpPeer::login();
            if (msg.method != "GET") { ++writes; return {409, {}, {}}; }
            if (++reads == 1) return accountList(original, 7);
            if (failedRead) return {503, "unavailable", {}};
            return replaced ? accountList(replacement, 9) : accountList(original, 7);
        };
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        AccountSettings accounts;
        accounts.setTransport(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        accounts.open(); QTRY_COMPARE(accounts.selectedId(), original);
        accounts.beginDelete(original, accounts.snapshotToken());
        QCOMPARE(accounts.draftMode(), QStringLiteral("delete"));
        QSignalSpy finished(&accounts, &AccountSettings::operationFinished);
        accounts.cancel();
        QTRY_VERIFY(!accounts.busy());
        QCOMPARE(writes, 0);
        QCOMPARE(reads, 2);
        QVERIFY(accounts.draftMode().isEmpty());
        QCOMPARE(finished.count(), 1);
        QCOMPARE(finished.first().first().toBool(), !failedRead && !replaced);
        if (failedRead) {
            QVERIFY(!accounts.available() && accounts.accounts().isEmpty());
            QVERIFY(accounts.statusText().contains("不可用"));
        } else {
            QCOMPARE(accounts.selectedId(), replaced ? replacement : original);
            QVERIFY(accounts.statusText().contains("未发送删除请求"));
            QCOMPARE(accounts.statusText().contains("原账号已不存在"), replaced);
        }
    }

    void unconfirmedDeleteKeepsItsOwnGuidance_data() {
        QTest::addColumn<QString>("reason");
        QTest::addColumn<bool>("failedRead");
        QTest::newRow("conflict") << QStringLiteral("conflict") << false;
        QTest::newRow("already-removed") << QStringLiteral("not-found") << false;
        QTest::newRow("lost-reply") << QString() << false;
        QTest::newRow("conflict-read-failed") << QStringLiteral("conflict") << true;
    }
    void unconfirmedDeleteKeepsItsOwnGuidance() {
        QFETCH(QString, reason);
        QFETCH(bool, failedRead);
        const QString original = QStringLiteral("gxde-account-00000000-0000-4000-8000-000001abcdef");
        const QString replacement = QStringLiteral("gxde-account-00000000-0000-4000-8000-000002abcdef");
        HttpPeer host;
        int reads = 0;
        QList<QJsonObject> posts;
        host.handler = [&](const HttpMessage &msg) -> HttpAnswer {
            if (msg.target != AccountSnapshotPath) return HttpPeer::login();
            if (msg.method == "POST") {
                posts.append(QJsonDocument::fromJson(msg.body).object());
                if (reason.isEmpty()) return {200, {}, {}, true};
                const QJsonObject error{{"error",QJsonObject{{"code",reason}}}};
                return {reason == "conflict" ? 409 : 404, QJsonDocument(error).toJson(QJsonDocument::Compact), {}};
            }
            if (++reads == 1) return accountList(original, 7);
            if (failedRead) return {503, "unavailable", {}};
            return accountList(replacement, 9);
        };
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        AccountSettings accounts;
        accounts.setTransport(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        accounts.open(); QTRY_COMPARE(accounts.selectedId(), original);
        QSignalSpy finished(&accounts, &AccountSettings::operationFinished);
        accounts.beginDelete(original, accounts.snapshotToken());
        accounts.confirmDelete();
        QTRY_COMPARE(finished.count(), 1);
        QVERIFY(!finished.first().first().toBool());
        QCOMPARE(posts.size(), 1);
        QCOMPARE(posts.first(), (QJsonObject{{"op","delete"},{"id",original},{"revision",7},{"defaultRevision",1}}));
        QCOMPARE(reads, 2);
        const auto message = accounts.statusText();
        QVERIFY(!message.contains("编辑") && !message.contains("旧草稿"));
        QVERIFY(message.contains(reason.isEmpty() ? "未收到删除回执" : "删除未获确认"));
        if (failedRead) {
            QVERIFY(!accounts.available() && accounts.accounts().isEmpty());
            QVERIFY(message.contains("不要重复提交") && !message.contains("已重新读取"));
        } else {
            QCOMPARE(accounts.selectedId(), replacement);
            QVERIFY(message.contains("已重新读取账号列表") && message.contains("不会自动重试删除"));
        }
    }

    void replacedAccountDoesNotInheritRequestDraft_data() {
        QTest::addColumn<QString>("action");
        QTest::addColumn<bool>("failRead");
        QTest::newRow("cancel") << QStringLiteral("cancel") << false;
        QTest::newRow("edit-conflict") << QStringLiteral("edit") << false;
        QTest::newRow("cancel-selection-error") << QStringLiteral("selection-error") << false;
        QTest::newRow("cancel-503-reload") << QStringLiteral("cancel") << true;
        QTest::newRow("reload-503-reload") << QStringLiteral("reload") << true;
        QTest::newRow("edit-conflict-503-reload") << QStringLiteral("edit") << true;
    }
    void replacedAccountDoesNotInheritRequestDraft() {
        QFETCH(QString, action);
        QFETCH(bool, failRead);
        SettingsPeer host;
        const QString original = QStringLiteral("gxde-account-00000000-0000-4000-8000-000000000001");
        const QString replacement = QStringLiteral("gxde-account-00000000-0000-4000-8000-000000000002");
        const auto replace = [&](const QString &id, int cap) {
            host.provider = id;
            host.profileFields.insert("displayName", "Twin");
            host.models = QJsonArray{QJsonObject{{"id","paper"},{"maxTokens",cap}}};
            host.directory = QJsonArray{QJsonObject{{"provider",id},{"settingsNs",host.ns},
                {"declared",true},{"settingsPath",QJsonArray{"providers",id}}}};
            ++host.revision;
        };
        replace(original, 41);
        const auto modelHandler = host.handler;
        int reads = 0;
        QStringList editedIds;
        host.handler = [&](const HttpMessage &msg) -> HttpAnswer {
            if (msg.target != AccountSnapshotPath) return modelHandler(msg);
            if (msg.method == "POST") {
                editedIds.append(QJsonDocument::fromJson(msg.body).object().value("id").toString());
                return {409, R"({"error":{"code":"conflict"}})", {}};
            }
            if (++reads == 2 && failRead) return {503, R"({"error":{"code":"unavailable"}})", {}};
            return accountList(host.provider, host.revision);
        };
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        AccountSettings accounts;
        accounts.setTransport(&transport);
        ModelRequestSettings page(&transport);
        connect(&accounts, &AccountSettings::providersRemoved, &page, &ModelRequestSettings::removeProviders);
        connect(&page, &ModelRequestSettings::selectionConfirmed, &accounts, &AccountSettings::confirmModelSelection);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        accounts.open(); page.open();
        QTRY_COMPARE(accounts.selectedId(), original);
        QTRY_COMPARE(page.cap(), QStringLiteral("41"));
        if (action != "reload") {
            accounts.beginEdit(original, accounts.snapshotToken());
            QCOMPARE(accounts.draftMode(), QStringLiteral("edit"));
        }
        replace(replacement, 83);
        if (action == "edit")
            accounts.save("Changed", "https://example.invalid/v1", "paper", {});
        else if (action == "reload") accounts.reload();
        else accounts.cancel();
        if (failRead) {
            QTRY_VERIFY(!accounts.busy());
            QCOMPARE(reads, 2);
            QVERIFY(transport.authenticated());
            QVERIFY(!accounts.available() && accounts.accounts().isEmpty() && accounts.snapshotToken().isEmpty());
            QVERIFY(accounts.draftMode().isEmpty());
            // A failed GET is not evidence that the active request target was deleted.
            QCOMPARE(page.selectedIndex(), targetIndex(page, original, QStringLiteral("paper")));
            QCOMPARE(page.cap(), QStringLiteral("41"));
            QVERIFY(page.writable() && !page.busy());
            accounts.reload();
        }
        QTRY_COMPARE(accounts.selectedId(), replacement);
        QTRY_VERIFY(!page.busy());
        QCOMPARE(reads, failRead ? 3 : 2);
        QCOMPARE(editedIds, action == "edit" ? QStringList{original} : QStringList{});
        QCOMPARE(targetIndex(page, original, QStringLiteral("paper")), -1);
        QCOMPARE(page.selectedIndex(), -1);
        QVERIFY(!page.writable() && !page.contextWritable() && !page.pricingWritable());
        QVERIFY(page.cap().isEmpty());
        const auto beforeChoice = accounts.statusText();
        if (!failRead) QVERIFY(beforeChoice.contains(action == "edit" ? "重新选择账号" : "请核对当前账号"));
        page.select(-1);
        page.open(); QTRY_VERIFY(!page.busy());
        QCOMPARE(accounts.statusText(), beforeChoice);
        QCOMPARE(page.selectedIndex(), -1);
        page.save("73");
        QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 0);
        const int index = targetIndex(page, replacement, QStringLiteral("paper"));
        QVERIFY(index >= 0);
        const auto caption = page.targets().at(index).toMap().value("label").toString();
        QCOMPARE(caption, accounts.selectedAccount().value("label").toString());
        QVERIFY(caption.contains("Twin") && caption.endsWith("paper") && !caption.contains(replacement));
        DshTransport anotherHost;
        accounts.confirmModelSelection(&anotherHost, replacement, "paper");
        accounts.confirmModelSelection(&transport, original, "paper");
        accounts.confirmModelSelection(&transport, replacement, "other");
        QCOMPARE(accounts.statusText(), beforeChoice);
        if (action == "selection-error") host.writable = false;
        page.select(index);
        QCOMPARE(accounts.statusText(), beforeChoice);
        QTRY_VERIFY(!page.busy());
        QCOMPARE(reads, failRead ? 3 : 2);
        QCOMPARE(editedIds, action == "edit" ? QStringList{original} : QStringList{});
        QCOMPARE(host.writes, 0);
        if (action == "selection-error") {
            QVERIFY(!page.writable() && page.statusText().contains("只读"));
            QCOMPARE(accounts.statusText(), beforeChoice);
            return;
        }
        if (failRead) QCOMPARE(accounts.statusText(), beforeChoice);
        else {
            QVERIFY(accounts.statusText().contains("已选择当前账号的请求模型"));
            QVERIFY(!accounts.statusText().contains("重新选择账号"));
        }
        QTRY_COMPARE(page.cap(), QStringLiteral("83"));
        QVERIFY(page.writable());
        page.save("91"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 1);
        QCOMPARE(host.lastMutation.value("ops").toArray().first().toObject().value("path").toArray(),
                 QJsonArray({"providers", replacement, "models", "0", "maxTokens"}));
        QCOMPARE(page.cap(), QStringLiteral("91"));
    }

    void duplicateAccountCaptionsKeepDistinctWriteTargets() {
        SettingsPeer host;
        host.provider = QStringLiteral("gxde-account-11111111-0000-4000-8000-000011abcdef");
        host.otherProvider = QStringLiteral("gxde-account-22222222-0000-4000-8000-000022abcdef");
        host.profileFields.insert("displayName", "Twin");
        host.otherDisplayName = QStringLiteral("Twin");
        host.directory = QJsonArray{QJsonObject{{"provider",host.provider},{"settingsNs",host.ns},
            {"declared",true},{"settingsPath",QJsonArray{"providers",host.provider}}}};
        host.addOtherProvider();
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable());
        const auto first = targetIndex(page,host.provider,"spare");
        const auto second = targetIndex(page,host.otherProvider,"spare");
        QVERIFY(first >= 0 && second >= 0);
        const auto targets = page.targets();
        const auto a = targets[first].toMap().value("label").toString();
        const auto b = targets[second].toMap().value("label").toString();
        QVERIFY(a != b && a.contains("Twin") && b.contains("Twin"));
        QVERIFY(a.endsWith("spare") && b.endsWith("spare"));
        page.select(second); QTRY_COMPARE(page.cap(),QStringLiteral("83"));
        page.save("57"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 1);
        QCOMPARE(host.otherModels.first().toObject().value("maxTokens").toInt(),57);
        QCOMPARE(host.models.last().toObject().value("maxTokens").toInt(),29);
    }

    void removalHistoryIsScopedToOpenConnection_data() {
        QTest::addColumn<QString>("boundary");
        for (const auto *name : {"close", "switch-host", "reconnect"})
            QTest::newRow(name) << QString::fromLatin1(name);
    }
    void removalHistoryIsScopedToOpenConnection() {
        QFETCH(QString, boundary);
        const QString a = QStringLiteral("gxde-account-00000000-0000-4000-8000-000000000001");
        const QString b = QStringLiteral("gxde-account-00000000-0000-4000-8000-000000000002");
        HttpPeer first, second;
        DshTransport transport, other;
        AccountSettings accounts;
        QStringList retired;
        connect(&accounts, &AccountSettings::providersRemoved, &accounts,
                [&](DshTransport *, const QStringList &ids) { retired.append(ids); });
        int oldReads = 0, newReads = 0;
        const auto next = [&](const HttpMessage &msg) -> HttpAnswer {
            if (msg.target != AccountSnapshotPath) return HttpPeer::login();
            ++newReads;
            return accountList(newReads == 1 ? b : a, newReads);
        };
        second.handler = next;
        first.handler = [&](const HttpMessage &msg) -> HttpAnswer {
            if (msg.target != AccountSnapshotPath) return HttpPeer::login();
            if (++oldReads == 1) return accountList(a, 1);
            if (oldReads == 2) return {503, "unavailable", {}};
            if (oldReads > 3) return next(msg);
            // Cross the boundary before the retry response from the old page arrives.
            if (boundary == "close") {
                accounts.close();
                accounts.open();
            } else if (boundary == "switch-host") {
                accounts.setTransport(&other);
            } else {
                transport.logout();
                transport.login(second.launch());
            }
            return accountList(a, 3);
        };
        QVERIFY(first.listen(QHostAddress::LocalHost));
        QVERIFY(second.listen(QHostAddress::LocalHost));
        transport.login(first.launch()); other.login(second.launch());
        QTRY_VERIFY(transport.authenticated() && other.authenticated());
        accounts.setTransport(&transport); accounts.open();
        QTRY_COMPARE(accounts.selectedId(), a);
        accounts.reload(); QTRY_VERIFY(!accounts.busy());
        QVERIFY(!accounts.available() && transport.authenticated());
        accounts.reload(); QTRY_COMPARE(accounts.selectedId(), b);
        QVERIFY(retired.isEmpty());
        accounts.reload(); QTRY_COMPARE(accounts.selectedId(), a);
        QCOMPARE(newReads, 2);
        QCOMPARE(retired, QStringList{b});
    }

    void unrelatedRemovalPreservesTheSelectedRevision() {
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport, otherHost;
        ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable());
        page.select(targetIndex(page,host.otherProvider,QStringLiteral("spare")));
        QTRY_COMPARE(page.cap(), QStringLiteral("83"));
        QSignalSpy reloads(&page, &ModelRequestSettings::loaded);
        page.removeProviders(&otherHost, {host.otherProvider});
        QCOMPARE(page.cap(), QStringLiteral("83"));
        host.directory.removeAt(0);
        ++host.revision;
        page.removeProviders(&transport, {host.provider});
        QCOMPARE(page.targets().size(), 1);
        QCOMPARE(page.selectedIndex(), 0);
        QCOMPARE(page.cap(), QStringLiteral("83"));
        QVERIFY(page.writable());
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 0);
        QCOMPARE(reloads.count(), 0);
        QVERIFY(!page.writable());
    }

    void unrelatedRemovalDuringSaveKeepsTheReceipt() {
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable());
        page.select(targetIndex(page, host.otherProvider, QStringLiteral("spare")));
        QTRY_COMPARE(page.cap(), QStringLiteral("83"));
        // The mutation is committed but its receipt is still in flight. Removing
        // the preceding provider must not cancel the save or misindex the row.
        host.alterReceipt = [&](QJsonObject &) {
            host.directory.removeAt(0);
            page.removeProviders(&transport, {host.provider});
        };
        page.save("73"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 1);
        QCOMPARE(page.targets().size(), 1);
        QCOMPARE(page.selectedIndex(), targetIndex(page, host.otherProvider, QStringLiteral("spare")));
        QCOMPARE(page.cap(), QStringLiteral("73"));
        QVERIFY(page.writable());
    }

    void lateDirectoryCannotRestoreRemovedAccount() {
        SettingsPeer host; host.addOtherProvider(); QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.writable());
        const int other = targetIndex(page, host.otherProvider, QStringLiteral("spare"));
        QVERIFY(other >= 0);

        // Retire a different provider after the old snapshot was serialized but
        // before the selecting editor has received it.
        const auto handle = host.handler;
        bool removed = false;
        host.handler = [&](const HttpMessage &msg) {
            const auto reply = handle(msg);
            if (!removed && QJsonDocument::fromJson(msg.body).object().value("method") == "settings/describe") {
                removed = true;
                host.directory.removeAt(0);
                ++host.revision;
                page.removeProviders(&transport, {host.provider});
            }
            return reply;
        };
        page.select(other);
        QTRY_VERIFY(!page.busy());
        QVERIFY(removed);
        QCOMPARE(targetIndex(page, host.provider, QStringLiteral("paper")), -1);
        QCOMPARE(page.selectedIndex(), targetIndex(page, host.otherProvider, QStringLiteral("spare")));
        QCOMPARE(page.cap(), QStringLiteral("83"));
        QVERIFY(page.writable());
        QCOMPARE(host.writes, 0);
    }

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
    void invalidContextLimitsDoNotWrite_data() {
        QTest::addColumn<bool>("keyed");
        QTest::newRow("explicit") << false;
        QTest::newRow("keyed") << true;
    }
    void invalidContextLimitsDoNotWrite() {
        QFETCH(bool,keyed);
        SettingsPeer host; if (keyed) host.useKeyedModels();
        auto row = host.targetRow(); row.insert("contextWindow",88000); host.setTargetRow(row);
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        for (const auto text : {QString(),QStringLiteral("0"),QStringLiteral("-1"),QStringLiteral("+1"),QStringLiteral("1.5"),
                 QStringLiteral("1e5"),QStringLiteral(" 12"),QStringLiteral("12 "),QStringLiteral("1\n"),QStringLiteral("71x"),
                 QStringLiteral("１２"),QStringLiteral("9007199254740992"),QString(100,'9')}) {
            page.saveContextWindow(text);
            QVERIFY(!page.busy()); QVERIFY(page.contextWritable()); QVERIFY(page.hasContextOverride());
            QCOMPARE(page.contextWindow(),QStringLiteral("88000")); QCOMPARE(page.cap(),QStringLiteral("41"));
            QVERIFY(page.statusText().contains(QStringLiteral("完整十进制整数")));
        }
        QCOMPARE(host.writes,0); QCOMPARE(host.revision,3);
        page.saveContextWindow(QStringLiteral("00088000"));
        QCOMPARE(host.writes,0); QVERIFY(page.statusText().contains(QStringLiteral("未提交修改")));
    }
    void contextSaveIsScoped_data() {
        QTest::addColumn<bool>("keyed");
        QTest::addColumn<QString>("limit");
        for (const bool keyed : {false,true}) for (const auto limit : {"1","00088000","9007199254740991"})
            QTest::newRow((QByteArray(keyed ? "keyed-" : "explicit-") + limit).constData()) << keyed << QString::fromLatin1(limit);
    }
    void contextSaveIsScoped() {
        QFETCH(bool,keyed); QFETCH(QString,limit);
        SettingsPeer host; host.addOtherProvider(); if (keyed) host.useKeyedModels();
        host.profileFields = QJsonObject{{"defaultContextWindow",1000000},{"defaultMaxTokens",128}};
        auto row = host.targetRow(); row.insert("reasoningEfforts",QJsonArray{"low","high"}); host.setTargetRow(row);
        const auto neighbor = keyed ? host.overrides.value("spare") : host.models.last();
        const auto peer = host.otherModels;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        QVERIFY(page.contextWindow().isEmpty()); QVERIFY(!page.hasContextOverride());
        page.saveContextWindow(limit); QTRY_VERIFY(!page.busy());
        const auto requested = limit.toLongLong();
        QVERIFY(page.contextWritable()); QVERIFY(page.hasContextOverride());
        QCOMPARE(page.contextWindow(),QString::number(requested)); QCOMPARE(page.cap(),QStringLiteral("41"));
        QCOMPARE(host.writes,1); QCOMPARE(host.revision,4);
        QCOMPARE(host.lastMutation.value("ns").toString(),host.ns);
        QCOMPARE(host.lastMutation.value("expectedRevision").toInt(),3);
        QCOMPARE(host.lastMutation.value("ops").toArray(),
            (QJsonArray{QJsonObject{{"op","set"},{"path",host.contextPath()},{"value",requested}}}));
        row.insert("contextWindow",requested); QCOMPARE(host.targetRow(),row);
        QCOMPARE(keyed ? host.overrides.value("spare") : host.models.last(),neighbor);
        QCOMPARE(host.otherModels,peer); QCOMPARE(host.profileFields.value("defaultContextWindow").toInt(),1000000);
        page.close(); page.open(); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.contextWindow(),QString::number(requested)); QVERIFY(page.hasContextOverride());
        QCOMPARE(page.selectedIndex(),targetIndex(page,host.provider,QStringLiteral("paper"))); QCOMPARE(host.writes,1);
        // Output-cap edits retain the independently edited context field.
        page.save(QStringLiteral("73")); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.cap(),QStringLiteral("73")); QCOMPARE(page.contextWindow(),QString::number(requested));
        QVERIFY(page.contextWritable()); QVERIFY(page.hasContextOverride()); QCOMPARE(host.writes,2);
    }
    void contextClearRestoresCanonicalBase_data() {
        QTest::addColumn<bool>("keyed");
        QTest::addColumn<bool>("inherited");
        for (const bool keyed : {false,true}) for (const bool inherited : {false,true})
            QTest::newRow((QByteArray(keyed ? "keyed-" : "explicit-") + (inherited ? "base" : "unknown")).constData()) << keyed << inherited;
    }
    void contextClearRestoresCanonicalBase() {
        QFETCH(bool,keyed); QFETCH(bool,inherited);
        SettingsPeer host; host.addOtherProvider(); if (keyed) host.useKeyedModels();
        auto row = host.targetRow();
        if (inherited) row.insert("contextWindow",48000);
        row.insert("maxTokens",33); host.setTargetRow(row); host.base = host.configuration();
        row.insert("maxTokens",41); row.insert("contextWindow",88000); host.setTargetRow(row);
        const auto neighbor = keyed ? host.overrides.value("spare") : host.models.last();
        const auto peer = host.otherModels;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        QCOMPARE(page.contextWindow(),QStringLiteral("88000")); QVERIFY(page.hasContextOverride());
        page.clearContextWindow(); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(host.revision,4);
        QCOMPARE(host.lastMutation.value("expectedRevision").toInt(),3);
        QCOMPARE(host.lastMutation.value("ops").toArray(),(QJsonArray{QJsonObject{{"op","unset"},{"path",host.contextPath()}}}));
        const auto expected = inherited ? QStringLiteral("48000") : QString();
        QCOMPARE(page.contextWindow(),expected); QVERIFY(!page.hasContextOverride()); QVERIFY(page.contextWritable());
        QCOMPARE(page.cap(),QStringLiteral("41")); QCOMPARE(host.targetRow().value("maxTokens").toInt(),41);
        QCOMPARE(keyed ? host.overrides.value("spare") : host.models.last(),neighbor); QCOMPARE(host.otherModels,peer);
        if (inherited) QCOMPARE(host.targetRow().value("contextWindow").toInt(),48000);
        else QVERIFY(!host.targetRow().contains("contextWindow"));
        // The differing output cap keeps a full user patch, including a restored base field.
        QVERIFY(host.userIsValue);
        page.close(); page.open(); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.contextWindow(),expected); QVERIFY(!page.hasContextOverride()); QVERIFY(page.contextWritable());
        page.clearContextWindow(); QCOMPARE(host.writes,1);
        QVERIFY(page.statusText().contains(QStringLiteral("没有可清除")));
    }
    void inheritedAndUnknownAreNotOverrides_data() {
        QTest::addColumn<bool>("keyed");
        QTest::addColumn<bool>("inherited");
        QTest::addColumn<bool>("copiedUser");
        for (const bool keyed : {false,true}) for (const bool inherited : {false,true}) for (const bool copied : {false,true})
            QTest::newRow((QByteArray(keyed ? "keyed-" : "explicit-") + (inherited ? "inherited-" : "unknown-")
                + (copied ? "copied" : "no-user")).constData()) << keyed << inherited << copied;
    }
    void inheritedAndUnknownAreNotOverrides() {
        QFETCH(bool,keyed); QFETCH(bool,inherited); QFETCH(bool,copiedUser);
        SettingsPeer host; if (keyed) host.useKeyedModels();
        host.profileFields.insert("defaultContextWindow",1000000);
        if (inherited) { auto row = host.targetRow(); row.insert("contextWindow",48000); host.setTargetRow(row); }
        host.base = host.configuration(); host.userIsValue = copiedUser;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        QCOMPARE(page.contextWindow(),inherited ? QStringLiteral("48000") : QString()); QVERIFY(!page.hasContextOverride());
        page.clearContextWindow(); QCOMPARE(host.writes,0); QCOMPARE(host.revision,3);
        if (inherited) { page.saveContextWindow(QStringLiteral("48000")); QCOMPARE(host.writes,0); }
    }
    void keyedClearCannotDiscardSiblingFields_data() {
        QTest::addColumn<bool>("dropRow");
        QTest::newRow("whole-row-lost") << true;
        QTest::newRow("sibling-field-changed") << false;
    }
    void keyedClearCannotDiscardSiblingFields() {
        QFETCH(bool,dropRow);
        SettingsPeer host; host.useKeyedModels();
        host.setTargetRow(QJsonObject{{"name","Pinned"},{"contextWindow",88000}});
        host.alterReceipt = [&](QJsonObject &receipt) {
            for (const auto layer : {"value","user"}) {
                auto config = receipt.value(QLatin1String(layer)).toObject();
                auto profiles = config.value("providers").toObject(), profile = profiles.value(host.provider).toObject();
                auto rows = profile.value("modelOverrides").toObject();
                if (dropRow) rows.remove("paper"); else rows.insert("paper",QJsonObject{{"name","Changed"}});
                profile.insert("modelOverrides",rows); profiles.insert(host.provider,profile);
                config.insert("providers",profiles); receipt.insert(QLatin1String(layer),config);
            }
        };
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        page.clearContextWindow(); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(host.targetRow(),(QJsonObject{{"name","Pinned"}}));
        QVERIFY(!page.contextWritable()); QVERIFY(!page.writable());
        QCOMPARE(page.contextWindow(),QStringLiteral("88000")); QVERIFY(page.hasContextOverride());
        QVERIFY(page.statusText().contains(QStringLiteral("未确认")));
        page.clearContextWindow(); QCOMPARE(host.writes,1);
        page.open(); QTRY_VERIFY(!page.busy());
        QVERIFY(page.contextWritable()); QVERIFY(page.contextWindow().isEmpty()); QVERIFY(!page.hasContextOverride());
        QCOMPARE(host.targetRow(),(QJsonObject{{"name","Pinned"}})); QCOMPARE(host.writes,1);
    }
    void absentKeyedRowAfterClearIsUnknown() {
        SettingsPeer host; host.useKeyedModels(); host.dropEmptyOverride = true;
        host.setTargetRow(QJsonObject{{"contextWindow",88000}});
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        page.clearContextWindow(); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QVERIFY(!host.overrides.contains("paper"));
        QVERIFY(page.contextWindow().isEmpty()); QVERIFY(!page.hasContextOverride()); QVERIFY(page.contextWritable());
        page.open(); QTRY_VERIFY(!page.busy());
        QVERIFY(page.contextWindow().isEmpty()); QVERIFY(page.contextWritable());
        page.saveContextWindow(QStringLiteral("88000")); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,2); QCOMPARE(page.contextWindow(),QStringLiteral("88000"));
        QVERIFY(page.hasContextOverride()); QVERIFY(page.cap().isEmpty());
    }
    void contextPreflightRefusesChangedIdentity_data() {
        QTest::addColumn<QString>("change");
        QTest::addColumn<bool>("unset");
        for (const auto change : {"revision","reorder","model","base-model","base-value","user-value","readonly","write-conflict"})
            for (const bool unset : {false,true})
                QTest::newRow((QByteArray(change) + (unset ? "-clear" : "-save")).constData()) << QString::fromLatin1(change) << unset;
    }
    void contextPreflightRefusesChangedIdentity() {
        QFETCH(QString,change); QFETCH(bool,unset);
        SettingsPeer host;
        auto row = host.targetRow(); row.insert("contextWindow",48000); host.setTargetRow(row); host.base = host.configuration();
        row.insert("contextWindow",88000); host.setTargetRow(row);
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        if (change == "revision") ++host.revision;
        else if (change == "reorder") host.models = QJsonArray{host.models.last(),host.models.first()};
        else if (change == "model") { row.insert("id","replacement"); host.setTargetRow(row); }
        else if (change == "base-model" || change == "base-value") {
            QJsonObject descriptor{{"base",host.base}};
            if (change == "base-model") row.insert("id","replacement"); else row.insert("contextWindow",32000);
            host.setReceiptRow(descriptor,QStringLiteral("base"),row); host.base = descriptor.value("base").toObject();
        } else if (change == "user-value") {
            host.userIsValue = false; host.user = host.base;
        } else if (change == "readonly") host.writable = false;
        else host.raceOnWrite = true;
        const auto before = host.configuration();
        if (unset) page.clearContextWindow(); else page.saveContextWindow(QStringLiteral("96000"));
        QTRY_VERIFY(!page.busy());
        QVERIFY(!page.contextWritable()); QVERIFY(!page.writable());
        QCOMPARE(page.contextWindow(),QStringLiteral("88000"));
        QVERIFY(page.statusText().contains(QStringLiteral("重新读取")) || change == "readonly");
        if (change == "write-conflict") {
            QCOMPARE(host.writes,1); QCOMPARE(host.models.first().toObject().value("id").toString(),QStringLiteral("spare"));
            QCOMPARE(host.models.last().toObject().value("maxTokens").toInt(),57);
            QVERIFY(!host.models.last().toObject().contains("contextWindow"));
        } else { QCOMPARE(host.writes,0); QCOMPARE(host.configuration(),before); }
        const int writes = host.writes;
        page.saveContextWindow(QStringLiteral("96000")); page.clearContextWindow(); QCOMPARE(host.writes,writes);
    }
    void contextReceiptMustConfirmMutation_data() {
        QTest::addColumn<QString>("part");
        QTest::addColumn<bool>("keyed");
        QTest::addColumn<bool>("unset");
        for (const auto part : {"namespace","revision","model","context","user","base","cap","transport"})
            for (const bool keyed : {false,true}) for (const bool unset : {false,true})
                QTest::newRow((QByteArray(part) + (keyed ? "-keyed" : "-explicit") + (unset ? "-clear" : "-save")).constData())
                    << QString::fromLatin1(part) << keyed << unset;
    }
    void contextReceiptMustConfirmMutation() {
        QFETCH(QString,part); QFETCH(bool,keyed); QFETCH(bool,unset);
        SettingsPeer host; if (keyed) host.useKeyedModels();
        auto row = host.targetRow(); row.insert("contextWindow",88000); host.setTargetRow(row);
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        host.failAfterCommit = part == "transport";
        host.alterReceipt = [&](QJsonObject &receipt) {
            if (part == "namespace") receipt.insert("ns","other-adapter");
            else if (part == "revision") receipt.insert("revision",host.revision - 1);
            else if (part != "transport") {
                auto altered = host.targetRow();
                if (part == "model") altered.insert("id","other-model");
                else if (part == "cap") altered.insert("maxTokens",99);
                else altered.insert("contextWindow",64000);
                const auto layer = part == "user" || part == "base" ? part : QStringLiteral("value");
                host.setReceiptRow(receipt,layer,altered);
            }
        };
        if (unset) page.clearContextWindow(); else page.saveContextWindow(QStringLiteral("96000"));
        QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QCOMPARE(host.revision,4);
        QCOMPARE(page.contextWindow(),QStringLiteral("88000")); QCOMPARE(page.cap(),QStringLiteral("41"));
        QVERIFY(!page.contextWritable()); QVERIFY(!page.writable()); QVERIFY(page.statusText().contains(QStringLiteral("未确认")));
        page.saveContextWindow(QStringLiteral("97000")); page.clearContextWindow(); QCOMPARE(host.writes,1);
        page.open(); QTRY_VERIFY(!page.busy());
        QCOMPARE(page.contextWindow(),unset ? QString() : QStringLiteral("96000"));
        QCOMPARE(page.hasContextOverride(),!unset); QVERIFY(page.contextWritable()); QCOMPARE(host.writes,1);
    }
    void contextEditCannotOutliveNavigation_data() {
        QTest::addColumn<QString>("action");
        QTest::addColumn<bool>("unset");
        QTest::addColumn<bool>("inChanged");
        for (const auto action : {"select","close","disconnect","reopen"}) for (const bool unset : {false,true})
            for (const bool inChanged : {false,true})
                QTest::newRow((QByteArray(action) + (unset ? "-clear" : "-save") + (inChanged ? "-changed" : "-pending")).constData())
                    << QString::fromLatin1(action) << unset << inChanged;
    }
    void contextEditCannotOutliveNavigation() {
        QFETCH(QString,action); QFETCH(bool,unset); QFETCH(bool,inChanged);
        SettingsPeer host;
        auto row = host.targetRow(); row.insert("contextWindow",88000); host.setTargetRow(row);
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        const auto before = host.configuration();
        const auto navigate = [&] {
            if (action == "select") page.select(targetIndex(page,host.provider,QStringLiteral("spare")));
            else if (action == "close") page.close();
            else if (action == "disconnect") transport.logout();
            else page.open();
        };
        bool navigated = false;
        if (inChanged) connect(&page,&ModelRequestSettings::changed,&page,[&] {
            if (page.busy() && !navigated) { navigated = true; navigate(); }
        });
        if (unset) page.clearContextWindow(); else page.saveContextWindow(QStringLiteral("96000"));
        if (!inChanged) navigate();
        QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,0); QCOMPARE(host.configuration(),before);
        if (action == "select") { QCOMPARE(page.cap(),QStringLiteral("29")); QVERIFY(page.contextWindow().isEmpty()); }
        else if (action == "reopen") QCOMPARE(page.contextWindow(),QStringLiteral("88000"));
        else { QVERIFY(!page.contextWritable()); QVERIFY(page.contextWindow().isEmpty()); QVERIFY(!page.hasContextOverride()); }
    }
    void contextRequiresSameTargetLayerValues_data() {
        QTest::addColumn<QString>("layer");
        QTest::addColumn<QString>("problem");
        for (const auto layer : {"value","user","base"}) for (const auto problem : {"invalid","unsafe","wrong-model","missing"}) {
            if (QByteArray(layer) == "value" && QByteArray(problem) == "missing") continue;
            QTest::newRow((QByteArray(layer) + "-" + problem).constData()) << QString::fromLatin1(layer) << QString::fromLatin1(problem);
        }
    }
    void contextRequiresSameTargetLayerValues() {
        QFETCH(QString,layer); QFETCH(QString,problem);
        SettingsPeer host;
        auto row = host.targetRow(); row.insert("contextWindow",48000); host.setTargetRow(row);
        host.base = host.configuration(); host.user = host.configuration(); host.userIsValue = false;
        if (problem == "missing") {
            // A missing row is not a user override of the effective base value.
            if (layer == "user") host.user = {};
            else host.base = {};
        } else {
            if (problem == "wrong-model") row.insert("id","different-model");
            else row.insert("contextWindow",problem == "unsafe" ? QJsonValue(9007199254740992.0) : QJsonValue("48000"));
            if (layer == "value") host.setTargetRow(row);
            else {
                QJsonObject descriptor{{layer,layer == "base" ? host.base : host.user}};
                host.setReceiptRow(descriptor,layer,row);
                if (layer == "base") host.base = descriptor.value(layer).toObject(); else host.user = descriptor.value(layer).toObject();
            }
        }
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(!page.busy());
        if (problem == "missing") {
            QVERIFY(page.contextWritable());
            QCOMPARE(page.hasContextOverride(),layer == "base");
            QCOMPARE(page.contextWindow(),QStringLiteral("48000"));
        } else {
            QVERIFY(!page.contextWritable()); QVERIFY(!page.hasContextOverride());
            page.saveContextWindow(QStringLiteral("88000")); page.clearContextWindow();
        }
        QCOMPARE(host.writes,0);
    }
    void pricingIsBoundToOneOriginAndRow() {
        SettingsPeer host; host.addOtherProvider(); host.profileFields.insert("baseURL", "https://rates.example:443/v1");
        QVERIFY(host.listen(QHostAddress::LocalHost)); DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated()); page.open(); QTRY_VERIFY(page.pricingWritable());
        QCOMPARE(page.pricingOrigin(), QStringLiteral("https://rates.example"));
        const auto neighbor = host.models.last(); const auto other = host.otherModels;
        for (const auto invalid : {"0", "-1", "0.5", "1e6", "9007199254740992", ""}) {
            page.savePricing("CAD", invalid, "0", "2.5", "", "0"); QCOMPARE(host.writes, 0); QVERIFY(!page.busy());
        }
        page.savePricing("CAD", "1000", "0", "2.5", "", "0"); QTRY_VERIFY(!page.busy());
        QVERIFY(page.pricingWritable()); const auto a = page.pricing();
        QCOMPARE(a.value("source").toString(), QStringLiteral("custom")); QCOMPARE(a.value("currency").toString(), QStringLiteral("CAD"));
        QCOMPARE(a.value("origin").toString(), page.pricingOrigin()); QCOMPARE(a.value("perTokens").toLongLong(), 1000);
        QVERIFY(a.contains("input")); QCOMPARE(a.value("input").toDouble(), 0.0);
        QVERIFY(!a.contains("cachedRead")); QVERIFY(a.contains("cachedWrite"));
        QVERIFY(!a.value("revision").toString().isEmpty()); QCOMPARE(host.writes, 1);
        page.savePricing("CAD", "1000", "0", "2.5", "", "0"); QCOMPARE(host.writes, 1);
        page.savePricing("CAD", "1000000", "0", "2.5", "", "0"); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes, 2); QCOMPARE(page.pricing().value("perTokens").toLongLong(), 1000000);
        QVERIFY(page.pricing().value("revision") != a.value("revision")); QCOMPARE(host.models.last(), neighbor); QCOMPARE(host.otherModels, other);
        host.profileFields["baseURL"] = "https://different.example/v1";
        page.savePricing("CAD", "1", "0", "2.5", "", "0"); QTRY_VERIFY(!page.busy()); QCOMPARE(host.writes, 2);
        page.open(); QTRY_VERIFY(!page.busy()); QVERIFY(!page.pricingWritable()); QVERIFY(page.pricing().isEmpty());
    }
    void pricingRejectsChangedRevisionAndReadOnlyHost() {
        SettingsPeer host; host.profileFields.insert("baseURL", "https://rates.example/v1");
        QVERIFY(host.listen(QHostAddress::LocalHost)); DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated()); page.open(); QTRY_VERIFY(page.pricingWritable());
        const auto rows = host.models; ++host.revision;
        page.savePricing("USD", "1", "1", "1", "", ""); QTRY_VERIFY(!page.busy());
        QVERIFY(!page.pricingWritable()); QCOMPARE(host.writes, 0); QCOMPARE(host.models, rows);
        host.writable = false; page.open(); QTRY_VERIFY(!page.busy()); QVERIFY(!page.pricingWritable());
        page.savePricing("USD", "100", "1", "1", "", ""); QCOMPARE(host.writes, 0); QCOMPARE(host.models, rows);
    }
    void keyedClearRequiresProviderInReceipt() {
        SettingsPeer host; host.useKeyedModels(); host.dropEmptyOverride = true;
        host.setTargetRow(QJsonObject{{"contextWindow",88000}});
        host.alterReceipt = [](QJsonObject &receipt) { receipt.insert("value",QJsonObject{}); };
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport; ModelRequestSettings page(&transport);
        transport.login(host.launch()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.contextWritable());
        page.clearContextWindow(); QTRY_VERIFY(!page.busy());
        QCOMPARE(host.writes,1); QVERIFY(!page.contextWritable());
        QCOMPARE(page.contextWindow(),QStringLiteral("88000")); QVERIFY(page.statusText().contains(QStringLiteral("未确认")));
        page.open(); QTRY_VERIFY(!page.busy());
        QVERIFY(page.contextWritable()); QVERIFY(page.contextWindow().isEmpty()); QVERIFY(!page.hasContextOverride());
    }
};
QTEST_GUILESS_MAIN(ModelSettingsTest)
#include "tst_model_request_settings.moc"
