#include "SettingsFont.h"

#include <QEvent>
#include <QGuiApplication>

#ifdef Q_OS_LINUX
#include <dlfcn.h>
#include <glib-object.h>
#include <QtMath>

struct _GtkSettings;
struct _PangoFontDescription;

// Qt's GTK3 platform theme reads the initial font but can cache its size after
// notify::gtk-font-name. Observe the already-running GTK desktop, never start it.
struct SettingsFont::GtkSizeWatch {
    explicit GtkSizeWatch(SettingsFont &owner) : target(owner)
    {
        if (!QGuiApplication::desktopSettingsAware() || !g_type_from_name("GtkSettings")) return;
        gtk = dlopen("libgtk-3.so.0", RTLD_LAZY | RTLD_NOLOAD);
        if (!gtk) return;
        const auto getSettings = reinterpret_cast<_GtkSettings *(*)()>(dlsym(gtk, "gtk_settings_get_default"));
        parse = reinterpret_cast<decltype(parse)>(dlsym(gtk, "pango_font_description_from_string"));
        size = reinterpret_cast<decltype(size)>(dlsym(gtk, "pango_font_description_get_size"));
        absolute = reinterpret_cast<decltype(absolute)>(dlsym(gtk, "pango_font_description_get_size_is_absolute"));
        release = reinterpret_cast<decltype(release)>(dlsym(gtk, "pango_font_description_free"));
        if (!getSettings || !parse || !size || !absolute || !release) return;
        if (auto *current = getSettings()) {
            settings = G_OBJECT(g_object_ref(current));
            listener = g_signal_connect(settings, "notify::gtk-font-name", G_CALLBACK(notified), this);
        }
    }

    ~GtkSizeWatch()
    {
        if (settings) {
            g_signal_handler_disconnect(settings, listener);
            g_object_unref(settings);
        }
        if (gtk) dlclose(gtk);
    }

    static void notified(GObject *settings, GParamSpec *, gpointer data)
    {
        auto &self = *static_cast<GtkSizeWatch *>(data);
        gchar *name = nullptr;
        g_object_get(settings, "gtk-font-name", &name, nullptr);
        if (!name) return;
        auto *desc = self.parse(name);
        g_free(name);
        if (!desc) return;
        constexpr qreal pangoScale = 1024;
        const qreal fontSize = self.size(desc) / pangoScale;
        const bool pixels = self.absolute(desc);
        self.release(desc);
        if (fontSize <= 0) return;
        QFont font = QGuiApplication::font();
        if (pixels) font.setPixelSize(qMax(1, qRound(fontSize)));
        else font.setPointSizeF(fontSize);
        self.target.setValue(font);
    }

    SettingsFont &target;
    void *gtk = nullptr;
    GObject *settings = nullptr;
    gulong listener = 0;
    _PangoFontDescription *(*parse)(const char *) = nullptr;
    int (*size)(const _PangoFontDescription *) = nullptr;
    gboolean (*absolute)(const _PangoFontDescription *) = nullptr;
    void (*release)(_PangoFontDescription *) = nullptr;
};
#endif

SettingsFont::SettingsFont(QObject *parent) : QObject(parent), m_font(QGuiApplication::font())
{
    qGuiApp->installEventFilter(this);
#ifdef Q_OS_LINUX
    m_gtk = std::make_unique<GtkSizeWatch>(*this);
#endif
}

SettingsFont::~SettingsFont() = default;

void SettingsFont::setValue(const QFont &font)
{
    if (m_font == font) return;
    m_font = font;
    emit valueChanged();
}

bool SettingsFont::eventFilter(QObject *, QEvent *event)
{
    if (event->type() == QEvent::ApplicationFontChange) setValue(QGuiApplication::font());
    return false;
}
