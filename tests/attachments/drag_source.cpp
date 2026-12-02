#include <QApplication>
#include <QClipboard>
#include <QCommandLineParser>
#include <QDrag>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMimeData>
#include <QMimeDatabase>
#include <QMouseEvent>
#include <QPixmap>
#include <QPushButton>
#include <QRegularExpression>
#include <QUrl>
#include <QVBoxLayout>
#include <QWidget>
#include <functional>
#include <utility>
#include <cstddef>
#include <cstring>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

namespace {
// This is a separate, visible test application, not a hook in the desktop.
bool privateDisplay()
{
    const auto match = QRegularExpression(QStringLiteral("^:([0-9]+)(?:\\.0)?$"))
                           .match(qEnvironmentVariable("DISPLAY"));
    bool ok = false;
    const qint64 pid = qEnvironmentVariable("GXDE_ATTACHMENT_XVFB_PID").toLongLong(&ok);
    if (!match.hasMatch() || !ok || pid <= 1)
        return false;
    const QString proc = QStringLiteral("/proc/%1/exe").arg(pid);
    if (QFileInfo(QFileInfo(proc).symLinkTarget()).fileName() != QStringLiteral("Xvfb"))
        return false;
    const QByteArray address = "/tmp/.X11-unix/X" + match.captured(1).toLatin1();
    sockaddr_un server{}; server.sun_family = AF_UNIX;
    if (address.size() + 1 > qsizetype(sizeof(server.sun_path))) return false;
    std::memcpy(server.sun_path + 1, address.constData(), size_t(address.size()));
    const int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return false;
    ucred cred{}; socklen_t length = sizeof(cred);
    const bool attested = ::connect(fd, reinterpret_cast<sockaddr *>(&server),
        socklen_t(offsetof(sockaddr_un,sun_path) + 1 + address.size())) == 0
        && ::getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&cred,&length) == 0 && cred.pid == pid && cred.uid == ::getuid();
    ::close(fd);
    return attested;
}

QByteArray readFile(const QString &path)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly))
        qFatal("Cannot read the explicitly supplied test fixture");
    return file.readAll();
}

void writeDragReceipt(const QJsonObject &record)
{
    const auto bytes = QJsonDocument(record).toJson(QJsonDocument::Compact) + '\n';
    QFile out;
    if (!out.open(stdout, QIODevice::WriteOnly) || out.write(bytes) != bytes.size() || !out.flush())
        qFatal("Cannot record the external QDrag transaction");
}

class DragButton final : public QPushButton
{
public:
    DragButton(const QString &title, std::function<QMimeData *()> payload,
               const QPixmap &preview, QLabel *status, QWidget *parent, bool report = false)
        : QPushButton(title, parent), m_payload(std::move(payload)),
          m_preview(preview), m_status(status), m_report(report)
    {
        setAccessibleName(title);
        setMinimumHeight(54);
    }

protected:
    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton)
            m_start = event->position().toPoint();
        QPushButton::mousePressEvent(event);
    }

    void mouseMoveEvent(QMouseEvent *event) override
    {
        if (!(event->buttons() & Qt::LeftButton)
            || (event->position().toPoint() - m_start).manhattanLength()
                   < QApplication::startDragDistance()) {
            QPushButton::mouseMoveEvent(event);
            return;
        }
        // QDrag owns the MIME payload. Xdnd can request selection data after exec returns;
        // let Qt retire the heap object on transaction completion, never on stack unwinding.
        auto *drag = new QDrag(this);
        drag->setMimeData(m_payload());
        drag->setPixmap(m_preview);
        drag->setHotSpot(QPoint(8, 8));
        if (m_report) {
            QJsonArray urls;
            for (const auto &url : drag->mimeData()->urls())
                urls.append(url.toString(QUrl::FullyEncoded));
            writeDragReceipt({{"event", "drag-started"}, {"sourcePid", QCoreApplication::applicationPid()},
                              {"formats", QJsonArray::fromStringList(drag->mimeData()->formats())}, {"urls", urls}});
        }
        const auto result = drag->exec(Qt::CopyAction, Qt::CopyAction);
        setDown(false);
        if (result == Qt::CopyAction)
            m_status->setText(QStringLiteral("已复制：%1").arg(++m_copies));
        else
            m_status->setText(QStringLiteral("拖放未接收"));
        if (m_report)
            writeDragReceipt({{"event", "drag-finished"}, {"sourcePid", QCoreApplication::applicationPid()},
                              {"dropAction", result == Qt::CopyAction ? "copy" : result == Qt::IgnoreAction ? "ignore" : "other"},
                              {"dropActionValue", int(result)}, {"status", m_status->text()}});
    }

