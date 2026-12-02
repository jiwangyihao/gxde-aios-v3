#include "isolation.h"
#include "samples.h"

#include <QCryptographicHash>
#include <QDir>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFile>
#include <QGuiApplication>
#include <QHash>
#include <QImage>
#include <QImageWriter>
#include <QJsonParseError>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QScreen>
#include <QSGRendererInterface>
#include <QSocketNotifier>
#include <QTemporaryDir>
#include <QTimer>
#include <QtWaylandCompositor/QWaylandBufferRef>
#include <QtWaylandCompositor/QWaylandClient>
#include <QtWaylandCompositor/QWaylandDrag>
#include <QtWaylandCompositor/QWaylandOutputMode>
#include <QtWaylandCompositor/QWaylandPointer>
#include <QtWaylandCompositor/QWaylandQuickCompositor>
#include <QtWaylandCompositor/QWaylandQuickItem>
#include <QtWaylandCompositor/QWaylandQuickOutput>
#include <QtWaylandCompositor/QWaylandSeat>
#include <QtWaylandCompositor/QWaylandView>
#include <QtWaylandCompositor/QWaylandXdgShell>
#include <algorithm>
#include <cerrno>
#include <cstdlib>
#include <functional>

namespace {

// This view observes commits, not data offers. It is never used to paint an image.
class CommitView final : public QWaylandView {
public:
    CommitView(QWaylandSurface *surface, QObject *parent)
        : QWaylandView(nullptr, parent)
    {
        setSurface(surface);
        connect(surface, &QWaylandSurface::offsetForNextFrame, this,
                [this](const QPoint &offset) { attachOffset += offset; });
    }

    void bufferCommitted(const QWaylandBufferRef &buffer, const QRegion &damage) override
    {
        QWaylandView::bufferCommitted(buffer, damage);
        committed = buffer;
        ++commits;
        advance();
    }

    QWaylandBufferRef committed;
    QPoint attachOffset;
    int commits = 0;
};

QString imageHash(const QImage &image)
{
    QCryptographicHash hash(QCryptographicHash::Sha256);
    for (int y = 0; y < image.height(); ++y)
        hash.addData(QByteArrayView(reinterpret_cast<const char *>(image.constScanLine(y)),
                                   image.width() * 4));
    return QString::fromLatin1(hash.result().toHex());
}

QJsonObject dimensions(const QSize &size)
{
    return {{"width", size.width()}, {"height", size.height()}};
}

QJsonObject pngEvidence(const QImage &image, const QString &caseName, const QString &kind)
{
    const QString path = QStringLiteral("/evidence/") + caseName + '-' + kind + ".png";
    QImageWriter writer(path, "png");
    const bool saved = !image.isNull() && writer.write(image);
    return {{"path", saved ? QJsonValue(path) : QJsonValue(QJsonValue::Null)},
            {"saved", saved},
            {"error", saved ? QString() : image.isNull() ? QStringLiteral("no image captured")
                                                         : writer.errorString()}};
}

void publishCaseEvidence(QJsonObject record, const QString &caseName)
{
    const QString path = QStringLiteral("/evidence/") + caseName + "-preview.json";
    QFile file(path);
    const auto bytes = QJsonDocument(record).toJson(QJsonDocument::Indented);
    const bool saved = file.open(QIODevice::WriteOnly | QIODevice::Truncate) &&
                       file.write(bytes) == bytes.size() && file.flush();
    record.insert("jsonEvidence", saved ? QJsonValue(path) : QJsonValue(QJsonValue::Null));
    if (!saved)
        record.insert("jsonEvidenceError", file.errorString());
    f135::publish(record);
}

struct CaseResult {
    QString name;
    QString error;
    QString presentationReason;
    QString iconHash;
    QSize iconSize;
    QJsonObject iconEvidence;
    QJsonObject outputEvidence;
    bool committedIcon = false;
    bool outputPixels = false;
    bool compositionCompared = false;
    bool colorMatched = false;
    bool measuredAbsence = false;
    bool presentationUnavailable = false;
    bool cleanCancel = false;
    QJsonObject receiver;
    bool dropRequested = false;
    bool receiptVerified = false;
};

struct SourceState {
    QJsonObject ready;
    QJsonObject preview;
    QJsonObject active;
    QJsonObject settled;
    QPointer<QWaylandSurface> surface;
    QPointer<QWaylandSurface> receiverSurface;
    qint64 receiverPid = 0;
    QString protocolError;
    int nativeStarts = 0;
};

class PreviewProbe final : public QObject {
public:
    PreviewProbe()
        : control(STDIN_FILENO, QSocketNotifier::Read, this)
    {
        window.setTitle(QStringLiteral("F135 private Qt Wayland compositor"));
        window.setColor(QColor(19, 37, 53));
        window.resize(1440, 900);
        connect(&window, &QQuickWindow::frameSwapped, this, [this] { ++frames; });
        connect(&window, &QQuickWindow::sceneGraphError, this,
                [this](QQuickWindow::SceneGraphError, const QString &message) {
                    rendererError = message;
                });
        connect(&control, &QSocketNotifier::activated, this,
                [this](QSocketDescriptor, QSocketNotifier::Type) {
                    char bytes[64];
                    const ssize_t count = ::read(STDIN_FILENO, bytes, sizeof bytes);
                    if (count == 0 || (count < 0 && errno != EINTR && errno != EAGAIN)) {
                        control.setEnabled(false);
                    } else if (count > 0) {
                        commands += QByteArray(bytes, int(count));
                        if (commands.contains("STOP"))
                            stopped = true;
                        commands = commands.right(3);
                    }
                });

        compositor.setSocketName("f135-preview-" + QByteArray::number(getpid()));
        compositor.setRetainedSelectionEnabled(false);
        compositor.setUseHardwareIntegrationExtension(false);
        connect(&compositor, &QWaylandCompositor::surfaceCreated, this,
                [this](QWaylandSurface *surface) {
                    auto *view = new CommitView(surface, &compositor);
                    observations.insert(surface, view);
                    connect(surface, &QWaylandSurface::surfaceDestroyed, this,
                            [this, surface, view] {
                                observations.remove(surface);
                                view->deleteLater();
                            });
                });

        shell = new QWaylandXdgShell(&compositor);
        shell->setParent(&compositor);
        connect(shell, &QWaylandXdgShell::toplevelCreated, this,
                [this](QWaylandXdgToplevel *top, QWaylandXdgSurface *xdg) {
                    if (!current)
                        return;
                    if (current->receiverPid && xdg->surface()->client()->processId() == current->receiverPid) {
                        if (!current->receiverSurface) {
                            current->receiverSurface = xdg->surface();
                            receiverItem->setSurface(xdg->surface());
                            receiverItem->setPrimary();
                            top->sendConfigure(QSize(0, 0), QList<QWaylandXdgToplevel::State>{});
                        }
                        return;
                    }
                    if (current->surface)
                        return;
                    current->surface = xdg->surface();
                    sourceItem->setSurface(current->surface);
                    sourceItem->setPrimary();
                    top->sendConfigure(QSize(0, 0),
                                       QList<QWaylandXdgToplevel::State>{QWaylandXdgToplevel::ActivatedState});
                });
        output = new QWaylandQuickOutput(&compositor, &window);
        output->setParent(&compositor);
        output->setSizeFollowsWindow(true);
        output->setScaleFactor(1);
        output->addMode(QWaylandOutputMode(window.size(), 60000), true);
        output->setCurrentMode(output->modes().first());
        compositor.setDefaultOutput(output);

        sourceItem = new QWaylandQuickItem(window.contentItem());
        sourceItem->setOutput(output);
        sourceItem->setPosition(QPointF(40, 40));
        sourceItem->setInputEventsEnabled(false);
        receiverItem = new QWaylandQuickItem(window.contentItem());
        receiverItem->setOutput(output);
        receiverItem->setInputEventsEnabled(false);
        iconItem = new QWaylandQuickItem(window.contentItem());
        iconItem->setOutput(output);
        iconItem->setInputEventsEnabled(false);
        iconItem->setSmooth(false);
        iconItem->setZ(100);
        iconItem->setPaintEnabled(false);

        window.show();
        compositor.create();
        seat = compositor.defaultSeat();
        if (seat) {
            connect(seat->drag(), &QWaylandDrag::dragStarted, this, [this] {
                if (current)
                    ++current->nativeStarts;
            });
        }
    }

