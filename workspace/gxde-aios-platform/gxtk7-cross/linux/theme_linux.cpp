#include "../window_common.h"

#include <QDBusArgument>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>
#include <QDBusVariant>
#include <QDateTime>
#include <QDir>
#include <QFileInfo>
#include <QFileSystemWatcher>
#include <QThread>
#include <cmath>

// Qt's signals macro must not rewrite GLib structure members.
#pragma push_macro("signals")
#undef signals
#include <gio/gio.h>
#pragma pop_macro("signals")

namespace gxde::platform {
namespace {
// Verified against GXTK7 0d2085cd88c2f9b3d04822e0748a9759c8cd9c65:
// https://github.com/GXDE-OS/GXTK7/blob/0d2085cd88c2f9b3d04822e0748a9759c8cd9c65/src/style/gxde_theme/gxde_theme.cc
constexpr auto portalService = "org.freedesktop.portal.Desktop";
constexpr auto portalPath = "/org/freedesktop/portal/desktop";
constexpr auto portalInterface = "org.freedesktop.portal.Settings";
constexpr auto appearanceGroup = "org.freedesktop.appearance";
// GXDE retains this exported service/property contract; it is not org.gxde.*.
// https://github.com/GXDE-OS/deepin-daemon/blob/16ae16291d78170d109e77ca239ccd6540121e9f/appearance/manager.go
constexpr auto appearanceService = "com.deepin.daemon.Appearance";
constexpr auto appearancePath = "/com/deepin/daemon/Appearance";
constexpr auto propertiesInterface = "org.freedesktop.DBus.Properties";

QVariant unbox(QVariant value)
{
    while (value.metaType() == QMetaType::fromType<QDBusVariant>())
        value = qvariant_cast<QDBusVariant>(value).variant();
    return value;
}

QUrl wallpaperUrl(const QString &value)
{
    if (QDir::isAbsolutePath(value))
        return QUrl::fromLocalFile(value);
    const QUrl url(value);
    return url.isValid() && url.isLocalFile() ? url : QUrl{};
}

QColor portalAccent(const QVariant &value)
{
    const QVariant plain = unbox(value);
    if (plain.metaType() != QMetaType::fromType<QDBusArgument>())
        return {};
    const QDBusArgument argument = qvariant_cast<QDBusArgument>(plain);
    if (argument.currentSignature() != QStringLiteral("(ddd)"))
        return {};
    double red = 0, green = 0, blue = 0;
    argument.beginStructure();
    argument >> red >> green >> blue;
    argument.endStructure();
    for (double component : {red, green, blue}) {
        if (!std::isfinite(component) || component < 0 || component > 1)
            return {};
    }
    return QColor::fromRgbF(red, green, blue);
}

// The private GLib context delivers native GSettings changes even when Qt was
// built without its GLib dispatcher. No subprocesses or polling are required.
class WallpaperSettings final : public QThread {
    Q_OBJECT
public:
    WallpaperSettings() : context_(g_main_context_new()) {}
    ~WallpaperSettings() override
    {
        requestInterruption();
        g_main_context_wakeup(context_);
        wait();
        g_main_context_unref(context_);
    }
Q_SIGNALS:
    void wallpaperChanged(const QString &light, const QString &dark);
private:
    void run() override
    {
        GSettingsSchemaSource *source = g_settings_schema_source_get_default();
        GSettingsSchema *schema = source
            ? g_settings_schema_source_lookup(source, "org.gnome.desktop.background", TRUE) : nullptr;
        if (!schema)
            return;
        if (!g_settings_schema_has_key(schema, "picture-uri")) {
            g_settings_schema_unref(schema);
            return;
        }
        g_main_context_push_thread_default(context_);
        GSettings *settings = g_settings_new_full(schema, nullptr, nullptr);
        hasDark_ = g_settings_schema_has_key(schema, "picture-uri-dark");
        g_settings_schema_unref(schema);
        const gulong connection = g_signal_connect(settings, "changed", G_CALLBACK(onChanged), this);
        announce(settings);
        while (!isInterruptionRequested())
            g_main_context_iteration(context_, TRUE);
        g_signal_handler_disconnect(settings, connection);
        g_object_unref(settings);
        g_main_context_pop_thread_default(context_);
    }
    static void onChanged(GSettings *settings, gchar *key, gpointer data)
    {
        if (qstrcmp(key, "picture-uri") == 0 || qstrcmp(key, "picture-uri-dark") == 0)
            static_cast<WallpaperSettings *>(data)->announce(settings);
    }
    void announce(GSettings *settings)
    {
        gchar *light = g_settings_get_string(settings, "picture-uri");
        gchar *dark = hasDark_ ? g_settings_get_string(settings, "picture-uri-dark") : nullptr;
        Q_EMIT wallpaperChanged(QString::fromUtf8(light), QString::fromUtf8(dark ? dark : ""));
        g_free(light);
        g_free(dark);
    }
    GMainContext *context_;
    bool hasDark_ = false;
};

class LinuxTheme final : public detail::ThemeState {
    Q_OBJECT
public:
    LinuxTheme()
        : bus_(QDBusConnection::sessionBus()), services_(this)
    {
        if (qGuiApp) {
            connect(qGuiApp, &QGuiApplication::paletteChanged, this, [this] { update(); });
#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0)
            connect(QGuiApplication::styleHints(), &QStyleHints::colorSchemeChanged, this, [this] { update(); });
#endif
        }
        connect(&wallpaperSettings_, &WallpaperSettings::wallpaperChanged, this,
            [this](const QString &light, const QString &dark) {
                gnomeLight_ = wallpaperUrl(light);
                gnomeDark_ = wallpaperUrl(dark);
                update();
            }, Qt::QueuedConnection);
        connect(&files_, &QFileSystemWatcher::fileChanged, this, [this] { wallpaperFileChanged(true); });
        connect(&files_, &QFileSystemWatcher::directoryChanged, this, [this] { wallpaperFileChanged(false); });
        services_.setConnection(bus_);
        services_.setWatchMode(QDBusServiceWatcher::WatchForOwnerChange);
        services_.addWatchedService(QLatin1String(portalService));
        services_.addWatchedService(QLatin1String(appearanceService));
        connect(&services_, &QDBusServiceWatcher::serviceOwnerChanged, this,
            [this](const QString &service, const QString &, const QString &owner) {
                if (service == QLatin1String(portalService)) {
                    ++schemeRevision_;
                    ++accentRevision_;
                    scheme_ = 0;
                    accent_ = {};
                    if (!owner.isEmpty()) {
                        readSetting(QStringLiteral("color-scheme"), schemeRevision_);
                        readSetting(QStringLiteral("accent-color"), accentRevision_);
                    }
                } else {
                    ++wallpaperRevision_;
                    ++gtkRevision_;
                    gxdeWallpaper_.clear();
                    gtkTheme_.clear();
                    if (!owner.isEmpty())
                        readAppearance();
                }
                update();
            });
        bus_.connect(QLatin1String(portalService), QLatin1String(portalPath), QLatin1String(portalInterface),
            QStringLiteral("SettingChanged"), this, SLOT(settingChanged(QString,QString,QDBusVariant)));
        bus_.connect(QLatin1String(appearanceService), QLatin1String(appearancePath), QLatin1String(propertiesInterface),
            QStringLiteral("PropertiesChanged"), this, SLOT(propertiesChanged(QString,QVariantMap,QStringList)));
        bus_.connect(QLatin1String(appearanceService), QLatin1String(appearancePath), QLatin1String(appearanceService),
            QStringLiteral("Changed"), this, SLOT(appearanceChanged(QString,QString)));
        update();
        wallpaperSettings_.start();
        readSetting(QStringLiteral("color-scheme"), schemeRevision_);
        readSetting(QStringLiteral("accent-color"), accentRevision_);
        readAppearance();
    }
private Q_SLOTS:
    void settingChanged(const QString &group, const QString &key, const QDBusVariant &value)
    {
        if (group != QLatin1String(appearanceGroup))
            return;
        if (key == QLatin1String("color-scheme")) {
            ++schemeRevision_;
            applySetting(key, value.variant());
        } else if (key == QLatin1String("accent-color")) {
            ++accentRevision_;
            applySetting(key, value.variant());
        }
    }
    void propertiesChanged(const QString &interface, const QVariantMap &values, const QStringList &invalidated)
    {
        if (interface != QLatin1String(appearanceService))
            return;
        const bool wallpaperInvalid = invalidated.contains(QStringLiteral("Background"));
        const bool themeInvalid = invalidated.contains(QStringLiteral("GtkTheme"));
        if (values.contains(QStringLiteral("Background")) || wallpaperInvalid)
            ++wallpaperRevision_;
        if (values.contains(QStringLiteral("GtkTheme")) || themeInvalid)
            ++gtkRevision_;
        if (wallpaperInvalid)
            gxdeWallpaper_.clear();
        if (themeInvalid)
            gtkTheme_.clear();
        applyAppearance(values);
        if (wallpaperInvalid || themeInvalid)
            readAppearance();
    }
    void appearanceChanged(const QString &type, const QString &value)
    {
        if (type == QLatin1String("background")) {
            ++wallpaperRevision_;
            gxdeWallpaper_ = wallpaperUrl(value);
        } else if (type == QLatin1String("gtk")) {
            ++gtkRevision_;
            gtkTheme_ = value;
        }
        update();
    }
private:
    void readSetting(const QString &key, quint64 revision, bool legacy = false)
    {
        auto call = QDBusMessage::createMethodCall(QLatin1String(portalService), QLatin1String(portalPath),
            QLatin1String(portalInterface), legacy ? QStringLiteral("Read") : QStringLiteral("ReadOne"));
        call.setAutoStartService(false);
        call << QLatin1String(appearanceGroup) << key;
        auto *watcher = new QDBusPendingCallWatcher(bus_.asyncCall(call, 500), this);
        connect(watcher, &QDBusPendingCallWatcher::finished, this, [this, watcher, key, revision, legacy] {
            const QDBusMessage reply = watcher->reply();
            watcher->deleteLater();
            if (revision != (key == QLatin1String("color-scheme") ? schemeRevision_ : accentRevision_))
                return;
            if (!legacy && reply.errorName() == QLatin1String("org.freedesktop.DBus.Error.UnknownMethod")) {
                readSetting(key, revision, true);
                return;
            }
            if (reply.type() == QDBusMessage::ReplyMessage && reply.arguments().size() == 1)
                applySetting(key, reply.arguments().front());
        });
    }
    void applySetting(const QString &key, const QVariant &value)
    {
        if (key == QLatin1String("color-scheme")) {
            const QVariant plain = unbox(value);
            const uint scheme = plain.toUInt();
            scheme_ = plain.metaType().id() == QMetaType::UInt && scheme <= 2 ? int(scheme) : 0;
        } else {
            accent_ = portalAccent(value);
        }
        update();
    }
    void readAppearance()
    {
        const quint64 wallpaperRevision = wallpaperRevision_, gtkRevision = gtkRevision_;
        auto call = QDBusMessage::createMethodCall(QLatin1String(appearanceService), QLatin1String(appearancePath),
            QLatin1String(propertiesInterface), QStringLiteral("GetAll"));
        call.setAutoStartService(false);
        call << QLatin1String(appearanceService);
        auto *watcher = new QDBusPendingCallWatcher(bus_.asyncCall(call, 500), this);
        connect(watcher, &QDBusPendingCallWatcher::finished, this, [this, watcher, wallpaperRevision, gtkRevision] {
            const QDBusPendingReply<QVariantMap> reply = *watcher;
            watcher->deleteLater();
            if (reply.isError())
                return;
            auto values = reply.value();
            if (wallpaperRevision != wallpaperRevision_)
                values.remove(QStringLiteral("Background"));
            if (gtkRevision != gtkRevision_)
                values.remove(QStringLiteral("GtkTheme"));
            applyAppearance(values);
        });
    }
    void applyAppearance(const QVariantMap &values)
    {
        if (values.contains(QStringLiteral("Background")))
            gxdeWallpaper_ = wallpaperUrl(unbox(values.value(QStringLiteral("Background"))).toString());
        if (values.contains(QStringLiteral("GtkTheme")))
            gtkTheme_ = unbox(values.value(QStringLiteral("GtkTheme"))).toString();
        update();
    }
    void update()
    {
        ThemeSnapshot next = detail::paletteTheme();
        if (!gtkTheme_.isEmpty())
            next.dark = gtkTheme_.endsWith(QLatin1String("-dark"), Qt::CaseInsensitive);
        if (scheme_ == 1 || scheme_ == 2)
            next.dark = scheme_ == 1;
        if (accent_.isValid())
            next.accent = accent_;
        next.wallpaper = !gxdeWallpaper_.isEmpty() ? gxdeWallpaper_
            : next.dark && !gnomeDark_.isEmpty() ? gnomeDark_ : gnomeLight_;
        if (snapshot().wallpaper != next.wallpaper) {
            if (!files_.files().isEmpty())
                files_.removePaths(files_.files());
            if (!files_.directories().isEmpty())
                files_.removePaths(files_.directories());
            watchedFile_ = next.wallpaper.toLocalFile();
            watchedStamp_ = QFileInfo(watchedFile_).lastModified();
            if (!watchedFile_.isEmpty()) {
                if (QFileInfo::exists(watchedFile_))
                    files_.addPath(watchedFile_);
                const QString parent = QFileInfo(watchedFile_).absolutePath();
                if (QFileInfo::exists(parent))
                    files_.addPath(parent);
            }
        }
        publish(std::move(next));
    }
    void wallpaperFileChanged(bool contentChanged)
    {
        const QFileInfo info(watchedFile_);
        if (info.exists() && !files_.files().contains(watchedFile_))
            files_.addPath(watchedFile_);
        if (contentChanged || watchedStamp_ != info.lastModified()) {
            watchedStamp_ = info.lastModified();
            Q_EMIT changed();
        }
    }
    QDBusConnection bus_;
    QDBusServiceWatcher services_;
    WallpaperSettings wallpaperSettings_;
    QFileSystemWatcher files_;
    QString watchedFile_;
    QDateTime watchedStamp_;
    QString gtkTheme_;
    QUrl gxdeWallpaper_, gnomeLight_, gnomeDark_;
    QColor accent_;
    int scheme_ = 0;
    quint64 schemeRevision_ = 0, accentRevision_ = 0, wallpaperRevision_ = 0, gtkRevision_ = 0;
};
} // namespace

std::unique_ptr<PlatformTheme> createPlatformTheme() { return std::make_unique<LinuxTheme>(); }
} // namespace gxde::platform

#include "theme_linux.moc"
