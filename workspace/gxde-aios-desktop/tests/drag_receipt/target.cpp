#if !defined(__linux__)
#error f035_target requires Linux
#endif

#include <QByteArray>
#include <QByteArrayView>
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSocketNotifier>
#include <QStringList>
#include <QTimer>
#include <QUrl>

#include <xcb/xcb.h>

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <memory>
#include <optional>
#include <utility>
#include <sys/stat.h>
#include <unistd.h>

namespace {

constexpr qint64 MaxFileBytes = 16 * 1024 * 1024;
constexpr uint32_t MaxPropertyBytes = 64 * 1024;
constexpr int SelectionTimeoutMs = 3000;

void publish(const QJsonObject &record)
{
    const QByteArray line = QJsonDocument(record).toJson(QJsonDocument::Compact);
    std::fwrite(line.constData(), 1, static_cast<size_t>(line.size()), stdout);
    std::fputc('\n', stdout);
    std::fflush(stdout);
}

QJsonObject record(const char *event)
{
    return {{QStringLiteral("event"), QString::fromLatin1(event)},
            {QStringLiteral("pid"), static_cast<qint64>(::getpid())}};
}

bool startupError(const char *reason)
{
    QJsonObject value = record("error");
    value.insert(QStringLiteral("reason"), QString::fromLatin1(reason));
    publish(value);
    return false;
}

class Fd final
{
public:
    explicit Fd(int value = -1) : value_(value) {}
    ~Fd() { reset(); }
    Fd(const Fd &) = delete;
    Fd &operator=(const Fd &) = delete;
    int get() const { return value_; }
    void reset(int value = -1)
    {
        if (value_ >= 0)
            ::close(value_);
        value_ = value;
    }

private:
    int value_;
};

struct FreeXcb
{
    void operator()(void *value) const { std::free(value); }
};

template<typename T>
using XcbPtr = std::unique_ptr<T, FreeXcb>;

enum class Mode { Accept, Cancel, Reject, ReadReject, NoFinish, NoRead };

std::optional<Mode> parseMode(const QString &value)
{
    if (value == QStringLiteral("accept"))
        return Mode::Accept;
    if (value == QStringLiteral("cancel"))
        return Mode::Cancel;
    if (value == QStringLiteral("reject"))
        return Mode::Reject;
    if (value == QStringLiteral("read-reject"))
        return Mode::ReadReject;
    if (value == QStringLiteral("no-finish"))
        return Mode::NoFinish;
    if (value == QStringLiteral("no-read"))
        return Mode::NoRead;
    return std::nullopt;
}

bool descendantOf(const QString &path, const QString &parent)
{
    return path.startsWith(parent + QLatin1Char('/'));
}

bool ownedDirectory(int fd)
{
    struct stat status {};
    return fd >= 0 && ::fstat(fd, &status) == 0 && S_ISDIR(status.st_mode)
        && status.st_uid == ::geteuid();
}

bool privateDisplay()
{
    const QByteArray display = qgetenv("DISPLAY");
    const QByteArray platform = qgetenv("QT_QPA_PLATFORM");
    if (display.isEmpty() || display != qgetenv("F035_PRIVATE_DISPLAY")
        || !(platform == "xcb" || platform.startsWith("xcb:"))
        || !display.startsWith(':'))
        return false;

    const qsizetype dot = display.indexOf('.');
    const QByteArray number = display.mid(1, dot < 0 ? -1 : dot - 1);
    if (number.isEmpty())
        return false;
    for (char digit : number) {
        if (digit < '0' || digit > '9')
            return false;
    }
    bool valid = false;
    if (number.toUInt(&valid) == 0 || !valid)
        return false;
    if (dot >= 0) {
        const QByteArray screen = display.mid(dot + 1);
        if (screen.isEmpty())
            return false;
        for (char digit : screen) {
            if (digit < '0' || digit > '9')
                return false;
        }
    }
    return true;
}

struct Atoms
{
    xcb_atom_t aware = XCB_ATOM_NONE;
    xcb_atom_t enter = XCB_ATOM_NONE;
    xcb_atom_t position = XCB_ATOM_NONE;
    xcb_atom_t status = XCB_ATOM_NONE;
    xcb_atom_t leave = XCB_ATOM_NONE;
    xcb_atom_t drop = XCB_ATOM_NONE;
    xcb_atom_t finished = XCB_ATOM_NONE;
    xcb_atom_t selection = XCB_ATOM_NONE;
    xcb_atom_t payload = XCB_ATOM_NONE;
    xcb_atom_t typeList = XCB_ATOM_NONE;
    xcb_atom_t copy = XCB_ATOM_NONE;
    xcb_atom_t incr = XCB_ATOM_NONE;
    xcb_atom_t transfer = XCB_ATOM_NONE;
    xcb_atom_t netName = XCB_ATOM_NONE;
    xcb_atom_t utf8 = XCB_ATOM_NONE;
    xcb_atom_t netPid = XCB_ATOM_NONE;
};

class Target final : public QObject
{
public:
    Target(QCoreApplication &application, Mode mode, QString modeName, QString casePath, QByteArray mime)
        : application_(application), mode_(mode), modeName_(std::move(modeName)),
          casePath_(QDir::cleanPath(casePath)), mime_(std::move(mime))
    {
        selectionTimer_.setSingleShot(true);
        QObject::connect(&selectionTimer_, &QTimer::timeout, this, [this] {
            if (selectionPending_)
                finish(false, "selection-timeout");
        });
    }

