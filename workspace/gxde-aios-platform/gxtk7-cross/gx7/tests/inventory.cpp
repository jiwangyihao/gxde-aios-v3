#include "checks.h"

#include <QCryptographicHash>
#include <QDir>
#include <QDirIterator>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QHash>
#include <QLibrary>
#include <QMetaMethod>
#include <QMetaProperty>
#include <QPluginLoader>
#include <QRegularExpression>
#include <QSet>
#include <QVersionNumber>
#include <qqml.h>
#include <iterator>

#ifdef Q_OS_WIN
#  include <windows.h>
#else
#  include <dlfcn.h>
#endif
#if defined(Q_OS_MACOS)
#  include <mach-o/dyld.h>
#elif defined(Q_OS_LINUX)
#  include <link.h>
#endif

namespace gx7test {
namespace {
constexpr auto uri = "QtQuick.Controls.Gxde";

QByteArray bytes(const QString &path, Report &report)
{
    QFile file(path);
    report.require(file.open(QIODevice::ReadOnly), "read-installed-file", path);
    return file.readAll();
}

QString digest(const QByteArray &data)
{
    return QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
}

QString fileDigest(const QString &path, Report &report)
{
    QFile file(path);
    QCryptographicHash hash(QCryptographicHash::Sha256);
    report.require(file.open(QIODevice::ReadOnly) && hash.addData(&file), "hash-installed-dso", path);
    return QString::fromLatin1(hash.result().toHex());
}

struct Module {
    QString name, plugin, typeinfo, prefer, className;
    QJsonObject qml;
};

Module module(const QByteArray &contents, Report &report)
{
    Module result;
    for (const auto &line : QString::fromUtf8(contents).split('\n')) {
        const auto fields = line.section('#', 0, 0).simplified().split(' ', Qt::SkipEmptyParts);
        if (fields.isEmpty())
            continue;
        const auto &kind = fields.front();
        if (fields.size() >= 2) {
            if (kind == "module") result.name = fields[1];
            if (kind == "typeinfo") result.typeinfo = fields[1];
            if (kind == "prefer") result.prefer = fields[1];
            if (kind == "classname") result.className = fields[1];
            if (kind == "plugin") result.plugin = fields[1];
        }
        if (fields.size() >= 3 && kind == "optional" && fields[1] == "plugin")
            result.plugin = fields[2];
        if (!fields.back().endsWith(".qml"))
            continue;
        const bool singleton = kind == "singleton";
        const bool internal = kind == "internal";
        const int index = singleton || internal ? 1 : 0;
        report.require(fields.size() >= index + 2, "qmldir-declaration", line);
        const auto &name = fields[index];
        report.require(!result.qml.contains(name), "qmldir-unique-type", name);
        QJsonObject entry{{"file", fields.back()}, {"singleton", singleton}, {"internal", internal}};
        if (!internal) {
            report.require(fields.size() == index + 3, "qmldir-public-version", line);
            entry.insert("version", fields[index + 1]);
        }
        result.qml.insert(name, entry);
    }
    return result;
}

// qmltyperegistrar emits nested Component/Property/Method blocks. Respect quoted
// braces instead of using a regexp that stops at the first nested closing brace.
QStringList components(const QString &text, Report &report)
{
    QStringList result;
    const QRegularExpression start("\\bComponent\\s*\\{");
    qsizetype offset = 0;
    for (;;) {
        const auto match = start.match(text, offset);
        if (!match.hasMatch())
            return result;
        const auto begin = match.capturedEnd() - 1;
        int depth = 1;
        bool quoted = false, escaped = false;
        qsizetype end = begin + 1;
        for (; end < text.size() && depth; ++end) {
            const QChar ch = text[end];
            if (quoted) {
                if (escaped) escaped = false;
                else if (ch == '\\') escaped = true;
                else if (ch == '"') quoted = false;
            } else if (ch == '"') {
                quoted = true;
            } else if (ch == '/' && end + 1 < text.size() && text[end + 1] == '/') {
                const auto newline = text.indexOf('\n', end);
                end = newline < 0 ? text.size() : newline;
            } else if (ch == '{') {
                ++depth;
            } else if (ch == '}') {
                --depth;
            }
        }
        report.require(depth == 0, "qmltypes-balanced-component", "Malformed installed qmltypes");
        result.append(text.mid(begin + 1, end - begin - 2));
        offset = end;
    }
}

QString libraryForAddress(const void *address)
{
#ifdef Q_OS_WIN
    HMODULE handle = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS
                           | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCWSTR>(address), &handle))
        return {};
    wchar_t path[32768];
    const DWORD length = GetModuleFileNameW(handle, path, DWORD(std::size(path)));
    if (!length || length == std::size(path))
        return {};
    return QFileInfo(QString::fromWCharArray(path, int(length))).canonicalFilePath();
#else
    Dl_info information{};
    if (!dladdr(address, &information) || !information.dli_fname)
        return {};
    return QFileInfo(QString::fromLocal8Bit(information.dli_fname)).canonicalFilePath();
#endif
}