    ~PreviewProbe() override
    {
        current = nullptr;
        sourceItem->setSurface(nullptr);
        receiverItem->setSurface(nullptr);
        iconItem->setSurface(nullptr);
    }

    bool usable() const
    {
        return compositor.isCreated() && seat && seat->pointer() && seat->drag();
    }

    bool wasStopped() const { return stopped; }

    CaseResult run(const QByteArray &caseName)
    {
        CaseResult result;
        result.name = QString::fromLatin1(caseName);
        const bool delivery = caseName == "accept-pinned";
        SourceState state;
        current = &state;
        QTemporaryDir profile(QStringLiteral("/tmp/f135-wayland-profile-XXXXXX"));
        QProcess source;
        source.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        QByteArray pending;
        QString processError;
        bool pressed = false;
        uint pressSerial = 0;
        bool cancelSent = false;
        bool compositorCancel = false;
        bool forcedExit = false;
        QPointer<QWaylandSurface> originResource;
        QPointer<QWaylandSurface> iconResource;
        bool originResourceReleased = false;
        bool iconResourceReleased = false;

        connect(&source, &QProcess::errorOccurred, this, [&](QProcess::ProcessError) {
            processError = source.errorString();
        });
        connect(&source, &QProcess::readyReadStandardOutput, this, [&] {
            pending += source.readAllStandardOutput();
            qsizetype newline;
            while ((newline = pending.indexOf('\n')) >= 0) {
                const auto line = pending.left(newline);
                pending.remove(0, newline + 1);
                QJsonParseError error;
                const auto document = QJsonDocument::fromJson(line, &error);
                if (error.error != QJsonParseError::NoError || !document.isObject()) {
                    state.protocolError = QStringLiteral("non-JSON source stdout");
                    continue;
                }
                const auto record = document.object();
                f135::publish({{"e", "wayland-source"}, {"case", result.name}, {"record", record}});
                const auto event = record.value("e").toString();
                if (event == "ready") state.ready = record;
                else if (event == "preview") state.preview = record;
                else if (event == "active") state.active = record;
                else if (event == "settled") state.settled = record;
            }
        });

        do {
            if (!profile.isValid()) {
                result.error = QStringLiteral("cannot create private per-case profile");
                break;
            }
            auto environment = QProcessEnvironment::systemEnvironment();
            for (const auto &entry : {qMakePair("XDG_CONFIG_HOME", "config"),
                                      qMakePair("XDG_DATA_HOME", "data"),
                                      qMakePair("XDG_CACHE_HOME", "cache")}) {
                const auto path = profile.path() + '/' + QString::fromLatin1(entry.second);
                if (!QDir().mkpath(path))
                    result.error = QStringLiteral("cannot create private XDG directory");
                environment.insert(QString::fromLatin1(entry.first), path);
            }
            if (!result.error.isEmpty())
                break;
            environment.remove("DISPLAY");
            environment.remove("WAYLAND_SOCKET");
            environment.insert("QT_QPA_PLATFORM", "wayland");
            environment.insert("WAYLAND_DISPLAY", QString::fromLatin1(compositor.socketName()));
            environment.insert("QT_WAYLAND_SHELL_INTEGRATION", "xdg-shell");
            environment.insert("QT_WAYLAND_DISABLE_WINDOWDECORATION", "1");
            environment.insert("QT_QUICK_BACKEND", "software");
            environment.insert("QSG_RENDER_LOOP", "basic");
            environment.insert("QT_OPENGL", "software");
            environment.insert("LIBGL_ALWAYS_SOFTWARE", "1");
            environment.insert("QT_SCALE_FACTOR", "1");
            source.setProcessEnvironment(environment);
            source.start(QStringLiteral("/w5/source"), {result.name});
            waitUntil([&] {
                return (!state.ready.isEmpty() && state.surface && state.surface->hasContent()) ||
                       !processError.isEmpty() || !state.protocolError.isEmpty() ||
                       source.state() == QProcess::NotRunning;
            }, 5000);
            if (stopped || state.ready.isEmpty() || !state.surface || !state.surface->hasContent()) {
                result.error = stopped ? QStringLiteral("STOP before source mapped")
                                       : QStringLiteral("source did not report ready on a mapped xdg_toplevel");
                break;
            }
            if (!state.protocolError.isEmpty()) {
                result.error = state.protocolError;
                break;
            }
            const auto size = QSize(state.ready.value("width").toInt(), state.ready.value("height").toInt());
            const QPointF handle(state.ready.value("hx").toDouble(), state.ready.value("hy").toDouble());
            auto *sourceCommit = observations.value(state.surface);
            if (size.isEmpty() || !QRectF(QPointF(), size).contains(handle) ||
                state.surface->destinationSize() != size || !sourceCommit ||
                !sourceCommit->committed.isSharedMemory() ||
                state.surface->client()->processId() != source.processId()) {
                result.error = QStringLiteral("reported handle lacks matching ordinary source-owned wl_shm surface");
                break;
            }
            originResource = state.surface;
            connect(originResource, &QWaylandSurface::surfaceDestroyed, &source,
                    [&] { originResourceReleased = true; });
            window.resize(size.width() + 512, std::max(800, size.height() + 128));
            if (!waitUntil([&] { return window.isExposed(); }, 1000)) {
                result.error = QStringLiteral("private nested output is not exposed");
                break;
            }
            seat->setKeyboardFocus(state.surface);
            seat->sendMouseMoveEvent(sourceItem->view(), handle, sourceItem->mapToScene(handle));
            pause(60);
            if (stopped || seat->mouseFocus() != sourceItem->view() || !seat->pointer()->focusResource()) {
                result.error = QStringLiteral("source has no real seat pointer focus");
                break;
            }
            // The public pointer API issues the actual wl_pointer.button serial used by Qt's QDrag.
            pressSerial = seat->pointer()->sendMousePressEvent(Qt::LeftButton);
            pressed = seat->pointer()->isButtonPressed();
            pause(60);
            if (!pressed || pressSerial == 0) {
                result.error = QStringLiteral("seat did not issue a pressed-button serial");
                break;
            }
            for (const QPointF delta : {QPointF(16, 0), QPointF(48, 8), QPointF(80, 16)}) {
                const QPointF position = handle + delta;
                seat->sendMouseMoveEvent(sourceItem->view(), position, sourceItem->mapToScene(position));
                pause(40);
                if (state.nativeStarts || stopped)
                    break;
            }
            waitUntil([&] {
                return (state.nativeStarts > 0 && !state.active.isEmpty()) ||
                       !state.protocolError.isEmpty() || source.state() == QProcess::NotRunning;
            }, 3000);
            if (stopped || state.nativeStarts != 1 || state.active.isEmpty() ||
                seat->drag()->origin() != state.surface) {
                result.error = QStringLiteral("reported handle did not start the real source's native Wayland drag");
                break;
            }
            if (!state.preview.value("pixmapNull").isBool() || !state.active.value("pixmapNull").isBool()) {
                result.error = QStringLiteral("source omitted application pixmap metadata before or inside exec");
                break;
            }
            f135::publish({{"e", "wayland-gesture"}, {"case", result.name},
                           {"compositor", "private-qt"}, {"mappedXdgToplevel", true},
                           {"sourceShm", true}, {"pressSerial", qint64(pressSerial)},
                           {"nativeStarts", state.nativeStarts}, {"originMatchesSource", true},
                           {"applicationPixmapNullBefore", state.preview.value("pixmapNull")},
                           {"applicationPixmapNullDuringExec", state.active.value("pixmapNull")}});

            // Move the held gesture over empty output, with no receiver and no data request.
            const QPointF cursor(size.width() + 232, 320);
            seat->sendMouseMoveEvent(sourceItem->view(), sourceItem->mapFromScene(cursor), cursor);
            seat->drag()->dragMove(nullptr, QPointF());
            pause(80);
            const bool committed = waitUntil([&] {
                auto *icon = seat->drag()->icon();
                auto *view = observations.value(icon);
                return icon && icon->hasContent() && view && view->committed.hasContent();
            }, 2000);
            if (!committed || stopped) {
                result.error = QStringLiteral("QWaylandDrag::icon has no committed content");
                break;
            }
            auto *icon = seat->drag()->icon();
            auto *view = observations.value(icon);
            const QWaylandBufferRef buffer = view->committed;
            if (icon == state.surface || icon->client() != state.surface->client() ||
                !buffer.isSharedMemory() || buffer.size().isEmpty()) {
                result.error = QStringLiteral("native drag icon is not a distinct source-owned wl_shm buffer");
                break;
            }
            iconResource = icon;
            connect(iconResource, &QWaylandSurface::surfaceDestroyed, &source,
                    [&] { iconResourceReleased = true; });
            const QImage pixels = buffer.image().convertToFormat(QImage::Format_ARGB32_Premultiplied);
            if (pixels.isNull() || pixels.size() != buffer.size() || icon->bufferSize() != buffer.size()) {
                result.error = QStringLiteral("committed native icon buffer cannot be read at its reported size");
                break;
            }
            result.committedIcon = true;
            result.iconHash = imageHash(pixels);
            result.iconSize = pixels.size();
            result.iconEvidence = {{"e", "wayland-icon"}, {"case", result.name},
                {"compositor", "private-qt"}, {"api", "QWaylandDrag::icon"},
                {"hasContent", icon->hasContent()}, {"visible", seat->drag()->visible()},
                {"commits", view->commits}, {"wlShm", true},
                {"buffer", dimensions(buffer.size())},
                {"destination", dimensions(icon->destinationSize())},
                {"bufferScale", icon->bufferScale()},
                {"role", icon->role() ? QString::fromLatin1(icon->role()->name()) : QString()},
                {"sha256Argb32Premultiplied", result.iconHash},
                {"publicInputSha256", QString::fromLatin1(QCryptographicHash::hash(
                    f135::sample(caseName), QCryptographicHash::Sha256).toHex())},
                {"inputProvenance", "staged samples.h CASE; no data-offer read"},
                {"committedBufferPng", pngEvidence(pixels, result.name, "icon")}};
            f135::publish(result.iconEvidence);
            present(result, icon, view, buffer, pixels);
            if (delivery && result.error.isEmpty()) {
                const auto matchesIcon = [&](const QJsonObject &record) {
                    const QImage image(record.value("previewFile").toString());
                    return record.value("sameDrag").toBool() && !image.isNull() &&
                           image.convertToFormat(QImage::Format_ARGB32_Premultiplied) == pixels;
                };
                const bool linked = result.outputPixels && matchesIcon(state.preview) && matchesIcon(state.active) &&
                    state.active.value("insideNativeExec").toBool() && state.active.value("id") == state.ready.value("id") &&
                    state.active.value("dragObject") == state.preview.value("dragObject");
                result.outputEvidence.insert("sourceAndOutputLinked", linked);
                if (!linked)
                    result.error = QStringLiteral("visible native icon does not match this selected source before and inside exec");
                else
                    deliver(result, state, environment, source.processId(), icon, view->attachOffset, size, pressed);
            }
        } while (false);

        // Try the real source's QDrag::cancel first. Some Wayland QPAs cannot implement it;
        // in that case the actual compositor cancels the data-device drag, without dropping.
        if (source.state() == QProcess::Running && !state.active.isEmpty() && state.settled.isEmpty()) {
            cancelSent = source.write("c", 1) == 1;
            waitUntil([&] { return !state.settled.isEmpty() || source.state() == QProcess::NotRunning; },
                      600, false);
        }
        if (source.state() == QProcess::Running && !state.active.isEmpty() && state.settled.isEmpty()) {
            compositorCancel = true;
            seat->drag()->cancelDrag();
            waitUntil([&] { return !state.settled.isEmpty() || source.state() == QProcess::NotRunning; },
                      1500, false);
        }
        if (pressed)
            seat->sendMouseReleaseEvent(Qt::LeftButton);
        receiverItem->setSurface(nullptr);
        iconItem->setPaintEnabled(false);
        iconItem->setSurface(nullptr);
        sourceItem->setSurface(nullptr);
        source.closeWriteChannel();
        if (!waitUntil([&] { return source.state() == QProcess::NotRunning; }, 2000, false)) {
            forcedExit = true;
            source.terminate();
            if (!waitUntil([&] { return source.state() == QProcess::NotRunning; }, 500, false)) {
                source.kill();
                waitUntil([&] { return source.state() == QProcess::NotRunning; }, 500, false);
            }
        }
        // Process exit and the compositor's socket-disconnect event are separate events.
        // Drain the latter before inspecting native drag resources or starting the next client.
        const bool clientDisconnected = waitUntil([&] { return compositor.clients().isEmpty(); }, 1000, false);
        const auto finished = state.settled.value("finished");
        const bool retained = !state.settled.isEmpty() && state.settled.value("kept").toBool() &&
            state.settled.value("guardKept").toBool() &&
            state.settled.value("id") == state.ready.value("id") &&
            state.settled.value("guard") == state.ready.value("guard") &&
            state.settled.value("pinned") == state.ready.value("pinned") &&
            state.settled.value("count") == state.ready.value("count");
        const bool originGone = originResourceReleased || originResource.isNull();
        const bool iconGone = iconResourceReleased || iconResource.isNull();
        result.cleanCancel = (cancelSent || compositorCancel) && !forcedExit && retained && clientDisconnected &&
            (finished.isNull() || (finished.isBool() && !finished.toBool())) &&
            source.exitStatus() == QProcess::NormalExit && source.exitCode() == 0 &&
            originGone && iconGone && !seat->pointer()->isButtonPressed();
        // QWaylandDrag's icon/origin accessors describe a drag, not a resource-lifetime
        // guarantee after cancellation. Observe native destruction while those objects live.
        const QJsonObject cleanup{{"sourceSettled", !state.settled.isEmpty()},
            {"recordsRetained", retained}, {"finished", finished},
            {"sourceNormalExit", source.exitStatus() == QProcess::NormalExit},
            {"sourceExitCode", source.exitCode()}, {"clientDisconnected", clientDisconnected},
            {"iconResourceReleased", iconGone}, {"originResourceReleased", originGone},
            {"pointerReleased", !seat->pointer()->isButtonPressed()}};
        if (result.error.isEmpty() && !state.protocolError.isEmpty())
            result.error = state.protocolError;
        if (result.error.isEmpty() && delivery) {
            if (!result.receiptVerified || state.nativeStarts != 1 || cancelSent || compositorCancel ||
                !state.ready.value("pinned").toBool() || !retained || !clientDisconnected || !originGone || !iconGone ||
                seat->pointer()->isButtonPressed() || forcedExit || source.exitStatus() != QProcess::NormalExit || source.exitCode())
                result.error = QStringLiteral("one drop, pinned source retention or native cleanup not established");
        } else if (result.error.isEmpty() && !result.cleanCancel) {
            result.error = QStringLiteral("native source cancellation/EOF cleanup was not clean");
        }
        publishCaseEvidence({{"e", "wayland-case"}, {"case", result.name},
            {"committedIcon", result.committedIcon}, {"outputPixels", result.outputPixels},
            {"compositionCompared", result.compositionCompared}, {"colorMatched", result.colorMatched},
            {"measuredAbsence", result.measuredAbsence}, {"positiveF135", delivery && result.error.isEmpty() && result.receiptVerified},
            {"presentationUnavailable", result.presentationUnavailable},
            {"presentationReason", result.presentationReason},
            {"cancelSent", cancelSent}, {"cleanCancel", result.cleanCancel},
            {"cancelMethod", compositorCancel ? "QWaylandDrag::cancelDrag + seat release"
                                             : cancelSent ? "source QDrag::cancel + seat release" : "none"},
            {"compositorCancelRequired", compositorCancel}, {"forcedChildExit", forcedExit},
            {"cleanup", cleanup}, {"sourceReady", state.ready}, {"sourcePreview", state.preview},
            {"sourceActive", state.active}, {"sourceSettled", state.settled},
            {"processError", processError}, {"error", result.error},
            {"icon", result.iconEvidence}, {"output", result.outputEvidence},
            {"pressSerial", qint64(pressSerial)}, {"nativeStarts", state.nativeStarts}, {"receiver", result.receiver},
            {"dataOfferReads", delivery ? result.receiver.value("summary").toObject().value("reads") : QJsonValue(0)},
            {"dropRequested", result.dropRequested}}, result.name);
        current = nullptr;
        return result;
    }

private:
    bool waitUntil(const std::function<bool()> &predicate, int milliseconds, bool honorStop = true)
    {
        if (predicate())
            return true;
        if (honorStop && stopped)
            return false;
        QEventLoop loop;
        QTimer tick;
        QTimer deadline;
        tick.setInterval(10);
        deadline.setSingleShot(true);
        connect(&tick, &QTimer::timeout, &loop, [&] {
            if (predicate() || (honorStop && stopped))
                loop.quit();
        });
        connect(&deadline, &QTimer::timeout, &loop, &QEventLoop::quit);
        tick.start();
        deadline.start(milliseconds);
        loop.exec();
        return predicate();
    }