    ~Target() override
    {
        if (xcbNotifier_)
            xcbNotifier_->setEnabled(false);
        if (stdinNotifier_)
            stdinNotifier_->setEnabled(false);
        if (connection_) {
            if (windowAlive_)
                xcb_destroy_window(connection_, window_);
            xcb_flush(connection_);
            xcb_disconnect(connection_);
        }
    }

    bool start()
    {
        if (!privateDisplay())
            return startupError("private-xcb-display-required");
        if (!openCase())
            return false;

        int screenIndex = 0;
        connection_ = xcb_connect(nullptr, &screenIndex);
        if (!connection_ || xcb_connection_has_error(connection_))
            return startupError("xcb-connect-failed");
        xcb_screen_iterator_t screens = xcb_setup_roots_iterator(xcb_get_setup(connection_));
        for (int i = 0; i < screenIndex && screens.rem; ++i)
            xcb_screen_next(&screens);
        if (!screens.rem)
            return startupError("xcb-screen-missing");
        screen_ = screens.data;
        if (!internAtoms() || !mapWindow())
            return false;

        xcbNotifier_ = new QSocketNotifier(xcb_get_file_descriptor(connection_),
                                          QSocketNotifier::Read, this);
        QObject::connect(xcbNotifier_, &QSocketNotifier::activated, this,
                         [this] { drainXcb(); });
        stdinNotifier_ = new QSocketNotifier(STDIN_FILENO, QSocketNotifier::Read, this);
        QObject::connect(stdinNotifier_, &QSocketNotifier::activated, this,
                         [this] { readCommands(); });

        const XcbPtr<xcb_translate_coordinates_reply_t> coordinates(
            xcb_translate_coordinates_reply(connection_,
                xcb_translate_coordinates(connection_, window_, screen_->root,
                                          width_ / 2, height_ / 2), nullptr));
        if (!coordinates || !coordinates->same_screen)
            return startupError("window-coordinates-unavailable");
        QJsonObject ready = record("ready");
        ready.insert(QStringLiteral("mode"), modeName_);
        ready.insert(QStringLiteral("window"), static_cast<qint64>(window_));
        ready.insert(QStringLiteral("x"), coordinates->dst_x);
        ready.insert(QStringLiteral("y"), coordinates->dst_y);
        publish(ready);
        // Replies can already have moved events from the socket into XCB's queue.
        QTimer::singleShot(0, this, [this] { drainXcb(); });
        return true;
    }

private:
    bool openCase()
    {
        const QString lane = qEnvironmentVariable("M9_LANE");
        const QString root = qEnvironmentVariable("F035_CASE_ROOT");
        if (!QDir::isAbsolutePath(lane) || !QDir::isAbsolutePath(root)
            || !QDir::isAbsolutePath(casePath_))
            return startupError("absolute-private-case-paths-required");
        const QString canonicalLane = QFileInfo(lane).canonicalFilePath();
        const QString canonicalRoot = QFileInfo(root).canonicalFilePath();
        const QString canonicalCase = QFileInfo(casePath_).canonicalFilePath();
        if (canonicalLane.isEmpty() || canonicalRoot.isEmpty() || canonicalCase.isEmpty()
            || !descendantOf(canonicalRoot, canonicalLane + QStringLiteral("/evidence/F035"))
            || !descendantOf(canonicalCase, canonicalRoot)
            || !descendantOf(QDir::cleanPath(root), QDir::cleanPath(lane)
                             + QStringLiteral("/evidence/F035"))
            || !descendantOf(casePath_, QDir::cleanPath(root)))
            return startupError("case-outside-private-f035-root");

        const int flags = O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW;
        const Fd rootFd(::open(QFile::encodeName(canonicalRoot).constData(), flags));
        caseFd_.reset(::open(QFile::encodeName(canonicalCase).constData(), flags));
        if (!ownedDirectory(rootFd.get()) || !ownedDirectory(caseFd_.get()))
            return startupError("private-case-directory-unavailable");
        const Fd deskFd(::openat(caseFd_.get(), "desk", flags));
        originalsFd_.reset(::openat(deskFd.get(), "originals", flags));
        if (!ownedDirectory(deskFd.get()) || !ownedDirectory(originalsFd_.get()))
            return startupError("owned-originals-directory-required");

        struct stat existing {};
        if (::fstatat(caseFd_.get(), "received.bin", &existing, AT_SYMLINK_NOFOLLOW) == 0
            || errno != ENOENT)
            return startupError("received-file-must-not-exist");
        originalsPath_ = casePath_ + QStringLiteral("/desk/originals/");
        canonicalOriginalsPath_ = canonicalCase + QStringLiteral("/desk/originals/");
        return true;
    }