#if defined(Q_OS_MACOS) || defined(Q_OS_LINUX)
// Inspect the process after QML import. Loading the expected library here would hide a wrong dependency.
QStringList mappedBerneseImages(const QString &expected, const QJsonArray &links)
{
    struct Query {
        QSet<QString> names;
        QStringList paths;

        void observe(const char *name)
        {
            if (!name || !*name) return;
            const QFileInfo image(QFile::decodeName(name));
            if (names.contains(image.fileName())) {
                const QString canonical = image.canonicalFilePath();
                paths.append(canonical.isEmpty() ? image.filePath() : canonical);
            }
        }
    } query{{QFileInfo(expected).fileName()}, {}};
    for (const auto &value : links) {
        const auto link = value.toObject();
        if (link.value("role") == QStringLiteral("bernese"))
            query.names.insert(QFileInfo(link.value("path").toString()).fileName());
    }
#ifdef Q_OS_MACOS
    const auto count = _dyld_image_count();
    for (uint32_t i = 0; i < count; ++i)
        query.observe(_dyld_get_image_name(i));
#else
    dl_iterate_phdr([](dl_phdr_info *image, size_t, void *data) {
        static_cast<Query *>(data)->observe(image->dlpi_name);
        return 0;
    }, &query);
#endif
    query.paths.removeDuplicates();
    query.paths.sort();
    return query.paths;
}
#endif

QJsonArray classChain(const QObject *object)
{
    QJsonArray result;
    for (auto meta = object->metaObject(); meta; meta = meta->superClass())
        result.append(QString::fromLatin1(meta->className()));
    return result;
}

QObject *singleton(QQmlEngine &engine, const QString &name)
{
    const int id = qmlTypeId(uri, 1, 0, name.toUtf8().constData());
    return id >= 0 ? engine.singletonInstance<QObject *>(id) : nullptr;
}
} // namespace

