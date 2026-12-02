#pragma once
#include <QByteArray>
#include <QJsonArray>
#include <QRect>
#include <unistd.h>
namespace f051 {
inline bool isolated() {
    const auto different = [](const char *env, const char *file) {
        char s[96]; const auto n = ::readlink(file, s, sizeof s); const auto outer = qgetenv(env);
        return n > 0 && n < qint64(sizeof s) && !outer.isEmpty() && outer != QByteArray(s,n);
    };
    return qgetenv("DISPLAY") == ":96" && qgetenv("HOME") == "/tmp/f051-home" && qgetenv("QT_QPA_PLATFORM") == "xcb" &&
           qgetenv("XDG_CURRENT_DESKTOP") == "W5-F051" && qgetenv("XDG_RUNTIME_DIR") == "/run/f051" &&
           qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:") && different("F051_OUTER_NET", "/proc/self/ns/net") &&
           different("F051_OUTER_PID", "/proc/self/ns/pid");
}
inline QJsonArray rect(QRect r) { return {r.x(),r.y(),r.width(),r.height()}; }
inline QRect rect(QJsonArray a) { return a.size()==4 ? QRect(a[0].toInt(),a[1].toInt(),a[2].toInt(),a[3].toInt()) : QRect(); }
}