    void pause(int milliseconds)
    {
        QElapsedTimer elapsed;
        elapsed.start();
        waitUntil([&] { return elapsed.elapsed() >= milliseconds; }, milliseconds + 30);
    }

    void deliver(CaseResult &result, SourceState &state, const QProcessEnvironment &env, qint64 sourcePid,
                 QWaylandSurface *icon, const QPoint &offset, const QSize &sourceSize, bool &pressed)
    {
        QProcess sink;
        sink.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        sink.setProcessEnvironment(env); // Wayland only: the incoming offer comes from the native seat.
        bool wireError = false;
        connect(&sink, &QProcess::readyReadStandardOutput, &sink, [&] {
            while (sink.canReadLine()) {
                const auto record = QJsonDocument::fromJson(sink.readLine()).object();
                const auto event = record.value("e").toString();
                f135::publish({{"e", "wayland-receiver"}, {"case", result.name}, {"record", record}});
                if ((event != "ready" && event != "hover" && event != "drop" && event != "summary") ||
                    result.receiver.contains(event)) wireError = true;
                result.receiver.insert(event, record);
            }
        });
        sink.start(QStringLiteral("/w5/sink"), {result.name});
        if (!sink.waitForStarted(1500)) {
            result.error = QStringLiteral("independent receiver did not start: ") + sink.errorString();
            return;
        }
        state.receiverPid = sink.processId();
        result.receiver.insert("pid", state.receiverPid);
        result.receiver.insert("sourcePid", sourcePid);
        const auto close = qScopeGuard([&] {
            sink.closeWriteChannel();
            if (!waitUntil([&] { return sink.state() == QProcess::NotRunning; }, 1500, false)) {
                sink.kill();
                sink.waitForFinished(500);
            }
            const bool normal = sink.exitStatus() == QProcess::NormalExit && sink.exitCode() == 0;
            result.receiver.insert("normalExit", normal);
            if ((!normal || wireError) && result.error.isEmpty()) result.error = QStringLiteral("receiver did not exit cleanly");
        });
        receiverItem->setPosition(QPointF(sourceSize.width() + 80, 30));
        const auto living = [&] { return !wireError && !stopped && sink.state() == QProcess::Running; };
        waitUntil([&] { return !living() || (result.receiver.contains("ready") && state.receiverSurface &&
            receiverItem->view()->currentBuffer().hasContent() && state.receiverSurface->hasContent()); }, 3000);
        auto *target = state.receiverSurface.data();
        const auto ready = result.receiver.value("ready").toObject();
        if (!living() || !target || !state.surface || target->client() == state.surface->client() ||
            target->client()->processId() != state.receiverPid || sourcePid == state.receiverPid ||
            receiverItem->surface() != target || !receiverItem->view()->currentBuffer().hasContent() ||
            target->destinationSize() != QSize(ready.value("width").toInt(), ready.value("height").toInt())) {
            result.error = QStringLiteral("no distinct, painted Wayland xdg_toplevel at receiver-reported geometry");
            return;
        }
        const auto liveDrag = [&] { return pressed && seat->pointer()->isButtonPressed() && state.nativeStarts == 1 &&
            state.settled.isEmpty() && seat->drag()->origin() == state.surface && seat->drag()->icon() == icon; };
        const QPointF local(100, 140);
        const QPointF scene = receiverItem->mapToScene(local);
        if (!receiverItem->contains(local) || !QRectF(QPointF(), window.size()).contains(scene) || !liveDrag()) {
            result.error = QStringLiteral("same pressed native drag does not reach the mapped receiver");
            return;
        }
        seat->sendMouseMoveEvent(sourceItem->view(), sourceItem->mapFromScene(scene), scene);
        iconItem->setPosition(scene + offset);
        seat->drag()->dragMove(target, local); // sends a native data-device offer, never a QDropEvent
        waitUntil([&] { return !living() || result.receiver.contains("hover"); }, 2500);
        const auto hover = result.receiver.value("hover").toObject();
        if (!living() || !state.receiverSurface || !liveDrag() || hover.value("offered").toString() != "text/plain" ||
            !hover.value("willing").toBool() || hover.value("reads").toInt(-1) != 0 || result.receiver.contains("drop")) {
            result.error = QStringLiteral("independent target did not accept the text/plain offer without reading");
            return;
        }
        result.receiver.insert("mappedIndependentWaylandClient", true);
        result.dropRequested = true;
        seat->drag()->drop(); // dispatch the release to this native target; the receiver must read the offer itself
        seat->sendMouseReleaseEvent(Qt::LeftButton);
        pressed = false;
        waitUntil([&] { return !living() || (result.receiver.contains("drop") && !state.settled.isEmpty()); }, 3000);
        if (living() && sink.write("s", 1) == 1)
            waitUntil([&] { return !living() || result.receiver.contains("summary"); }, 1000);
        const auto drop = result.receiver.value("drop").toObject();
        const auto totals = result.receiver.value("summary").toObject();
        const auto expected = f135::sample(result.name.toLatin1()); // known only by the source and verifier, not sink
        const auto hash = QString::fromLatin1(QCryptographicHash::hash(expected, QCryptographicHash::Sha256).toHex());
        result.receiver.insert("expectedBase64", QString::fromLatin1(expected.toBase64()));
        result.receiver.insert("expectedSha256", hash);
        const bool byteMatch = drop.value("accepted").toBool() && drop.value("eof").toBool() &&
            drop.value("method").toString() == "wl_data_offer.receive" && drop.value("mime").toString() == "text/plain" &&
            drop.value("length").toInt(-1) == expected.size() && drop.value("sha256").toString() == hash &&
            drop.value("bytes64").toString().toLatin1() == expected.toBase64();
        result.receiver.insert("exactBytesRead", byteMatch);
        result.receiptVerified = byteMatch && living() && totals.value("enters").toInt(-1) == 1 &&
            totals.value("drops").toInt(-1) == 1 && totals.value("accepts").toInt(-1) == 1 && totals.value("reads").toInt(-1) == 1;
        if (!result.receiptVerified)
            result.error = byteMatch ? QStringLiteral("exact bytes received, but target did not attest one clean drop")
                                     : QStringLiteral("independent receiver did not read the exact public bytes to EOF");
    }