void inventory(QQmlEngine &engine, const QString &qmlRoot, Report &report)
{
    const auto fixtureBytes = bytes(":/gx7/tests/upstream-inventory.json", report);
    const auto fixture = QJsonDocument::fromJson(fixtureBytes).object();
    report.require(fixture.value("schema").toInt() == 1, "inventory-fixture-schema", "Pinned contract v1");
    report.data.insert("contract", QJsonObject{{"upstreamCommit", fixture.value("commit")},
                       {"fixtureSha256", digest(fixtureBytes)}, {"provenance", fixture.value("provenance")}});
    report.require(QVersionNumber::fromString(qVersion()) >= QVersionNumber(6, 10, 0),
                   "runtime-qt-version", "Qt 6.10 or newer is required; no pre-6.9 RectangularShadow shim");

    const QString directory = QFileInfo(QDir(qmlRoot).filePath("QtQuick/Controls/Gxde")).canonicalFilePath();
    report.require(!directory.isEmpty(), "installed-module-directory", qmlRoot);
    QDir prefix(qmlRoot);
    report.require(prefix.cdUp(), "sdk-prefix", qmlRoot);
    const auto layout = QJsonDocument::fromJson(bytes(prefix.filePath("share/gxde-gxtk7-cross/layout.json"), report)).object();
    report.require(layout.value("schema") == QStringLiteral("gxde.gxtk7-cross.layout.v1"), "installed-sdk-layout", prefix.path());
    QHash<QString, QString> images;
    for (const auto &value : layout.value("files").toArray()) {
        const auto entry = value.toObject();
        const auto role = entry.value("role").toString();
        if (role != "backing" && role != "plugin" && role != "bernese") continue;
        const QString path = QFileInfo(prefix.filePath(entry.value("path").toString())).canonicalFilePath();
        const QString relative = prefix.relativeFilePath(path);
        report.require(!path.isEmpty() && !QDir::isAbsolutePath(relative) && !relative.startsWith("../") && !images.contains(role),
                       "installed-image-" + role, path);
        report.require(fileDigest(path, report) == entry.value("sha256").toString(), "installed-image-hash-" + role, path);
        images.insert(role, path);
    }
    report.require(images.size() == 3, "installed-images", "Expected plugin, backing and Bernese library");
    QDirIterator loose(directory, {"*.qml"}, QDir::Files, QDirIterator::Subdirectories);
    report.require(!loose.hasNext(), "installed-plugin-only", "Loose QML sources must not supply this module");
    const QString qmldirPath = directory + "/qmldir";
    const QByteArray qmldir = bytes(qmldirPath, report);
    const auto declared = module(qmldir, report);
    report.require(declared.name == uri, "installed-module-uri", declared.name);
    const QString resourcePrefix = fixture.value("resourcePrefix").toString();
    report.require(declared.prefer == ":" + resourcePrefix
                   || declared.prefer == "qrc:" + resourcePrefix,
                   "embedded-qml-preference", declared.prefer);

    QJsonObject expectedQml;
    for (const auto &value : fixture.value("qmlTypes").toArray()) {
        const auto type = value.toObject();
        QJsonObject entry{{"file", type.value("file")}, {"internal", type.value("internal")},
                          {"singleton", type.value("singleton")}};
        if (!type.value("internal").toBool())
            entry.insert("version", fixture.value("version"));
        expectedQml.insert(type.value("name").toString(), entry);
    }
    report.require(declared.qml == expectedQml, "complete-qmldir-inventory",
                   "Exact public/internal QML export contract from the upstream pin",
                   {{"expected", expectedQml}, {"actual", declared.qml}});

    report.require(!declared.plugin.isEmpty() && !declared.className.isEmpty(),
                   "qmldir-plugin-entry", "The installed qmldir must identify a real plugin");
    QSet<QString> candidates;
    for (const auto &file : QDir(directory).entryInfoList(QDir::Files)) {
        if (!QLibrary::isLibrary(file.fileName()))
            continue;
        QPluginLoader candidate(file.absoluteFilePath());
        if (candidate.metaData().value("className").toString() == declared.className
            && file.fileName().contains(declared.plugin))
            candidates.insert(file.canonicalFilePath());
    }
    report.require(candidates.size() == 1, "installed-plugin-dso", "Exactly one qmldir plugin DSO must resolve locally");
    const QString pluginPath = *candidates.cbegin();
    report.require(QFileInfo(pluginPath) == QFileInfo(images.value("plugin")), "runtime-plugin-image", pluginPath);
    QPluginLoader plugin(pluginPath);
    report.require(plugin.load(), "runtime-plugin-load", plugin.errorString());
    report.data.insert("installedModule", QJsonObject{{"directory", directory}, {"qmldir", qmldirPath},
                       {"qmldirSha256", digest(qmldir)}, {"pluginDso", pluginPath},
                       {"pluginSha256", fileDigest(pluginPath, report)}, {"metadata", plugin.metaData()}});

    auto bootstrap = create(engine, "import QtQml\nimport QtQuick.Controls.Gxde 1.0 as GX\n"
                            "QtObject { property QtObject theme: GX.GxdeTheme }", "Bootstrap", report);
#if defined(Q_OS_MACOS) || defined(Q_OS_LINUX)
    const QString expectedBernese = images.value("bernese");
    const auto mapped = mappedBerneseImages(expectedBernese, layout.value("links").toArray());
    report.require(mapped == QStringList{expectedBernese}, "runtime-bernese-image",
                   "Expected only the selected SDK's Bernese image in the process after QML import",
                   {{"expected", expectedBernese}, {"observed", QJsonArray::fromStringList(mapped)}});
#endif
    const auto embedded = module(bytes(":" + resourcePrefix + "qmldir", report), report);
    report.require(embedded.name == declared.name && embedded.qml == expectedQml,
                   "embedded-qmldir-contract", "Disk metadata and DSO-embedded module exports must agree");

    report.require(!declared.typeinfo.isEmpty() && !QDir::isAbsolutePath(declared.typeinfo)
                   && !declared.typeinfo.contains(".."), "installed-typeinfo-path", declared.typeinfo);
    const auto typeinfo = QString::fromUtf8(bytes(directory + '/' + declared.typeinfo, report));
    const QRegularExpression namePattern("(?:^|\\n)\\s*name:\\s*\"([^\"]+)\"");
    const QRegularExpression exportsPattern("\\bexports\\s*:\\s*\\[([^\\]]*)\\]");
    const QRegularExpression exportPattern("\"QtQuick\\.Controls\\.Gxde/([^\"]+)\"");
    QJsonObject actualNative, expectedNative;
    for (const auto &block : components(typeinfo, report)) {
        const QString className = namePattern.match(block).captured(1);
        auto exports = exportPattern.globalMatch(exportsPattern.match(block).captured(1));
        while (exports.hasNext()) {
            const QString nameAndVersion = exports.next().captured(1);
            report.require(!actualNative.contains(nameAndVersion), "unique-native-export", nameAndVersion);
            actualNative.insert(nameAndVersion, className);
        }
    }
    for (const auto &value : fixture.value("nativeTypes").toArray()) {
        const auto type = value.toObject();
        expectedNative.insert(type.value("name").toString() + " 1.0", type.value("class"));
    }
    report.require(actualNative == expectedNative, "complete-native-class-inventory",
                   "All eight upstream QML registrations, including named C++ classes",
                   {{"expected", expectedNative}, {"actual", actualNative}});

    QJsonArray qmlResources;
    for (const auto &value : fixture.value("qmlTypes").toArray()) {
        const auto type = value.toObject();
        const QString file = type.value("file").toString();
        const auto contents = bytes(":" + resourcePrefix + file, report);
        report.require(!contents.isEmpty(), "embedded-qml-resource", file);
        qmlResources.append(QJsonObject{{"path", "qrc:" + resourcePrefix + file},
                                      {"sha256", digest(contents)}, {"bytes", contents.size()}});
    }
    report.data.insert("embeddedQml", qmlResources);
    QJsonArray badAssets;
    const auto assets = fixture.value("assets").toArray();
    for (const auto &value : assets) {
        const auto asset = value.toObject();
        const QString file = asset.value("file").toString();
        QFile resource(":" + resourcePrefix + file);
        if (!resource.open(QIODevice::ReadOnly) || digest(resource.readAll()) != asset.value("sha256").toString())
            badAssets.append(file);
    }
    report.require(badAssets.isEmpty(), "all-pinned-embedded-assets",
                   "Every PNG/SVG asset is read from the loaded DSO and matched to pinned upstream bytes",
                   {{"expectedCount", assets.size()}, {"mismatches", badAssets}});

    QJsonArray nativeObjects;
    for (const auto &value : fixture.value("nativeTypes").toArray()) {
        const auto type = value.toObject();
        const QString name = type.value("name").toString();
        std::unique_ptr<QObject> owned;
        QObject *object = nullptr;
        if (type.value("singleton").toBool()) {
            object = singleton(engine, name);
        } else {
            owned = create(engine, ("import QtQuick\nimport QtQuick.Controls.Gxde 1.0 as GX\nGX."
                                    + name + " {}").toUtf8(), name, report);
            object = owned.get();
        }
        report.require(object != nullptr, "native-instance-" + name, "Actual registered instance, not a local substitute");
        const QMetaObject *meta = object->metaObject();
        while (meta && QString::fromLatin1(meta->className()) != type.value("class").toString())
            meta = meta->superClass();
        report.require(meta != nullptr, "native-class-" + name, type.value("class").toString());
        const QString dso = libraryForAddress(meta);
        report.require(!dso.isEmpty() && QFileInfo(dso) == QFileInfo(images.value("backing")),
                       "native-class-dso-" + name, "Expected the installed backing image", {{"observed", dso}, {"expected", images.value("backing")}});
        QJsonArray properties, methods;
        for (int index = meta->propertyOffset(); index < meta->propertyCount(); ++index)
            properties.append(QString::fromLatin1(meta->property(index).name()));
        for (int index = meta->methodOffset(); index < meta->methodCount(); ++index)
            methods.append(QString::fromLatin1(meta->method(index).name()));
        for (const auto &property : type.value("properties").toArray())
            report.require(properties.contains(property), "native-property-" + name, property.toString());
        for (const auto &method : type.value("methods").toArray())
            report.require(methods.contains(method), "native-method-" + name, method.toString());
        nativeObjects.append(QJsonObject{{"type", name}, {"classes", classChain(object)}, {"dso", dso},
                                        {"properties", properties}, {"methods", methods},
                                        {"evidence", "runtime-instantiated; not necessarily visible"}});
    }
    report.data.insert("nativeTypes", nativeObjects);

    QJsonArray qmlObjects;
    for (const auto &value : fixture.value("qmlTypes").toArray()) {
        const auto type = value.toObject();
        const QString name = type.value("name").toString();
        const QByteArray imports = "import QtQuick\nimport QtQuick.Controls.Gxde 1.0 as GX\n";
        if (type.value("internal").toBool()) {
            QQmlComponent component(&engine);
            component.setData(imports + "GX." + name.toUtf8() + " {}", QUrl("qrc:/gx7/tests/ExternalBoundary.qml"));
            eventually([&] { return component.status() != QQmlComponent::Loading; });
            const QString error = componentErrors(component);
            report.require(component.isError() && error.contains(name) && error.contains("is not a type"),
                           "internal-not-public-" + name, "Internal helper must not be externally creatable", {{"error", error}});
            qmlObjects.append(QJsonObject{{"type", name}, {"evidence", "internal; external creation correctly rejected"}});
            continue;
        }
        std::unique_ptr<QObject> owned;
        QObject *object = nullptr;
        if (type.value("singleton").toBool()) {
            object = singleton(engine, name);
        } else {
            const QByteArray body = name == "WheelScroller" ? " { view: Flickable {} }" : " {}";
            owned = create(engine, imports + "GX." + name.toUtf8() + body, name, report);
            object = owned.get();
        }
        report.require(object != nullptr, "qml-instance-" + name, "Actual exported QML component");
        qmlObjects.append(QJsonObject{{"type", name}, {"classes", classChain(object)},
                                     {"resource", "qrc:" + resourcePrefix + type.value("file").toString()},
                                     {"evidence", "runtime-instantiated; not necessarily visible"}});
    }
    report.data.insert("qmlTypes", qmlObjects);
    report.record("native-platform-appearance", "os-unverified",
                  "Successful loading/instantiation is not proof of compositor blur, clipping, shadows, snap UI, or native hit tests");
}
} // namespace gx7test
