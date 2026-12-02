#include <QApplication>
#include <unistd.h>
int RETENTION_TEST(int, char **);
int main(int argc, char **argv) {
    char ns[128]; const auto n=::readlink("/proc/self/ns/net",ns,sizeof(ns));
    const auto lane=qgetenv("M9_LANE"), outer=qgetenv("F036_OUTER_NET"), display=qgetenv("DISPLAY");
    if (n<=0 || outer.isEmpty() || QByteArrayView(ns,n)==outer || lane.isEmpty() || display.isEmpty()
        || display!=qgetenv("W7_F036_DISPLAY") || qgetenv("QT_QPA_PLATFORM")!="xcb"
        || qgetenv("HOME")!=lane+"/profile/home" || qgetenv("DSH_HOME")!=lane+"/profile/dsh"
        || qgetenv("DBUS_SESSION_BUS_ADDRESS").isEmpty() || !qgetenv("W7_F036_EVIDENCE").startsWith(lane+"/evidence/F036/")) return 2;
    QApplication app(argc,argv); app.setOrganizationName("F036-Private"); app.setApplicationName("PortalRetention");
    return RETENTION_TEST(argc,argv);
}