private:
    std::function<QMimeData *()> m_payload;
    QPixmap m_preview;
    QLabel *m_status;
    QPoint m_start;
    int m_copies = 0;
    bool m_report;
};
}

int main(int argc, char **argv)
{
    if (!privateDisplay())
        qFatal("Refusing to open the drag source outside the attested private Xvfb");
    QApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("gxde-attachment-drag-source"));
    if (argc == 2 && QByteArray(argv[1]) == "--read-clipboard") {
        QFile out;
        if (!out.open(stdout, QIODevice::WriteOnly)) return 1;
        const auto bytes = QApplication::clipboard()->text().toUtf8();
        return out.write(bytes) == bytes.size() && out.flush() ? 0 : 1;
    }
    if (argc == 2 && QByteArray(argv[1]) == "--clear-clipboard") {
        QApplication::clipboard()->clear();
        QGuiApplication::sync();
        return 0;
    }
    const QByteArray option = argc > 1 ? QByteArray(argv[1]) : QByteArray();
    if (argc == 2 && option == "--read-copy") {
        const auto *mime = QApplication::clipboard()->mimeData();
        if (!mime) return 1;
        QJsonArray urls;
        for (const auto &url : mime->urls()) urls.append(url.toString(QUrl::FullyEncoded));
        QJsonObject report{{"text", mime->text()}, {"urls", urls}, {"hasImage", mime->hasImage()},
                           {"formats", QJsonArray::fromStringList(mime->formats())}};
        if (mime->hasFormat(QStringLiteral("image/png")))
            report.insert("png", QString::fromLatin1(mime->data(QStringLiteral("image/png")).toBase64()));
        const auto bytes = QJsonDocument(report).toJson(QJsonDocument::Compact);
        QFile out;
        return out.open(stdout, QIODevice::WriteOnly) && out.write(bytes) == bytes.size() && out.flush() ? 0 : 1;
    }
    if (argc == 2 && option == "--read-image-only") {
        const auto *mime = QApplication::clipboard()->mimeData();
        if (!mime || mime->hasText() || mime->hasUrls() || !mime->hasFormat("image/png")) return 2;
        const QByteArray bytes = mime->data("image/png");
        QFile out;
        return !bytes.isEmpty() && out.open(stdout, QIODevice::WriteOnly)
            && out.write(bytes) == bytes.size() && out.flush() ? 0 : 1;
    }
    if (argc == 3 && (option == "--offer-text" || option == "--offer-png" || option == "--offer-pixels" || option == "--offer-file")) {
        const QString path = QString::fromLocal8Bit(argv[2]);
        if (option == "--offer-file") {
            const QFileInfo file(path);
            if (!file.isFile()) return 1;
            auto *mime = new QMimeData;
            mime->setUrls({QUrl::fromLocalFile(file.absoluteFilePath())});
            QApplication::clipboard()->setMimeData(mime);
        } else if (option == "--offer-text") {
            const auto bytes = readFile(path);
            if (bytes.isEmpty() || !bytes.isValidUtf8()) return 1;
            QApplication::clipboard()->setText(QString::fromUtf8(bytes));
        } else if (option == "--offer-pixels") {
            const QImage image = QImage::fromData(readFile(path), "PNG");
            if (image.isNull()) return 1;
            QApplication::clipboard()->setImage(image);
        } else {
            auto *mime = new QMimeData;
            mime->setData("image/png", readFile(path));
            QApplication::clipboard()->setMimeData(mime);
        }
        QGuiApplication::sync();
        QFile out;
        if (!QApplication::clipboard()->ownsClipboard() || !out.open(stdout, QIODevice::WriteOnly)
            || out.write("ready\n", 6) != 6 || !out.flush()) return 1;
        return app.exec(); // Answer X11 selection requests until the driver finishes pasting.
    }
    if (argc == 3 && option == "--drag-file") {
        const QFileInfo info(QString::fromLocal8Bit(argv[2]));
        if (!info.isFile() || !info.isReadable()) return 1;
        const QUrl file = QUrl::fromLocalFile(info.absoluteFilePath());
        QWidget window;
        window.setWindowTitle(QStringLiteral("W4 attachment drag source"));
        window.setAccessibleName(QStringLiteral("独立附件来源窗口"));
        window.resize(350, 470);
        auto *layout = new QVBoxLayout(&window);
        layout->addWidget(new QLabel(QStringLiteral("独立进程 · 真实 QDrag · 仅文件 URI"), &window));
        auto *name = new QLabel(info.fileName(), &window);
        name->setTextFormat(Qt::PlainText);
        layout->addWidget(name);
        auto *status = new QLabel(QStringLiteral("等待真实拖放"), &window);
        layout->addWidget(new DragButton(QStringLiteral("拖入原始文件"), [file] {
            auto *mime = new QMimeData;
            mime->setUrls({file}); // No text, byte payload, or Host-declared mediaType accompanies the URI.
            return mime;
        }, QPixmap(), status, &window, true));
        layout->addWidget(status);
        window.show();
        const QMimeDatabase database;
        writeDragReceipt({{"event", "source-ready"}, {"sourcePid", QCoreApplication::applicationPid()},
                          {"fileUrl", file.toString(QUrl::FullyEncoded)}, {"byteLength", info.size()},
                          {"osMime", QJsonObject{
                              {"default", database.mimeTypeForFile(info).name()},
                              {"content", database.mimeTypeForFile(info, QMimeDatabase::MatchContent).name()},
                              {"extension", database.mimeTypeForFile(info, QMimeDatabase::MatchExtension).name()}}}});
        return app.exec();
    }
    QCommandLineParser parser;
    parser.addHelpOption();
    parser.addOptions({
        {"png", "Canonical PNG, read without re-encoding", "path"},
        {"text", "Canonical UTF-8 text, read without trimming", "path"},
        {"file", "Test-owned PNG offered as a file URI", "path"},
    });
    parser.process(app);
    for (const auto &option : {"png", "text", "file"}) {
        if (!parser.isSet(option) || !QFileInfo(parser.value(option)).isFile())
            parser.showHelp(2);
    }
    const QByteArray png = readFile(parser.value("png"));
    const QByteArray text = readFile(parser.value("text"));
    const QImage image = QImage::fromData(png, "PNG");
    if (image.isNull() || QString::fromUtf8(text).toUtf8() != text)
        qFatal("The supplied canonical fixtures are not PNG and UTF-8");
    const QPixmap pixmap = QPixmap::fromImage(image).scaled(96, 72, Qt::KeepAspectRatio,
                                                         Qt::FastTransformation);
    const QUrl file = QUrl::fromLocalFile(QFileInfo(parser.value("file")).absoluteFilePath());

    QWidget window;
    window.setWindowTitle(QStringLiteral("W4 attachment drag source"));
    window.setAccessibleName(QStringLiteral("独立附件来源窗口"));
    window.resize(350, 470);
    auto *layout = new QVBoxLayout(&window);
    auto *heading = new QLabel(QStringLiteral("独立进程 · 真实 QDrag"), &window);
    layout->addWidget(heading);
    auto *picture = new QLabel(&window);
    picture->setPixmap(pixmap);
    picture->setAccessibleName(QStringLiteral("来源 PNG"));
    layout->addWidget(picture);
    auto *originalText = new QLabel(QString::fromUtf8(text), &window);
    originalText->setTextFormat(Qt::PlainText);
    originalText->setWordWrap(true);
    originalText->setAccessibleName(QStringLiteral("来源原文"));
    layout->addWidget(originalText);
    auto *status = new QLabel(QStringLiteral("等待真实拖放"), &window);
    layout->addWidget(new DragButton(QStringLiteral("拖入原图和文字"), [&png, &text, file] {
        auto *mime = new QMimeData;
        mime->setUrls({file});
        mime->setData(QStringLiteral("image/png"), png);
        mime->setData(QStringLiteral("text/plain"), text);
        return mime;
    }, pixmap, status, &window));
    layout->addWidget(status);
    window.show();
    return app.exec();
}
