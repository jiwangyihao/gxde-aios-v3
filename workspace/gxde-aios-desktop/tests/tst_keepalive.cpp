#include "preferences/KeepalivePreferences.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QStandardPaths>
#include <QTemporaryDir>
#include <QTest>

class KeepaliveTest : public QObject {
    Q_OBJECT
private slots:
    void initTestCase() {
        QVERIFY(profile.isValid());
        QCoreApplication::setOrganizationName("GXDE");
        QCoreApplication::setApplicationName("gxde-aios-desktop");
        for (const auto &name : {"config", "data", "runtime", "home"})
            QVERIFY(QDir().mkdir(profile.filePath(name), QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        qputenv("HOME", profile.filePath("home").toUtf8());
        qputenv("XDG_CONFIG_HOME", profile.filePath("config").toUtf8());
        qputenv("XDG_DATA_HOME", profile.filePath("data").toUtf8());
        qputenv("XDG_RUNTIME_DIR", profile.filePath("runtime").toUtf8());
        marker = QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation) + "/keepalive/k9-enabled";
    }
    void durableOptInAndDisable() {
        KeepalivePreferences preference;
        QVERIFY(!preference.enabled());
        QVERIFY(preference.setEnabled(true));
        QVERIFY(preference.enabled());
        KeepalivePreferences reopened;
        QVERIFY(reopened.enabled());
        QFile file(marker);
        QVERIFY(file.open(QIODevice::ReadOnly));
        const auto content = file.readAll();
        file.close();
        QVERIFY(!content.isEmpty());
#ifdef Q_OS_UNIX
        const auto foreign = QFile::ReadGroup | QFile::WriteGroup | QFile::ExeGroup
            | QFile::ReadOther | QFile::WriteOther | QFile::ExeOther;
        QVERIFY(!(QFileInfo(marker).permissions() & foreign));
        QVERIFY(!(QFileInfo(QFileInfo(marker).absolutePath()).permissions() & foreign));
#endif
        QVERIFY(reopened.setEnabled(true));
        QVERIFY(file.open(QIODevice::ReadOnly));
        QCOMPARE(file.readAll(), content);
        file.close();
        QVERIFY(reopened.setEnabled(false));
        QVERIFY(!QFileInfo::exists(marker));
        KeepalivePreferences disabled;
        QVERIFY(!disabled.enabled());
        QVERIFY(disabled.setEnabled(false));
    }
    void refusesMarkerLinkWithoutTouchingTarget() {
#ifdef Q_OS_UNIX
        const QString target = profile.filePath("unrelated");
        QFile file(target);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write("keep this"), qint64(9));
        file.close();
        QVERIFY(QFile::link(target, marker));
        KeepalivePreferences preference;
        QVERIFY(!preference.enabled());
        QVERIFY(!preference.setEnabled(true));
        QVERIFY(!preference.setEnabled(false));
        QVERIFY(!preference.error().isEmpty());
        QVERIFY(QFileInfo(marker).isSymLink());
        QVERIFY(file.open(QIODevice::ReadOnly));
        QCOMPARE(file.readAll(), QByteArray("keep this"));
        QVERIFY(QFile::remove(marker));
#endif
    }
    void failedOptInCannotClaimSuccess() {
        const QString directory = QFileInfo(marker).absolutePath();
        QVERIFY(QFile::setPermissions(directory, QFile::ReadOwner | QFile::ExeOwner));
        KeepalivePreferences preference;
        const bool changed = preference.setEnabled(true);
        QVERIFY(QFile::setPermissions(directory, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        QVERIFY(!changed);
        QVERIFY(!preference.enabled());
        QVERIFY(!preference.error().isEmpty());
        QVERIFY(!QFileInfo::exists(marker));
    }
    void noGuiCannotBeSchedulerAdmission() {
        KeepalivePreferences preference;
        QVERIFY(!preference.schedulerLaunchAllowed());
    }
private:
    QTemporaryDir profile{QFileInfo(QDir::tempPath()).canonicalFilePath() + "/gxde-keepalive-XXXXXX"};
    QString marker;
};

QTEST_GUILESS_MAIN(KeepaliveTest)
#include "tst_keepalive.moc"
