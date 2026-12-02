#pragma once
#include <QByteArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <cstdio>
#include <unistd.h>
namespace f135 {
inline bool differentNs(const char *var,const char *path) {
    char buf[96]; const auto n=readlink(path,buf,sizeof buf); const auto outer=qgetenv(var);
    return n>0 && n<ssize_t(sizeof buf) && !outer.isEmpty() && outer!=QByteArray(buf,n);
}
inline bool isolated() {
    const auto qpa=qgetenv("QT_QPA_PLATFORM");
    return qgetenv("XDG_CURRENT_DESKTOP")=="W5-F135" && qgetenv("HOME")=="/tmp/f135-home" &&
        qgetenv("XDG_RUNTIME_DIR")=="/run/f135" && !qgetenv("DBUS_SESSION_BUS_ADDRESS").isEmpty() &&
        differentNs("F135_OUTER_NET","/proc/self/ns/net") && differentNs("F135_OUTER_PID","/proc/self/ns/pid") &&
        ((qpa=="xcb" && qgetenv("DISPLAY")==":98") || (qpa=="wayland" && qgetenv("DISPLAY").isEmpty() &&
         (qgetenv("WAYLAND_DISPLAY").startsWith("/run/f135/") || qgetenv("WAYLAND_DISPLAY").startsWith("f135-"))));
}
inline void publish(const QJsonObject &record) {
    auto line=QJsonDocument(record).toJson(QJsonDocument::Compact);line+='\n';
    std::fwrite(line.constData(),1,size_t(line.size()),stdout);std::fflush(stdout);
}
}
