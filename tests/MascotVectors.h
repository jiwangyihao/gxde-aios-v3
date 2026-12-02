#pragma once

#include "extensions/ExtensionHost.h"
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTemporaryDir>
#include <QtTest>
#include <filesystem>

namespace MascotVectors {
inline QJsonValue merge(QJsonValue base, const QJsonValue &patch) {
    if (!patch.isObject()) return patch;
    auto result = base.toObject(); const auto edits = patch.toObject();
    for (auto it=edits.begin(); it!=edits.end(); ++it) {
        if (it.value().isNull()) result.remove(it.key());
        else result.insert(it.key(),merge(result.value(it.key()),it.value()));
    }
    return result;
}
struct Install {
    QTemporaryDir sandbox;
    QString root, pack, error;
    QJsonObject manifest;
    explicit Install(const QJsonObject &suite, const QJsonObject &test) {
        if (!sandbox.isValid()) {error="tempdir"; return;}
        root=sandbox.filePath("installed"); pack=QDir(root).filePath("entry");
        manifest=merge(suite.value("baseManifest"),test.value("manifestPatch").toObject()).toObject();
        auto path=[&](const QString &dir, const QString &name) {
            const auto p=QDir::cleanPath(QDir(dir).filePath(name));
            if (!p.startsWith(sandbox.path()+'/')) {error="fixture escapes tempdir";return QString{};}
            return p;
        };
        auto write=[&](const QString &target,const QByteArray &bytes) {
            if (target.isEmpty() || !error.isEmpty()) return;
            QFile f(target);
            if (!QDir().mkpath(QFileInfo(target).absolutePath()) || !f.open(QIODevice::WriteOnly) || f.write(bytes)!=bytes.size()) error="fixture write: "+target;
        };
        const auto blobs=suite.value("blobs").toObject();
        auto files=[&](const QString &dir,const QJsonObject &map) {
            for(auto i=map.begin();i!=map.end();++i) {
                const auto blob=blobs.value(i.value().toString()).toObject();
                if(blob.isEmpty()) {error="unknown fixture blob: "+i.value().toString();return;}
                auto bytes=blob.value("data").toString().toUtf8();
                if(blob.value("encoding")=="base64") bytes=QByteArray::fromBase64(bytes);
                else if(blob.value("encoding")!="utf8") {error="invalid blob encoding";return;}
                write(path(dir,i.key()),bytes);
            }
        };
        files(pack,suite.value("files").toObject());
        write(path(pack,"mascot.json"),QJsonDocument(manifest).toJson(QJsonDocument::Compact));
        const auto ops=test.value("filesystem").toObject();
        for(const auto &name:ops.value("remove").toArray()) {
            const auto p=path(pack,name.toString()); if (!p.isEmpty() && QFile::exists(p) && !QFile::remove(p)) error="fixture remove: "+p;
        }
        files(pack,ops.value("replace").toObject()); files(root,ops.value("outside").toObject());
        const auto links=ops.value("symlinks").toObject();
        for(auto l=links.begin();l!=links.end();++l) {
            const auto dst=path(pack,l.key()); if (dst.isEmpty() || !error.isEmpty()) return;
            if (!QDir().mkpath(QFileInfo(dst).absolutePath())) {error="fixture link directory";return;}
            if(QFile::exists(dst)) QFile::remove(dst);
            std::error_code ec;
            std::filesystem::create_symlink(std::filesystem::path(l.value().toString().toStdU16String()),std::filesystem::path(dst.toStdU16String()),ec);
            if(ec) {error=QString::fromStdString(ec.message());return;}
        }
    }
};
inline void verify() {
    QFile f(QStringLiteral(GXDE_CONTRACTS_DIR "/mascot/conformance.json"));
    QVERIFY2(f.open(QIODevice::ReadOnly),qPrintable(f.errorString()));
    const auto suite=QJsonDocument::fromJson(f.readAll()).object();
    const auto cases=suite.value("cases").toArray(); QVERIFY(!cases.isEmpty());
    for (const auto &value:cases) {
        const auto test=value.toObject(); Install disk(suite,test);
        QVERIFY2(disk.error.isEmpty(),qPrintable(test.value("id").toString()+": "+disk.error));
        const auto expected=test.value("expected").toObject(); QVERIFY(expected.value("available").isBool());
        ExtensionHost host(nullptr,nullptr,disk.sandbox.filePath("settings.ini")); host.setMascotDirectory(disk.root);
        const auto msg=test.value("id").toString()+": "+host.mascotError();
        QVERIFY2((!host.mascotPacks().isEmpty())==expected.value("available").toBool(),qPrintable(msg));
        const auto id=disk.manifest.value("id").toString();
        host.setMascotEnabled(true);
        host.selectMascot(id);
        if(!expected.value("available").toBool()) {QVERIFY2(host.mascotSource().isEmpty() && host.mascotCredit().isEmpty(),qPrintable(msg)); continue;}
        for(const bool dark:{false,true}) {
            host.setDarkTheme(dark);
            const auto art=disk.manifest.value("assets").toObject().value(dark?"dark":"light").toObject();
            const auto src=host.mascotSource(); QVERIFY2(src.startsWith("data:image/png;base64,"),qPrintable(msg));
            const auto shown=QImage::fromData(QByteArray::fromBase64(src.sliced(src.indexOf(',')+1).toLatin1()));
            const QImage intended(QDir(disk.pack).filePath(art.value("path").toString()));
            QVERIFY(!intended.isNull()); QCOMPARE(shown.convertToFormat(QImage::Format_RGBA8888),intended.convertToFormat(QImage::Format_RGBA8888));
            for (auto key:{"author","source","license","copyright","changes"})
                QVERIFY2(host.mascotCredit().contains(art.value(QLatin1String(key)).toString()),qPrintable(msg+": missing artwork credit "+key));
        }
        host.setMascotEnabled(false); host.setDarkTheme(false);
        ExtensionHost restarted(nullptr,nullptr,disk.sandbox.filePath("settings.ini"));
        QVERIFY(restarted.mascotSource().isEmpty() && restarted.mascotCredit().isEmpty());
    }
    QHash<QString,QJsonObject> byId;
    for (const auto &v:cases) { const auto t=v.toObject(); byId.insert(t.value("id").toString(),t); }
    const auto sequences=suite.value("presentationCases").toArray(); QVERIFY(!sequences.isEmpty());
    for(const auto &v:sequences) {
        const auto sequence=v.toObject(), setup=sequence.value("setup").toObject();
        Install disk(suite,byId.value(setup.value("caseId").toString()));
        QVERIFY2(disk.error.isEmpty(),qPrintable(disk.error));
        const auto root=setup.value("rootExists").toBool(true) ? disk.root : disk.sandbox.filePath("absent");
        const auto settings=disk.sandbox.filePath("view.ini");
        auto host=std::make_unique<ExtensionHost>(nullptr,nullptr,settings);
        bool dark=setup.value("theme")=="dark";
        host->setMascotDirectory(root); host->setMascotEnabled(setup.value("enabled").toBool());
        host->selectMascot(setup.value("selectedId").toString()); host->setDarkTheme(dark);
        for (const auto &s:sequence.value("steps").toArray()) {
            const auto step=s.toObject(), expected=step.value("expected").toObject();
            const auto action=step.value("action").toString();
            if(action=="theme") {dark=step.value("theme")=="dark"; host->setDarkTheme(dark);}
            else if(action=="disable" || action=="enable") host->setMascotEnabled(action=="enable");
            else if(action=="select") host->selectMascot(step.value("selectedId").toString());
            else if(action=="refresh") host->reloadMascots();
            else if(action=="restart") { host.reset(); host=std::make_unique<ExtensionHost>(nullptr,nullptr,settings); host->setDarkTheme(dark); }
            else if(action=="remove-and-refresh") { QVERIFY(QFile::remove(QDir(disk.pack).filePath(step.value("path").toString()))); host->reloadMascots(); }
            else QCOMPARE(action,QStringLiteral("snapshot"));
            const auto scope=sequence.value("id").toString()+": "+action;
            QVERIFY2((!host->mascotSource().isEmpty())==expected.value("visible").toBool(),qPrintable(scope));
            if(!expected.value("visible").toBool()) {QVERIFY2(host->mascotCredit().isEmpty() && host->mascotLicenseText().isEmpty(),qPrintable(scope)); continue;}
            const auto art=disk.manifest.value("assets").toObject().value(dark?"dark":"light").toObject();
            QCOMPARE(art.value("path"),expected.value("creditsPath"));
            for(const auto *key:{"author","source","license","copyright","changes","licenseUrl"})
                if(art.contains(key)) QVERIFY2(host->mascotCredit().contains(art.value(key).toString()),qPrintable(scope+": "+key));
            if(art.contains("licenseFile")) {
                QFile notice(QDir(disk.pack).filePath(art.value("licenseFile").toString())); QVERIFY(notice.open(QIODevice::ReadOnly));
                QCOMPARE(host->mascotLicenseText().trimmed(),QString::fromUtf8(notice.readAll()).trimmed());
            }
        }
    }
}
} // namespace MascotVectors
inline void verifyMascotVectors() { MascotVectors::verify(); }