    bool internAtoms()
    {
        struct Request {
            const char *name;
            xcb_atom_t *destination;
            xcb_intern_atom_cookie_t cookie {};
        } requests[] = {
            {"XdndAware", &atoms_.aware}, {"XdndEnter", &atoms_.enter},
            {"XdndPosition", &atoms_.position}, {"XdndStatus", &atoms_.status},
            {"XdndLeave", &atoms_.leave}, {"XdndDrop", &atoms_.drop},
            {"XdndFinished", &atoms_.finished}, {"XdndSelection", &atoms_.selection},
            {mime_.constData(), &atoms_.payload}, {"XdndTypeList", &atoms_.typeList},
            {"XdndActionCopy", &atoms_.copy}, {"INCR", &atoms_.incr},
            {"_F035_TRANSFER", &atoms_.transfer}, {"_NET_WM_NAME", &atoms_.netName},
            {"UTF8_STRING", &atoms_.utf8}, {"_NET_WM_PID", &atoms_.netPid}
        };
        for (Request &request : requests) {
            request.cookie = xcb_intern_atom(connection_, false,
                static_cast<uint16_t>(std::strlen(request.name)), request.name);
        }
        for (Request &request : requests) {
            const XcbPtr<xcb_intern_atom_reply_t> reply(
                xcb_intern_atom_reply(connection_, request.cookie, nullptr));
            if (!reply || reply->atom == XCB_ATOM_NONE)
                return startupError("xcb-atom-intern-failed");
            *request.destination = reply->atom;
        }
        return true;
    }

    bool checked(xcb_void_cookie_t cookie)
    {
        const XcbPtr<xcb_generic_error_t> error(xcb_request_check(connection_, cookie));
        return !error && !xcb_connection_has_error(connection_);
    }

