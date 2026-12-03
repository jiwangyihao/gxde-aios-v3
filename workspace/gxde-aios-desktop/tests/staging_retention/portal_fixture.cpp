#include "portal_fixture.h"
#include "UiImports.h"
#include "input/AttachmentDrop.h"
#include <QClipboard>
#include <QFileInfo>
#include <QProcess>
#include <QSignalSpy>
#include <QTest>

namespace {
QQuickItem *find(QQuickItem *root,const QString &name) {
    if (!root || !root->isVisible()) return nullptr;
    if (root->objectName()==name) return root;
    for (auto *child:root->childItems()) if (auto *hit=find(child,name)) return hit;
    return nullptr;
}
}
PortalFixture::PortalFixture(const QString &dir):store(dir),storageDirectory(QFileInfo(store.serviceManifest()).absolutePath()),extensions(nullptr,nullptr,dir+"/extensions.ini") {
    QObject::connect(&engine,&QQmlEngine::warnings,&engine,[this](const QList<QQmlError> &list){
        for (const auto &warning:list) error+=warning.toString()+u'\n';
    });
    engine.setInitialProperties({{"store",QVariant::fromValue(static_cast<DeskStore *>(&store))},{"extensions",QVariant::fromValue(&extensions)},
        {"platform",QVariant::fromValue(&platform)},{"preferredManualSize",QSize(960,760)}});
    engine.loadFromModule("Gxde.Desktop","PortalWindow");
    if (engine.rootObjects().size()==1) window=qobject_cast<QQuickWindow *>(engine.rootObjects().first());
}
bool PortalFixture::open() {
    return window && QMetaObject::invokeMethod(window,"openManual") && QTest::qWaitForWindowExposed(window,3000)
        && QTest::qWaitFor([this] { return store.portalReady() && !store.portalBusy(); },10000);
}
QQuickItem *PortalFixture::item(const QString &name) const {
    for (auto *top:QGuiApplication::topLevelWindows()) {
        auto *quick=qobject_cast<QQuickWindow *>(top); if (!quick || !quick->isVisible()) continue;
        for (auto *owner=top;owner;owner=owner->transientParent()) if (owner==window) {
            if (auto *hit=find(quick->contentItem(),name)) return hit;
            break;
        }
    }
    return nullptr;
}
bool PortalFixture::click(const QString &name) {
    QQuickItem *b=nullptr;
    if (!QTest::qWaitFor([&]{ b=item(name); return b && b->isEnabled() && b->window() && b->width()>0 && b->height()>0; },2500)) return false;
    auto *surface=b->window(); QSignalSpy frame(surface,&QQuickWindow::frameSwapped);
    surface->update(); if (frame.isEmpty() && !frame.wait(1200)) return false;
    b=item(name); if (!b || !b->isEnabled() || b->window()!=surface) return false;
    const auto xy=b->mapToGlobal(b->boundingRect().center()).toPoint(); QSignalSpy pressed(b,SIGNAL(pressed()));
    if (!pressed.isValid() || QProcess::execute("xdotool",{"mousemove",QString::number(xy.x()),QString::number(xy.y()),"click","1"})!=0) return false;
    QCoreApplication::processEvents(); return !pressed.isEmpty() || pressed.wait(1000);
}
bool PortalFixture::paste(QMimeData *mime) {
    QGuiApplication::clipboard()->setMimeData(mime);
    auto *drop=qobject_cast<AttachmentDrop *>(item("deskStagingDrop"));
    if (!window || !drop) return false;
    window->requestActivate(); if (!QTest::qWaitForWindowActive(window,2000)) return false;
    QSignalSpy saved(&store,&DeskStore::attachmentsStaged),failed(&store,&DeskStore::attachmentsStageFailed);
    QSignalSpy denied(drop,&AttachmentDrop::rejected);
    QTest::keySequence(window,QKeySequence::Paste);
    if (!QTest::qWaitFor([&]{return !saved.isEmpty() || !failed.isEmpty() || !denied.isEmpty();},10000)) return false;
    if (!saved.isEmpty()) {
        for (const auto &id:saved.first().first().toStringList())
            if (!store.prepareAndWait(id)) return false;
    }
    return PortalTest::idle(store);
}
bool PortalFixture::cleanMissing() {
    QSignalSpy notices(&store,&DeskStore::notice),failed(&store,&DeskStore::operationFailed);
    return click("deskRetentionOrganize") && click("deskCleanMissing")
        && QTest::qWaitFor([&]{return (!notices.isEmpty() || !failed.isEmpty()) && !store.portalBusy();},10000);
}
QStringList PortalFixture::ids() const {
    QStringList result; const auto rows=store.items();for (const auto &v:rows) result<<v.toMap().value("id").toString();return result;
}
