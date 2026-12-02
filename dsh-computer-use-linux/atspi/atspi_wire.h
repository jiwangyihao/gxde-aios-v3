#pragma once

#include <QDBusArgument>
#include <QDBusMetaType>
#include <QDBusObjectPath>
#include <QMap>

namespace gxde::platform::detail::atspi {
// Wire types and numeric values from GNOME at-spi2-core's Accessible.xml,
// Component.xml and atspi-constants.h. No libatspi initialization is needed.
inline constexpr auto Accessible = "org.a11y.atspi.Accessible";
inline constexpr auto Action = "org.a11y.atspi.Action";
inline constexpr auto EditableText = "org.a11y.atspi.EditableText";
inline constexpr auto Component = "org.a11y.atspi.Component";
inline constexpr auto Text = "org.a11y.atspi.Text";
inline constexpr auto Properties = "org.freedesktop.DBus.Properties";
inline constexpr auto Registry = "org.a11y.atspi.Registry";
inline constexpr auto Root = "/org/a11y/atspi/accessible/root";
inline constexpr auto Null = "/org/a11y/atspi/null";

inline constexpr uint RoleAlert = 2, RoleDialog = 16, RoleFrame = 23,
    RolePassword = 40, RoleText = 61, RoleWindow = 69, RoleApplication = 75,
    RoleEntry = 79;
inline constexpr uint Defunct = 6, Editable = 7, Enabled = 8, Sensitive = 24,
    Showing = 25, Stale = 27, Visible = 30, ReadOnly = 43;

struct Ref {
    QString bus;
    QDBusObjectPath path{QString::fromLatin1(Null)};
    friend bool operator==(const Ref &a, const Ref &b) { return a.bus == b.bus && a.path == b.path; }
    friend bool operator!=(const Ref &a, const Ref &b) { return !(a == b); }
};
struct Extents { int x = 0, y = 0, width = 0, height = 0; };
using States = QList<uint>;
using Attributes = QMap<QString, QString>;

inline QDBusArgument &operator<<(QDBusArgument &a, const Ref &r)
{
    a.beginStructure(); a << r.bus << r.path; a.endStructure(); return a;
}
inline const QDBusArgument &operator>>(const QDBusArgument &a, Ref &r)
{
    a.beginStructure(); a >> r.bus >> r.path; a.endStructure(); return a;
}
inline QDBusArgument &operator<<(QDBusArgument &a, const Extents &r)
{
    a.beginStructure(); a << r.x << r.y << r.width << r.height; a.endStructure(); return a;
}
inline const QDBusArgument &operator>>(const QDBusArgument &a, Extents &r)
{
    a.beginStructure(); a >> r.x >> r.y >> r.width >> r.height; a.endStructure(); return a;
}
inline bool hasState(const States &states, uint bit)
{
    return bit / 32 < uint(states.size()) && (states.at(bit / 32) & (uint(1) << (bit % 32)));
}
inline bool windowRole(uint role)
{
    return role == RoleFrame || role == RoleDialog || role == RoleWindow || role == RoleAlert;
}
void registerWireTypes();
} // namespace gxde::platform::detail::atspi

Q_DECLARE_METATYPE(gxde::platform::detail::atspi::Ref)
Q_DECLARE_METATYPE(gxde::platform::detail::atspi::Extents)

namespace gxde::platform::detail::atspi {
inline void registerWireTypes()
{
    static const bool registered = [] {
        qDBusRegisterMetaType<Ref>();
        qDBusRegisterMetaType<Extents>();
        qDBusRegisterMetaType<States>();
        qDBusRegisterMetaType<Attributes>();
        return true;
    }();
    Q_UNUSED(registered);
}
} // namespace gxde::platform::detail::atspi
