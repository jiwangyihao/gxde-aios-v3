#pragma once
#include <QByteArray>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QRect>
#include <cstdio>
#include <unistd.h>

namespace f053 {
inline bool isolated(bool client) {
    const auto different = [](const char *key, const char *path) {
        char buf[96]; const auto n = readlink(path, buf, sizeof buf); const auto outer = qgetenv(key);
        return n > 0 && n < ssize_t(sizeof buf) && !outer.isEmpty() && QByteArrayView(buf,n) != outer;
    };
    return qgetenv("HOME") == "/tmp/f053-home" && qgetenv("XDG_RUNTIME_DIR") == "/run/f053" &&
        qgetenv("XDG_CURRENT_DESKTOP") == "W5-F053" && qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:") &&
        different("F053_OUTER_PID", "/proc/self/ns/pid") && different("F053_OUTER_NET", "/proc/self/ns/net") &&
        (client ? qgetenv("QT_QPA_PLATFORM") == "wayland" && qgetenv("DISPLAY").isEmpty() && qgetenv("WAYLAND_DISPLAY") == "f053-private"
                : qgetenv("QT_QPA_PLATFORM") == "xcb" && qgetenv("DISPLAY") == ":93" && qgetenv("WAYLAND_DISPLAY").isEmpty());
}
inline QJsonArray rect(const QRect &r) { return {r.x(),r.y(),r.width(),r.height()}; }
inline QJsonArray size(const QSize &s) { return {s.width(),s.height()}; }
inline void publish(QJsonObject record) {
    const auto line = QJsonDocument(record).toJson(QJsonDocument::Compact) + '\n';
    std::fwrite(line.constData(), 1, size_t(line.size()), stdout); std::fflush(stdout);
}
}
