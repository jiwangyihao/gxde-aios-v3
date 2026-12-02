#pragma once
#include <QByteArray>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <cstdio>
#include <unistd.h>

namespace f055 {
inline bool privateNamespace(const char *var, const char *name) {
    char current[100];
    const auto n = readlink(name, current, sizeof current);
    const QByteArray outer = qgetenv(var);
    return n > 0 && n < ssize_t(sizeof current) && !outer.isEmpty() && QByteArrayView(current, n) != outer;
}
inline bool isolated(bool client) {
    return qgetenv("XDG_CURRENT_DESKTOP") == "W5-F055" && qgetenv("XDG_RUNTIME_DIR") == "/run/f055" &&
        qgetenv("HOME") == "/tmp/f055-home" && !qgetenv("DBUS_SESSION_BUS_ADDRESS").isEmpty() &&
        privateNamespace("F055_OUTER_PID", "/proc/self/ns/pid") && privateNamespace("F055_OUTER_NET", "/proc/self/ns/net") &&
        (client ? qgetenv("QT_QPA_PLATFORM") == "wayland" && qgetenv("DISPLAY").isEmpty() && qgetenv("WAYLAND_DISPLAY") == "f055-private"
                : qgetenv("QT_QPA_PLATFORM") == "xcb" && qgetenv("DISPLAY") == ":95" && qgetenv("WAYLAND_DISPLAY").isEmpty());
}
inline void emitRecord(QJsonObject record) {
    const auto bytes = QJsonDocument(record).toJson(QJsonDocument::Compact) + '\n';
    std::fwrite(bytes.constData(), 1, size_t(bytes.size()), stdout); std::fflush(stdout);
}
}