    void present(CaseResult &result, QWaylandSurface *icon, CommitView *view,
                 const QWaylandBufferRef &buffer, const QImage &pixels)
    {
        auto unavailable = [&](const QString &reason) {
            result.presentationUnavailable = true;
            result.presentationReason = reason;
        };
        if (icon->origin() != QWaylandSurface::OriginTopLeft || icon->bufferScale() != 1 ||
            icon->destinationSize() != pixels.size() || window.devicePixelRatio() != 1) {
            unavailable(QStringLiteral("output comparison requires the observed buffer's unscaled top-left geometry"));
            return;
        }
        const QPoint cursor = seat->pointer()->currentSpacePosition().toPoint();
        QPoint position = cursor + view->attachOffset;
        iconItem->setSurface(icon);
        iconItem->setPrimary();
        iconItem->setPosition(position);
        const auto offsetTracking = connect(icon, &QWaylandSurface::offsetForNextFrame, iconItem,
            [this, view, cursor](const QPoint &) { iconItem->setPosition(cursor + view->attachOffset); });
        const auto stopTrackingOffset = qScopeGuard([&] { disconnect(offsetTracking); });
        const auto redraw = [&] {
            const quint64 previousFrames = frames;
            window.update();
            return waitUntil([&] { return frames > previousFrames || !rendererError.isEmpty(); }, 1000) &&
                   rendererError.isEmpty() && !stopped;
        };
        iconItem->setPaintEnabled(true);
        if (!redraw()) {
            unavailable(QStringLiteral("private Qt Quick output did not present the icon frame: ") + rendererError);
            return;
        }
        position = iconItem->position().toPoint();
        const QRect roi(position, pixels.size());
        QScreen *screen = window.screen();
        QString captureRefusal;
        const auto captureRoi = [&]() -> QImage {
            const QRectF sourceRect(sourceItem->mapToScene(QPointF()), sourceItem->size());
            if (!QRect(QPoint(), window.size()).contains(roi) || sourceRect.intersects(QRectF(roi))) {
                captureRefusal = QStringLiteral("icon ROI leaves the owned output or overlaps the mapped source view");
                return {};
            }
            if (!screen) {
                captureRefusal = QStringLiteral("owned compositor window has no screen");
                return {};
            }
            return screen->grabWindow(window.winId(), roi.x(), roi.y(), roi.width(), roi.height())
                .toImage().convertToFormat(QImage::Format_ARGB32_Premultiplied);
        };
        const QWaylandBufferRef renderedBuffer = iconItem->view()->currentBuffer();
        const bool sameRenderedPixels = renderedBuffer == buffer ||
            (renderedBuffer.isSharedMemory() &&
             renderedBuffer.image().convertToFormat(QImage::Format_ARGB32_Premultiplied) == pixels);
        result.outputEvidence.insert("renderedBufferMatchesObservedPixels", sameRenderedPixels);
        if (!sameRenderedPixels || seat->drag()->icon() != icon) {
            unavailable(QStringLiteral("Qt Quick's rendered buffer no longer matches the observed native icon pixels"));
            return;
        }
        // Capture the presented icon first, then its baseline at exactly the same bounded ROI.
        // Neither native capture reads the source window, a root window, or a full output frame.
        const QImage after = captureRoi();
        iconItem->setPaintEnabled(false);
        const bool baselinePresented = redraw();
        const QImage before = baselinePresented ? captureRoi() : QImage();
        iconItem->setPaintEnabled(true);
        window.update();
        result.outputEvidence.insert("withoutIconPng", pngEvidence(before, result.name, "output-without-icon"));
        result.outputEvidence.insert("withIconPng", pngEvidence(after, result.name, "output-with-icon"));
        if (!baselinePresented || before.isNull() || after.isNull()) {
            unavailable(QStringLiteral("bounded owned-window icon ROI capture unavailable: ") +
                (!captureRefusal.isEmpty() ? captureRefusal : !rendererError.isEmpty() ? rendererError
                    : QStringLiteral("no baseline frame or null ROI image")));
            return;
        }
        if (before.size() != pixels.size() || after.size() != pixels.size() ||
            iconItem->size() != QSizeF(pixels.size())) {
            unavailable(QStringLiteral("owned icon ROI pixel geometry differs from committed buffer"));
            return;
        }
        int visible = 0;
        int changed = 0;
        int mismatches = 0;
        int maxChannelError = 0;
        for (int y = 0; y < pixels.height(); ++y) {
            const auto *src = reinterpret_cast<const QRgb *>(pixels.constScanLine(y));
            const auto *base = reinterpret_cast<const QRgb *>(before.constScanLine(y));
            const auto *actual = reinterpret_cast<const QRgb *>(after.constScanLine(y));
            for (int x = 0; x < pixels.width(); ++x) {
                const int alpha = qAlpha(src[x]);
                visible += alpha != 0;
                const bool pixelChanged = actual[x] != base[x];
                changed += pixelChanged;
                // Expected source-over uses only the actual committed buffer and an actual output baseline.
                const auto blend = [alpha](int foreground, int background) {
                    return foreground + (background * (255 - alpha) + 127) / 255;
                };
                const int error = std::max({
                    std::abs(qRed(actual[x]) - blend(qRed(src[x]), qRed(base[x]))),
                    std::abs(qGreen(actual[x]) - blend(qGreen(src[x]), qGreen(base[x]))),
                    std::abs(qBlue(actual[x]) - blend(qBlue(src[x]), qBlue(base[x]))),
                    std::abs(qAlpha(actual[x]) - blend(alpha, qAlpha(base[x])))});
                maxChannelError = std::max(maxChannelError, error);
                // Zero alpha cannot introduce rounding: any change contradicts measured absence.
                mismatches += alpha == 0 ? pixelChanged : error > 1;
            }
        }
        result.compositionCompared = true;
        result.colorMatched = mismatches == 0;
        result.measuredAbsence = visible == 0 && result.colorMatched;
        result.outputPixels = visible > 0 && changed > 0 && result.colorMatched;
        if (!result.colorMatched)
            result.error = QStringLiteral("rendered output pixels do not match the committed native icon");
        else if (result.measuredAbsence)
            result.presentationReason = QStringLiteral("measured absence: native icon is fully transparent and icon-region output is unchanged; no visible preview");
        else if (changed == 0)
            unavailable(QStringLiteral("committed native icon is indistinguishable from the output baseline; visible presentation is unproven"));
        const QJsonObject measurement{{"e", "wayland-output"}, {"case", result.name}, {"compositor", "private-qt"},
            {"capture", "QScreen::grabWindow(owned compositor window, bounded icon ROI)"},
            {"captureExcludesSourceView", true}, {"outputWindow", qint64(window.winId())},
            {"roi", QJsonObject{{"x", roi.x()}, {"y", roi.y()}, {"width", roi.width()}, {"height", roi.height()}}},
            {"renderer", "Qt Quick software + QWaylandQuickItem"},
            {"cursorX", cursor.x()}, {"cursorY", cursor.y()},
            {"attachOffsetX", position.x() - cursor.x()}, {"attachOffsetY", position.y() - cursor.y()},
            {"iconX", position.x()}, {"iconY", position.y()},
            {"nonzeroAlphaPixels", visible}, {"changedOutputPixels", changed},
            {"mismatchedPixels", mismatches}, {"maxChannelError", maxChannelError},
            {"compositionCompared", result.compositionCompared}, {"colorMatched", result.colorMatched},
            {"measuredAbsence", result.measuredAbsence}, {"positiveF135", false},
            {"transparentPixelTolerance", 0},
            {"roundingTolerance", 1}, {"outputPixelsMatch", result.outputPixels},
            {"separateCursorSurfacePainted", false}, {"nativeDesktopClaim", false}};
        for (auto it = measurement.begin(); it != measurement.end(); ++it)
            result.outputEvidence.insert(it.key(), it.value());
        f135::publish(result.outputEvidence);
    }

