#include "isolation.h"
#include <QApplication>
#include <QCryptographicHash>
#include <QDragEnterEvent>
#include <QMimeData>
#include <QPainter>
#include <QSocketNotifier>
#include <QTimer>
#include <QWidget>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <cstdlib>

namespace {
// This process has no expected text, store, or controller link. Only dropEvent
// can request bytes, and only for an offered, explicitly accepted text/plain drop.
class Receiver final : public QWidget {
public:
    explicit Receiver(QByteArray mode): mode_(std::move(mode)) {setAcceptDrops(true);setWindowTitle("F135 independent text receiver");}
    int reads=0, drops=0, accepts=0, enters=0;
protected:
    void dragEnterEvent(QDragEnterEvent *event) override {
        ++enters;
        const bool plain=event->mimeData()->hasFormat(QStringLiteral("text/plain"));
        const bool negotiate=plain && event->possibleActions().testFlag(Qt::CopyAction) && mode_!="reject-enter";
        if(negotiate){event->setDropAction(Qt::CopyAction);event->accept();}else event->ignore();
        QTimer::singleShot(0,this,[this,plain,negotiate]{
            // Wait until the native status from this event handler was sent. Inspect
            // only our own geometry, not the selection, payload, pointer or clipboard.
            if(QGuiApplication::platformName()=="xcb") {
                auto *native=qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
                auto *c=native->connection();auto *r=xcb_get_geometry_reply(c,xcb_get_geometry(c,winId()),nullptr);
                if(!r){QCoreApplication::exit(7);return;}std::free(r);
            }
            f135::publish({{"e","hover"},{"plain",plain},{"offered",plain?"text/plain":""},{"willing",negotiate},{"reads",reads}});
        });
    }
    void dragMoveEvent(QDragMoveEvent *e) override {
        if(mode_=="reject-enter" || !e->possibleActions().testFlag(Qt::CopyAction)){e->ignore();return;}
        e->setDropAction(Qt::CopyAction);e->accept();
    }
    void dragLeaveEvent(QDragLeaveEvent *) override {f135::publish({{"e","leave"},{"reads",reads}});}
    void dropEvent(QDropEvent *e) override {
        ++drops;
        if((mode_!="accept-unpinned" && mode_!="accept-pinned") ||
           !e->possibleActions().testFlag(Qt::CopyAction) || !e->mimeData()->hasFormat(QStringLiteral("text/plain"))) {
            e->setDropAction(Qt::IgnoreAction);e->ignore();
            f135::publish({{"e","drop"},{"accepted",false},{"action",int(Qt::IgnoreAction)},{"reads",reads}});return;
        }
        ++reads;
        const auto bytes=e->mimeData()->data(QStringLiteral("text/plain")); // only payload read in receiver
        if(bytes.isEmpty()){e->ignore();f135::publish({{"e","error"},{"reason","No bytes on native drop"}});return;}
        e->setDropAction(Qt::CopyAction);e->accept();++accepts;
        f135::publish({{"e","drop"},{"accepted",e->isAccepted()},{"action",int(e->dropAction())},{"mime","text/plain"},{"reads",reads},
            {"length",bytes.size()},{"bytes64",QString::fromLatin1(bytes.toBase64())},
            {"sha256",QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex())}});
    }
    void paintEvent(QPaintEvent *) override {QPainter p(this);p.fillRect(rect(),QColor(47,86,104));p.setPen(Qt::white);p.drawText(rect(),Qt::AlignCenter,"Independent receiver\nreads only on accepted drop");}
private:
    QByteArray mode_;
};
}
int main(int argc,char **argv){
    if(!f135::isolated() || argc!=2)return 2;
    const QByteArray mode(argv[1]);
    if(mode!="accept-unpinned" && mode!="accept-pinned" && mode!="cancel" && mode!="reject-enter" && mode!="reject-drop")return 2;
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);app.setApplicationName("f135-receiver");
    Receiver target(mode);target.resize(360,760);if(app.platformName()=="xcb")target.move(1200,50);target.show();
    QSocketNotifier life(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&life,&QSocketNotifier::activated,&app,[&]{char c;if(::read(STDIN_FILENO,&c,1)!=1){life.setEnabled(false);app.quit();return;}
        if(c=='s')f135::publish({{"e","summary"},{"reads",target.reads},{"drops",target.drops},{"accepts",target.accepts},{"enters",target.enters}});
        else app.exit(3);
    });
    f135::publish({{"e","ready"},{"win",app.platformName()=="xcb"?qint64(target.winId()):0},{"width",target.width()},{"height",target.height()}});
    return app.exec();
}