    bool mapWindow()
    {
        width_ = static_cast<uint16_t>(std::min<int>(320, screen_->width_in_pixels));
        height_ = static_cast<uint16_t>(std::min<int>(220, screen_->height_in_pixels));
        const int x = std::max(0, screen_->width_in_pixels - width_ - 24);
        const int y = std::max(0, (screen_->height_in_pixels - height_) / 2);
        window_ = xcb_generate_id(connection_);
        // An unmanaged window keeps the reported global center stable under the private WM.
        const uint32_t values[] = {screen_->white_pixel, 1,
            XCB_EVENT_MASK_STRUCTURE_NOTIFY | XCB_EVENT_MASK_PROPERTY_CHANGE};
        if (!checked(xcb_create_window_checked(connection_, screen_->root_depth, window_,
                screen_->root, static_cast<int16_t>(x), static_cast<int16_t>(y),
                width_, height_, 0, XCB_WINDOW_CLASS_INPUT_OUTPUT, screen_->root_visual,
                XCB_CW_BACK_PIXEL | XCB_CW_OVERRIDE_REDIRECT | XCB_CW_EVENT_MASK, values)))
            return startupError("xcb-window-create-failed");
        windowAlive_ = true;
        const uint32_t version = 5;
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window_, atoms_.aware,
                            XCB_ATOM_ATOM, 32, 1, &version);
        const uint32_t pid = static_cast<uint32_t>(::getpid());
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window_, atoms_.netPid,
                            XCB_ATOM_CARDINAL, 32, 1, &pid);
        const QByteArray title = QByteArray("F035 native target: ") + modeName_.toLatin1();
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window_, XCB_ATOM_WM_NAME,
                            XCB_ATOM_STRING, 8, static_cast<uint32_t>(title.size()), title.constData());
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window_, atoms_.netName,
                            atoms_.utf8, 8, static_cast<uint32_t>(title.size()), title.constData());
        static constexpr char windowClass[] = "f035_target\0F035Target\0";
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window_, XCB_ATOM_WM_CLASS,
                            XCB_ATOM_STRING, 8, sizeof(windowClass) - 1, windowClass);
        if (!checked(xcb_map_window_checked(connection_, window_)))
            return startupError("xcb-window-map-failed");
        const XcbPtr<xcb_get_window_attributes_reply_t> attributes(
            xcb_get_window_attributes_reply(connection_,
                xcb_get_window_attributes(connection_, window_), nullptr));
        if (!attributes || attributes->map_state != XCB_MAP_STATE_VIEWABLE)
            return startupError("xcb-window-not-viewable");
        return true;
    }

    bool offersPayload(const xcb_client_message_event_t &event)
    {
        if (!(event.data.data32[1] & 1)) {
            return event.data.data32[2] == atoms_.payload
                || event.data.data32[3] == atoms_.payload
                || event.data.data32[4] == atoms_.payload;
        }
        const XcbPtr<xcb_get_property_reply_t> reply(xcb_get_property_reply(connection_,
            xcb_get_property(connection_, false, source_, atoms_.typeList,
                             XCB_ATOM_ATOM, 0, 1024), nullptr));
        if (!reply || reply->type != XCB_ATOM_ATOM || reply->format != 32
            || reply->bytes_after != 0)
            return false;
        const auto *types = static_cast<const xcb_atom_t *>(xcb_get_property_value(reply.get()));
        for (uint32_t i = 0; i < reply->value_len; ++i) {
            if (types[i] == atoms_.payload)
                return true;
        }
        return false;
    }

    bool sendMessage(xcb_atom_t type, uint32_t flags, xcb_atom_t action)
    {
        xcb_client_message_event_t message {};
        message.response_type = XCB_CLIENT_MESSAGE;
        message.format = 32;
        message.window = source_;
        message.type = type;
        message.data.data32[0] = window_;
        message.data.data32[1] = flags;
        // Status has a rectangle in words 2/3; Finished has its action in word 2.
        message.data.data32[type == atoms_.status ? 4 : 2] = action;
        return checked(xcb_send_event_checked(connection_, false, source_,
            XCB_EVENT_MASK_NO_EVENT, reinterpret_cast<const char *>(&message)));
    }

    void clientMessage(const xcb_client_message_event_t &event)
    {
        if (event.window != window_ || event.format != 32 || stopping_)
            return;
        if (event.type == atoms_.enter) {
            if (source_ != XCB_WINDOW_NONE || terminal_ || dropped_
                || event.data.data32[0] == XCB_WINDOW_NONE || event.data.data32[0] == window_)
                return;
            source_ = event.data.data32[0];
            sourceVersion_ = event.data.data32[1] >> 24;
            payloadOffered_ = offersPayload(event);
            if (payloadOffered_)
                format_ = QString::fromLatin1(mime_);
            return;
        }
        if (source_ == XCB_WINDOW_NONE || event.data.data32[0] != source_)
            return;
        if (event.type == atoms_.position) {
            willing_ = !terminal_ && !dropped_ && sourceVersion_ >= 5 && payloadOffered_
                && event.data.data32[4] == atoms_.copy;
            // Request every Position, rather than claiming a cached acceptance rectangle.
            if (!sendMessage(atoms_.status, willing_ ? 3 : 2,
                             willing_ ? atoms_.copy : static_cast<xcb_atom_t>(XCB_ATOM_NONE))) {
                finish(false, "status-send-failed", false);
                return;
            }
            if (!hovered_) {
                hovered_ = true;
                QJsonObject hover = record("hover");
                hover.insert(QStringLiteral("source"), static_cast<qint64>(source_));
                hover.insert(QStringLiteral("target"), static_cast<qint64>(window_));
                hover.insert(QStringLiteral("willing"), willing_);
                publish(hover);
            }
        } else if (event.type == atoms_.leave && !terminal_) {
            finish(false, dropped_ ? "left-after-drop" : "left-before-drop", false);
        } else if (event.type == atoms_.drop && !terminal_ && !dropped_) {
            dropped_ = true;
            dropTime_ = event.data.data32[2];
            QJsonObject drop = record("drop");
            drop.insert(QStringLiteral("source"), static_cast<qint64>(source_));
            drop.insert(QStringLiteral("target"), static_cast<qint64>(window_));
            drop.insert(QStringLiteral("dropTime"), static_cast<qint64>(dropTime_));
            publish(drop);
            if (mode_ == Mode::Cancel || mode_ == Mode::Reject) {
                finish(false, mode_ == Mode::Cancel ? "unexpected-drop-in-cancel" : "rejected");
            } else if (!willing_) {
                finish(false, "unsupported-offer-or-action");
            } else if (mode_ == Mode::NoRead) {
                // Deliberately unearned success: the source must reject this refusal probe.
                finish(true, "no-read-probe");
            } else {
                selectionRequested_ = true;
                selectionPending_ = true;
                xcb_delete_property(connection_, window_, atoms_.transfer);
                if (!checked(xcb_convert_selection_checked(connection_, window_, atoms_.selection,
                                                           atoms_.payload, atoms_.transfer, dropTime_))) {
                    finish(false, "selection-request-failed");
                    return;
                }
                selectionTimer_.start(SelectionTimeoutMs);
            }
        }
    }

    std::optional<QByteArray> localFileName(const QByteArray &data)
    {
        if (data.isEmpty() || data.contains('\0'))
            return std::nullopt;
        QByteArrayView uri;
        for (qsizetype begin = 0; begin < data.size();) {
            qsizetype end = data.indexOf('\n', begin);
            if (end < 0)
                end = data.size();
            qsizetype length = end - begin;
            if (length > 0 && data[begin + length - 1] == '\r')
                --length;
            if (length > 0 && data[begin] != '#') {
                if (!uri.isEmpty())
                    return std::nullopt;
                uri = QByteArrayView(data.constData() + begin, length);
            }
            begin = end + 1;
        }
        if (uri.isEmpty())
            return std::nullopt;
        const QUrl url = QUrl::fromEncoded(
            QByteArray::fromRawData(uri.data(), uri.size()), QUrl::StrictMode);
        if (!url.isValid() || !url.isLocalFile() || !url.userInfo().isEmpty()
            || url.port(-1) != -1 || url.hasQuery() || url.hasFragment()
            || (!url.host().isEmpty()
                && url.host().compare(QStringLiteral("localhost"), Qt::CaseInsensitive) != 0))
            return std::nullopt;
        const QString path = url.path(QUrl::FullyDecoded);
        if (!QDir::isAbsolutePath(path) || path.contains(QLatin1Char('\0')))
            return std::nullopt;
        const QString clean = QDir::cleanPath(path);
        QString name;
        if (clean.startsWith(originalsPath_))
            name = clean.mid(originalsPath_.size());
        else if (clean.startsWith(canonicalOriginalsPath_))
            name = clean.mid(canonicalOriginalsPath_.size());
        // Stored originals are direct children; directory traversal never reaches openat().
        if (name.isEmpty() || name.contains(QLatin1Char('/'))
            || name == QStringLiteral(".") || name == QStringLiteral(".."))
            return std::nullopt;
        return QFile::encodeName(name);
    }

    bool saveReceived(const QByteArray &bytes)
    {
        const Fd output(::openat(caseFd_.get(), "received.bin",
            O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600));
        if (output.get() < 0)
            return false;
        qsizetype offset = 0;
        while (offset < bytes.size()) {
            const ssize_t count = ::write(output.get(), bytes.constData() + offset,
                                         static_cast<size_t>(bytes.size() - offset));
            if (count < 0 && errno == EINTR)
                continue;
            if (count <= 0) {
                ::unlinkat(caseFd_.get(), "received.bin", 0);
                return false;
            }
            offset += count;
        }
        if (::fsync(output.get()) != 0) {
            ::unlinkat(caseFd_.get(), "received.bin", 0);
            return false;
        }
        receivedSaved_ = true;
        return true;
    }

    const char *consumeFile(const QByteArray &name)
    {
        fileReadAttempted_ = true;
        // O_NONBLOCK prevents a non-regular replacement from blocking before fstat().
        const Fd input(::openat(originalsFd_.get(), name.constData(),
                               O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK));
        struct stat status {};
        if (input.get() < 0 || ::fstat(input.get(), &status) != 0
            || !S_ISREG(status.st_mode) || status.st_uid != ::geteuid())
            return "owned-local-regular-file-required";
        if (status.st_size < 0 || status.st_size > MaxFileBytes)
            return "file-size-limit";
        QByteArray bytes;
        bytes.reserve(static_cast<qsizetype>(status.st_size));
        QCryptographicHash hash(QCryptographicHash::Sha256);
        char buffer[8192];
        for (;;) {
            const ssize_t count = ::read(input.get(), buffer, sizeof(buffer));
            if (count < 0 && errno == EINTR)
                continue;
            if (count < 0)
                return "file-read-failed";
            if (count == 0) {
                eof_ = true;
                break;
            }
            byteLength_ += count;
            if (byteLength_ > MaxFileBytes)
                return "file-size-limit";
            bytes.append(buffer, static_cast<qsizetype>(count));
            hash.addData(QByteArrayView(buffer, static_cast<qsizetype>(count)));
        }
        sha256_ = QString::fromLatin1(hash.result().toHex());
        if (!saveReceived(bytes))
            return "received-file-save-failed";
        return nullptr;
    }

    void selectionNotify(const xcb_selection_notify_event_t &event)
    {
        if (!selectionPending_ || terminal_ || event.requestor != window_
            || event.selection != atoms_.selection || event.target != atoms_.payload
            || event.time != dropTime_)
            return;
        if (event.property == XCB_ATOM_NONE) {
            finish(false, "selection-refused");
            return;
        }
        if (event.property != atoms_.transfer)
            return;
        selectionPending_ = false;
        selectionTimer_.stop();
        const XcbPtr<xcb_get_property_reply_t> reply(xcb_get_property_reply(connection_,
            xcb_get_property(connection_, false, window_, atoms_.transfer,
                             XCB_GET_PROPERTY_TYPE_ANY, 0, MaxPropertyBytes / 4), nullptr));
        if (!reply) {
            finish(false, "selection-property-unavailable");
            return;
        }
        xcb_delete_property(connection_, window_, atoms_.transfer);
        if (reply->type == atoms_.incr) {
            finish(false, "incr-refused");
            return;
        }
        if (reply->type != atoms_.payload || reply->format != 8 || reply->bytes_after != 0
            || reply->value_len > MaxPropertyBytes) {
            finish(false, "invalid-or-incomplete-selection-property");
            return;
        }
        selectionReceived_ = true;
        const QByteArray data = QByteArray::fromRawData(
            static_cast<const char *>(xcb_get_property_value(reply.get())),
            static_cast<qsizetype>(reply->value_len));
        if (mime_ == "text/uri-list") {
            const auto name = localFileName(data);
            if (!name) {
                finish(false, "single-owned-local-uri-required");
                return;
            }
            if (const char *failure = consumeFile(*name)) {
                finish(false, failure);
                return;
            }
        } else {
            // Inline MIME data is the selection itself, not a path or a file read.
            if (!saveReceived(data)) {
                finish(false, "received-selection-save-failed");
                return;
            }
            byteLength_ = data.size();
            sha256_ = QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
        }
        if (mode_ == Mode::ReadReject) {
            finish(false, "read-reject");
        } else if (mode_ == Mode::NoFinish) {
            finish(false, "no-finish-probe", false);
        } else {
            finish(true, "consumed");
        }
    }

    QJsonObject receipt(const char *event) const
    {
        QJsonObject value = record(event);
        value.insert(QStringLiteral("mode"), modeName_);
        value.insert(QStringLiteral("accepted"), accepted_);
        value.insert(QStringLiteral("eof"), eof_);
        value.insert(QStringLiteral("byteLength"), byteLength_);
        value.insert(QStringLiteral("sha256"), sha256_);
        value.insert(QStringLiteral("source"), static_cast<qint64>(source_));
        value.insert(QStringLiteral("target"), static_cast<qint64>(window_));
        value.insert(QStringLiteral("dropTime"), static_cast<qint64>(dropTime_));
        value.insert(QStringLiteral("format"), format_);
        value.insert(QStringLiteral("finishedSent"), finishedSent_);
        value.insert(QStringLiteral("selectionRequested"), selectionRequested_);
        value.insert(QStringLiteral("selectionReceived"), selectionReceived_);
        value.insert(QStringLiteral("receivedSaved"), receivedSaved_);
        value.insert(QStringLiteral("reason"), reason_);
        return value;
    }

    void finish(bool accept, const char *reason, bool sendFinished = true)
    {
        if (terminal_)
            return;
        selectionPending_ = false;
        selectionTimer_.stop();
        reason_ = QString::fromLatin1(reason);
        willing_ = false;
        if (!dropped_)
            return;
        if (sendFinished && mode_ != Mode::NoFinish && source_ != XCB_WINDOW_NONE) {
            finishedSent_ = sendMessage(atoms_.finished, accept ? 1 : 0,
                accept ? atoms_.copy : static_cast<xcb_atom_t>(XCB_ATOM_NONE));
            if (!finishedSent_)
                reason_ = QStringLiteral("finished-send-failed");
        }
        accepted_ = accept && finishedSent_;
        terminal_ = true;
        publish(receipt("terminal"));
    }

    void summarize() const
    {
        QJsonObject summary = receipt("summary");
        summary.insert(QStringLiteral("hovered"), hovered_);
        summary.insert(QStringLiteral("dropped"), dropped_);
        summary.insert(QStringLiteral("terminal"), terminal_);
        summary.insert(QStringLiteral("drops"), static_cast<qint64>(dropped_));
        summary.insert(QStringLiteral("selectionRequests"), static_cast<qint64>(selectionRequested_));
        summary.insert(QStringLiteral("fileReads"), static_cast<qint64>(fileReadAttempted_));
        summary.insert(QStringLiteral("eofReads"), static_cast<qint64>(eof_));
        summary.insert(QStringLiteral("accepts"), static_cast<qint64>(accepted_));
        publish(summary);
    }

    void stop(const char *reason, int exitCode = 0)
    {
        if (stopping_)
            return;
        stopping_ = true;
        finish(false, reason, false);
        xcbNotifier_->setEnabled(false);
        stdinNotifier_->setEnabled(false);
        application_.exit(exitCode);
    }

    void readCommands()
    {
        char commands[128];
        const ssize_t count = ::read(STDIN_FILENO, commands, sizeof(commands));
        if (count < 0 && (errno == EINTR || errno == EAGAIN))
            return;
        if (count <= 0) {
            stop(count == 0 ? "stdin-closed" : "stdin-read-failed", count == 0 ? 0 : 3);
            return;
        }
        for (ssize_t i = 0; i < count; ++i) {
            if (commands[i] == 's') {
                summarize();
            } else if (commands[i] == 'q') {
                stop("quit");
                return;
            }
        }
    }

    void drainXcb()
    {
        while (!stopping_) {
            const XcbPtr<xcb_generic_event_t> event(xcb_poll_for_event(connection_));
            if (!event)
                break;
            switch (event->response_type & 0x7f) {
            case XCB_CLIENT_MESSAGE:
                clientMessage(*reinterpret_cast<const xcb_client_message_event_t *>(event.get()));
                break;
            case XCB_SELECTION_NOTIFY:
                selectionNotify(*reinterpret_cast<const xcb_selection_notify_event_t *>(event.get()));
                break;
            case XCB_DESTROY_NOTIFY:
                if (reinterpret_cast<const xcb_destroy_notify_event_t *>(event.get())->window == window_) {
                    windowAlive_ = false;
                    stop("window-destroyed");
                }
                break;
            case 0:
                stop("xcb-protocol-error", 3);
                break;
            default:
                break;
            }
        }
        if (!stopping_ && xcb_connection_has_error(connection_))
            stop("xcb-connection-lost", 3);
        else
            xcb_flush(connection_);
    }

    QCoreApplication &application_;
    Mode mode_;
    QString modeName_;
    QString casePath_;
    const QByteArray mime_;
    QString originalsPath_;
    QString canonicalOriginalsPath_;
    Fd caseFd_;
    Fd originalsFd_;
    xcb_connection_t *connection_ = nullptr;
    xcb_screen_t *screen_ = nullptr;
    Atoms atoms_;
    xcb_window_t window_ = XCB_WINDOW_NONE;
    xcb_window_t source_ = XCB_WINDOW_NONE;
    xcb_timestamp_t dropTime_ = XCB_CURRENT_TIME;
    uint16_t width_ = 0;
    uint16_t height_ = 0;
    uint32_t sourceVersion_ = 0;
    QSocketNotifier *xcbNotifier_ = nullptr;
    QSocketNotifier *stdinNotifier_ = nullptr;
    QTimer selectionTimer_;
    bool windowAlive_ = false;
    bool payloadOffered_ = false;
    bool willing_ = false;
    bool hovered_ = false;
    bool dropped_ = false;
    bool selectionRequested_ = false;
    bool selectionPending_ = false;
    bool selectionReceived_ = false;
    bool fileReadAttempted_ = false;
    bool eof_ = false;
    bool receivedSaved_ = false;
    bool accepted_ = false;
    bool finishedSent_ = false;
    bool terminal_ = false;
    bool stopping_ = false;
    qint64 byteLength_ = 0;
    QString sha256_;
    QString format_;
    QString reason_;
};

} // namespace

int main(int argc, char **argv)
{
    QCoreApplication application(argc, argv);
    const QStringList arguments = application.arguments();
    if (arguments.size() != 3 && arguments.size() != 4) {
        startupError("usage: f035_target MODE /absolute/CASEDIR [text/uri-list|text/plain|image/png]");
        return 2;
    }
    const std::optional<Mode> mode = parseMode(arguments[1]);
    if (!mode) {
        startupError("unsupported-mode");
        return 2;
    }
    const QByteArray mime = arguments.value(3, QStringLiteral("text/uri-list")).toLatin1();
    if (mime != "text/uri-list" && mime != "text/plain" && mime != "image/png") {
        startupError("unsupported-payload-format");
        return 2;
    }
    Target target(application, *mode, arguments[1], arguments[2], mime);
    if (!target.start())
        return 2;
    return application.exec();
}