    // The observation map outlives compositor-owned surfaces and their destruction callbacks.
    QQuickWindow window;
    QHash<QWaylandSurface *, CommitView *> observations;
    QWaylandQuickCompositor compositor;
    QSocketNotifier control;
    QByteArray commands;
    QWaylandXdgShell *shell = nullptr;
    QWaylandQuickOutput *output = nullptr;
    QWaylandQuickItem *sourceItem = nullptr;
    QWaylandQuickItem *receiverItem = nullptr;
    QWaylandQuickItem *iconItem = nullptr;
    QWaylandSeat *seat = nullptr;
    SourceState *current = nullptr;
    quint64 frames = 0;
    QString rendererError;
    bool stopped = false;
};

} // namespace

int main(int argc, char **argv)
{
    // Check before any application, display, output, or Wayland initialization.
    const bool delivery = argc == 2 && QByteArray(argv[1]) == "accept-pinned";
    if (!f135::isolated() || qgetenv("QT_QPA_PLATFORM") != "xcb" || (argc != 1 && !delivery)) {
        f135::publish({{"e", "wayland-summary"}, {"error", "private F135 sandbox and known case required"}});
        return 64;
    }
    qunsetenv("WAYLAND_SOCKET");
    qunsetenv("WAYLAND_DISPLAY");
    qputenv("QT_SCALE_FACTOR", "1");
    qputenv("QT_QUICK_BACKEND", "software");
    qputenv("QSG_RENDER_LOOP", "basic");
    qputenv("QT_OPENGL", "software");
    qputenv("LIBGL_ALWAYS_SOFTWARE", "1");
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
    QGuiApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    PreviewProbe probe;
    if (!probe.usable()) {
        f135::publish({{"e", "wayland-summary"}, {"compositor", "private-qt"},
                       {"error", "installed Qt Wayland compositor/seat initialization failed"}});
        return 1;
    }
    if (delivery) {
        const auto result = probe.run("accept-pinned");
        const bool passed = result.error.isEmpty() && result.outputPixels && result.receiptVerified;
        f135::publish({{"e", "wayland-summary"}, {"suite", "F135"}, {"sameGesturePreviewAndReceipt", passed},
            {"gxdeDtkCompositorVerified", false}, {"error", result.error}, {"exitCode", passed ? 0 : 1}});
        return passed ? 0 : 1;
    }
    const auto first = probe.run("cancel");
    CaseResult second;
    if (!probe.wasStopped())
        second = probe.run("reject-enter");
    const bool compared = first.committedIcon && second.committedIcon;
    const bool clean = first.cleanCancel && second.cleanCancel;
    const bool failure = !first.error.isEmpty() || !second.error.isEmpty() || !compared || !clean;
    const bool presented = first.outputPixels && second.outputPixels;
    const int status = failure ? 1 : presented ? 0 : 2;
    f135::publish({{"e", "wayland-summary"}, {"suite", "F135"}, {"compositor", "private-qt"},
                   {"nativeSource", "/w5/source (wayland QPA, ordinary xdg_toplevel)"},
                   {"distinctStagedPublicInputs", f135::sample("cancel") != f135::sample("reject-enter")},
                   {"comparisonAvailable", compared},
                   {"sameCommittedIcon", compared ? QJsonValue(first.iconSize == second.iconSize &&
                                                               first.iconHash == second.iconHash)
                                                  : QJsonValue(QJsonValue::Null)},
                   {"committedIconsVerified", compared}, {"outputPixelsVerified", presented},
                   {"compositionCompared", first.compositionCompared && second.compositionCompared},
                   {"colorMatched", first.colorMatched && second.colorMatched},
                   {"measuredAbsence", first.measuredAbsence && second.measuredAbsence},
                   {"positiveF135", false}, {"semanticTextMatchVerified", false},
                   {"cleanCancellation", clean}, {"dataOfferReads", 0}, {"drops", 0},
                   {"gxdeDtkCompositorVerified", false},
                   {"boundary", "preview-only private Qt compositor on dummy Xvfb; no semantic text receipt or real GXDE/DTK desktop claim"},
                   {"exitCode", status}});
    return status;
}
