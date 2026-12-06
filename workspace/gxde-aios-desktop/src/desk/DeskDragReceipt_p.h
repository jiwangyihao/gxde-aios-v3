#pragma once

// Private, read-only receipt observation. QDrag remains the sole XDND/selection
// implementation. Only this X client’s XDND and selection envelopes are used.
// No device input, selection property contents or foreign client streams are
// recorded. The observer lives with this application's X connection so that a
// missing/late receipt cannot be mistaken for a subsequent gesture.
#include <QHash>
#include <QLibrary>
#include <QLoggingCategory>
#include <QSet>
#include <QSocketNotifier>
#include <QTimer>
#include <QtGui/qguiapplication_platform.h>
#include <cstring>
#include <functional>
#include <utility>

#if defined(Q_OS_LINUX) && QT_CONFIG(xcb) && __has_include(<X11/extensions/record.h>)
#define GXDE_DESK_XDND_RECEIPTS 1
#include <X11/Xlib.h>
#include <X11/extensions/record.h>
#endif

namespace {
using DeskDelivery = DeskStore::DragDelivery;
Q_LOGGING_CATEGORY(lcDeskReceipt, "gxde.portal.drag.receipt", QtWarningMsg)

const char *deliveryName(DeskDelivery delivery)
{
    switch (delivery) {
    case DeskDelivery::NotDelivered: return "not-delivered";
    case DeskDelivery::Internal: return "internal";
    case DeskDelivery::ConfirmedExternal: return "confirmed-external";
    case DeskDelivery::Unconfirmed: return "unconfirmed";
    }
    return "unconfirmed";
}
class DeskReceiptObserver;

class DeskDragReceipt final : public QObject
{
public:
    using Completion = std::function<void(DeskDelivery)>;
    static DeskDragReceipt *begin(QWindow *window, const QString &token, const QStringList &formats, Completion completion);
    void returned(Qt::DropAction action, bool internal);

private:
    friend class DeskReceiptObserver;
    DeskDragReceipt(const QString &token, Completion completion)
        : QObject(qGuiApp), m_token(token), m_completion(std::move(completion)) {}
    void resolve(DeskDelivery delivery)
    {
        if (m_resolved)
            return;
        m_resolved = true;
        m_delivery = delivery;
        dispatch();
    }
    void dispatch()
    {
        if (!m_returned || !m_resolved || m_dispatched)
            return;
        m_dispatched = true;
        // Do not remove a delegate from inside an Xlib record callback or before
        // startNativeDrag has restored its mouse-grab/dragging state.
        QTimer::singleShot(0, this, [this] {
            m_completion(m_delivery);
            deleteLater();
        });
    }
    const QString m_token;
    Completion m_completion;
    DeskReceiptObserver *m_observer = nullptr;
    QSet<quint32> m_formats; // Atoms for the offered public payload, not the internal reorder marker.
    unsigned long m_firstSequence = 0, m_lastSequence = 0;
    DeskDelivery m_delivery = DeskDelivery::Unconfirmed;
    bool m_returned = false, m_resolved = false, m_dispatched = false;
};

#ifdef GXDE_DESK_XDND_RECEIPTS
class DeskReceiptObserver final : public QObject
{
    // Optional runtime dependencies: do not make non-X11 production builds link
    // X11/Xtst, or depend on Qt's private QXcbDrag ABI.
    struct Api {
        QLibrary x11{QStringLiteral("X11"), 6}, xtst{QStringLiteral("Xtst"), 6};
#define DESK_X_FUNCTION(name) decltype(&name) name##Fn = nullptr
        DESK_X_FUNCTION(XOpenDisplay);
        DESK_X_FUNCTION(XCloseDisplay);
        DESK_X_FUNCTION(XSync);
        DESK_X_FUNCTION(XLastKnownRequestProcessed);
        DESK_X_FUNCTION(XConnectionNumber);
        DESK_X_FUNCTION(XInternAtom);
        DESK_X_FUNCTION(XGetSelectionOwner);
        DESK_X_FUNCTION(XRecordQueryVersion);
        DESK_X_FUNCTION(XRecordIdBaseMask);
        DESK_X_FUNCTION(XRecordCreateContext);
        DESK_X_FUNCTION(XRecordEnableContextAsync);
        DESK_X_FUNCTION(XRecordProcessReplies);
        DESK_X_FUNCTION(XRecordDisableContext);
        DESK_X_FUNCTION(XRecordFreeContext);
        DESK_X_FUNCTION(XRecordFreeData);
#undef DESK_X_FUNCTION
        bool load()
        {
#define DESK_LOAD(lib, name) name##Fn = reinterpret_cast<decltype(name##Fn)>(lib.resolve(#name)); if (!name##Fn) return false
            DESK_LOAD(x11, XOpenDisplay);
            DESK_LOAD(x11, XCloseDisplay);
            DESK_LOAD(x11, XSync);
            DESK_LOAD(x11, XLastKnownRequestProcessed);
            DESK_LOAD(x11, XConnectionNumber);
            DESK_LOAD(x11, XInternAtom);
            DESK_LOAD(x11, XGetSelectionOwner);
            DESK_LOAD(xtst, XRecordQueryVersion);
            DESK_LOAD(xtst, XRecordIdBaseMask);
            DESK_LOAD(xtst, XRecordCreateContext);
            DESK_LOAD(xtst, XRecordEnableContextAsync);
            DESK_LOAD(xtst, XRecordProcessReplies);
            DESK_LOAD(xtst, XRecordDisableContext);
            DESK_LOAD(xtst, XRecordFreeContext);
            DESK_LOAD(xtst, XRecordFreeData);
#undef DESK_LOAD
            return true;
        }
    } m_api;

    struct Enter {
        quint32 source = 0, target = 0, destination = 0, version = 0, action = 0;
    } m_enter;
    struct Drop {
        QPointer<DeskDragReceipt> receipt;
        bool eligible = false;
        unsigned outstanding = 1;
        quint32 time = 0, action = 0, requestedFormat = 0, requestedProperty = 0;
        bool served = false;
    };
    Display *m_control = nullptr, *m_data = nullptr, *m_qt = nullptr;
    XRecordContext m_context = 0;
    unsigned long m_client = 0, m_clientMask = 0;
    quint32 m_selection = 0, m_enterAtom = 0, m_leaveAtom = 0, m_dropAtom = 0;
    quint32 m_statusAtom = 0, m_finishedAtom = 0, m_copyAtom = 0, m_linkAtom = 0, m_source = 0;
    bool m_started = false, m_ready = false;
    QPointer<DeskDragReceipt> m_gesture;
    QList<QPointer<DeskDragReceipt>> m_receipts;
    QSet<quint32> m_unknownSources;
    QHash<quint64, Drop> m_pending;

    static quint32 word(const unsigned char *bytes)
    {
        quint32 value;
        std::memcpy(&value, bytes, sizeof value);
        return value;
    }
    static quint64 pair(quint32 source, quint32 target)
    {
        return (quint64(source) << 32) | target;
    }
    bool ours(quint32 window) const { return window && (window & m_clientMask) == m_client; }
    unsigned long fence()
    {
        m_api.XSyncFn(m_qt, false);
        return m_api.XLastKnownRequestProcessedFn(m_qt);
    }
    static void record(XPointer closure, XRecordInterceptData *data)
    {
        auto *self = reinterpret_cast<DeskReceiptObserver *>(closure);
        self->observe(*data);
        self->m_api.XRecordFreeDataFn(data);
    }
    void observe(const XRecordInterceptData &data)
    {
        if (data.category == XRecordStartOfData) {
            m_started = true;
            return;
        }
        if (data.category == XRecordEndOfData || data.client_swapped) {
            qCDebug(lcDeskReceipt) << "observer end/swapped" << data.category << data.client_swapped;
            m_ready = false;
            for (auto receipt : std::as_const(m_receipts))
                if (receipt) receipt->resolve(DeskDelivery::Unconfirmed);
            return;
        }
        if (data.id_base != m_client || !data.data)
            return;
        const auto *bytes = data.data;
        auto length = data.data_len * 4;
        auto sequence = data.client_seq;
        while (length) {
            if (data.category == XRecordFromClient) {
                if (length < 4) return;
                quint16 units;
                std::memcpy(&units, bytes + 2, sizeof units);
                const unsigned size = unsigned(units) * 4;
                if (size < 4 || size > length) return;
                if (bytes[0] == 22 && size == 16 && word(bytes + 8) == m_selection) {
                    m_source = word(bytes + 4);
                    m_enter = {};
                    m_gesture.clear();
                    for (auto receipt : std::as_const(m_receipts)) {
                        if (receipt && sequence > receipt->m_firstSequence
                            && (!receipt->m_lastSequence || sequence <= receipt->m_lastSequence)) {
                            m_gesture = receipt;
                            break;
                        }
                    }
                } else if (bytes[0] == 25 && size == 44) {
                    sent(word(bytes + 4), bytes + 12);
                }
                bytes += size;
                length -= size;
                ++sequence;
            } else if (data.category == XRecordFromServer) {
                if (length < 32) return;
                received(bytes);
                bytes += 32;
                length -= 32;
            } else {
                return;
            }
        }
    }
    void sent(quint32 destination, const unsigned char *event)
    {
        // SelectionNotify is sent by this Qt connection. A non-None property must answer
        // an *actual server-delivered* request from the final drop target for this transfer.
        if ((event[0] & 0x7f) == 31) {
            const auto time = word(event + 4), target = word(event + 8), selection = word(event + 12);
            const auto format = word(event + 16), property = word(event + 20);
            if (destination != target || selection != m_selection || !property) return;
            Drop *match = nullptr;
            for (auto it = m_pending.begin(); it != m_pending.end(); ++it) {
                auto &drop = it.value();
                if (quint32(it.key()) != target || !drop.eligible || !drop.receipt || drop.time != time
                    || drop.requestedFormat != format || drop.requestedProperty != property) continue;
                if (match) return; // The reply has no owner field; never guess between candidate owners.
                match = &drop;
            }
            if (match) {
                match->served = true;
                qCDebug(lcDeskReceipt).nospace().noquote() << "event=reply gesture=" << match->receipt->m_token
                    << " target=" << target << " time=" << time << " format=" << format;
            }
            return;
        }
        if ((event[0] & 0x7f) != 33 || event[1] != 32)
            return;
        const auto target = word(event + 4), type = word(event + 8), source = word(event + 12);
        if (!ours(source)) return;
        if (type == m_enterAtom) {
            qCDebug(lcDeskReceipt) << "XDND enter" << source << target << destination << (word(event + 16) >> 24);
            m_enter = {source, target, destination, word(event + 16) >> 24};
        } else if (type == m_leaveAtom) {
            if (m_enter.source == source && m_enter.target == target)
                m_enter = {};
        } else if (type == m_dropAtom) {
            const auto key = pair(source, target);
            auto previous = m_pending.find(key);
            if (previous != m_pending.end()) {
                // Neither Finished contains a gesture serial: while an earlier
                // drop is outstanding, every overlapping same-pair attempt is
                // unconfirmed. Count their real receipts before reusing the pair.
                if (previous->receipt) previous->receipt->resolve(DeskDelivery::Unconfirmed);
                previous->receipt.clear();
                previous->eligible = false;
                ++previous->outstanding;
                if (m_gesture) m_gesture->resolve(DeskDelivery::Unconfirmed);
                m_enter = {};
                return;
            }
            // Bound abandoned-target bookkeeping without forgetting unresolved
            // pairs and accidentally accepting a late receipt after eviction.
            if (m_pending.size() >= 256) {
                m_ready = false;
                for (auto receipt : std::as_const(m_receipts))
                    if (receipt) receipt->resolve(DeskDelivery::Unconfirmed);
                return;
            }
            const bool eligible = m_ready && !m_unknownSources.contains(source)
                && source == m_source && m_gesture && !ours(target)
                && m_enter.source == source && m_enter.target == target
                && m_enter.destination == destination && destination == target
                && m_enter.version == 5 && word(event + 20) != 0
                && (m_enter.action == m_copyAtom || m_enter.action == m_linkAtom);
            qCDebug(lcDeskReceipt) << "XDND drop context" << m_source << m_enter.source << m_enter.target << m_enter.destination << m_enter.version << m_enter.action << bool(m_gesture) << m_ready;
            m_pending.insert(key, {m_gesture, eligible, 1, word(event + 20), m_enter.action});
            if (m_gesture)
                qCDebug(lcDeskReceipt).nospace().noquote() << "event=drop gesture=" << m_gesture->m_token
                    << " source=" << source << " target=" << target << " time=" << word(event + 20)
                    << " action=" << m_enter.action << " eligible=" << eligible;
            if (!eligible && m_gesture)
                m_gesture->resolve(DeskDelivery::Unconfirmed);
            m_enter = {};
        }
    }
    void received(const unsigned char *event)
    {
        if (event[0] == 30) { // Real SelectionRequest; a synthetic event is not proof of a conversion.
            const auto time = word(event + 4), owner = word(event + 8), requestor = word(event + 12);
            const auto selection = word(event + 16), format = word(event + 20), property = word(event + 24);
            if (!time || !property || selection != m_selection || !ours(owner)) return;
            qCDebug(lcDeskReceipt) << "XDND conversion" << owner << requestor << time << format << property;
            auto it = m_pending.find(pair(owner, requestor));
            if (it != m_pending.end() && it->eligible && it->receipt && it->time == time
                && it->receipt->m_formats.contains(format)) {
                it->requestedFormat = format;
                it->requestedProperty = property;
                qCDebug(lcDeskReceipt).nospace().noquote() << "event=request gesture=" << it->receipt->m_token
                    << " source=" << owner << " target=" << requestor << " time=" << time << " format=" << format;
            }
            return;
        }
        if ((event[0] & 0x7f) != 33 || event[1] != 32) return;
        const auto type = word(event + 8);
        if (type == m_statusAtom) {
            qCDebug(lcDeskReceipt) << "XDND status" << word(event + 4) << word(event + 12) << word(event + 16) << word(event + 28) << m_enter.source << m_enter.target;
            if (word(event + 4) == m_enter.source && word(event + 12) == m_enter.target)
                m_enter.action = (word(event + 16) & 1) ? word(event + 28) : 0;
            return;
        }
        if (type != m_finishedAtom) return;
        qCDebug(lcDeskReceipt) << "XDND receipt envelope" << word(event + 4) << word(event + 12) << word(event + 16) << word(event + 20);
        const auto source = word(event + 4), target = word(event + 12);
        if (!ours(source)) return;
        const auto key = pair(source, target);
        // XDND is a cooperating protocol, not sender authentication. Ignore
        // duplicates outside an open transaction. A forged/duplicate Finished
        // sent during a later transaction is not distinguishable on X11.
        const auto found = m_pending.find(key);
        if (found == m_pending.end()) return;
        if (--found->outstanding) return;
        const auto drop = *found;
        m_pending.erase(found);
        if (!drop.receipt) return;
        const auto flags = word(event + 16), action = word(event + 20);
        DeskDelivery outcome = DeskDelivery::Unconfirmed;
        if (drop.eligible) {
            if (!(flags & 1)) outcome = DeskDelivery::NotDelivered;
            else if (drop.served && action == drop.action) outcome = DeskDelivery::ConfirmedExternal;
        }
        qCDebug(lcDeskReceipt).nospace().noquote() << "event=finished gesture=" << drop.receipt->m_token
            << " source=" << source << " target=" << target << " dropTime=" << drop.time << " flags=" << flags
            << " action=" << action << " served=" << drop.served << " verdict=" << deliveryName(outcome);
        drop.receipt->resolve(outcome);
    }

public:
    explicit DeskReceiptObserver(QWindow *window) : QObject(qGuiApp)
    {
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        if (!native || !m_api.load()) return;
        m_qt = native->display();
        if (!m_qt) return;
        // Qt may have selected a different server via -display. A resource ID
        // only identifies our client on that same server, not on $DISPLAY.
        const char *server = DisplayString(m_qt);
        m_control = m_api.XOpenDisplayFn(server);
        m_data = m_api.XOpenDisplayFn(server);
        if (!m_control || !m_data) return;
        int major = 0, minor = 0;
        if (!m_api.XRecordQueryVersionFn(m_control, &major, &minor) || major != 1 || minor < 13) return;
        m_clientMask = m_api.XRecordIdBaseMaskFn(m_control);
        XRecordClientSpec client = window->winId();
        m_client = client & m_clientMask;
        if (!m_client) return;
        const auto atom = [this](const char *name) { return quint32(m_api.XInternAtomFn(m_control, name, false)); };
        m_selection = atom("XdndSelection");
        m_enterAtom = atom("XdndEnter");
        m_leaveAtom = atom("XdndLeave");
        m_dropAtom = atom("XdndDrop");
        m_statusAtom = atom("XdndStatus");
        m_finishedAtom = atom("XdndFinished");
        m_copyAtom = atom("XdndActionCopy");
        m_linkAtom = atom("XdndActionLink");
        // We cannot reconstruct drops from before observation began.
        const auto owner = quint32(m_api.XGetSelectionOwnerFn(m_control, m_selection));
        if (ours(owner)) m_unknownSources.insert(owner);
        XRecordRange ownership{}, messages{};
        ownership.core_requests = {22, 22}; // SetSelectionOwner envelope only.
        messages.core_requests = {25, 25}; // SendEvent envelope only.
        // Keep the receiving mask in a single range: SelectionRequest..ClientMessage.
        // Ignore the intervening notification types; these contain no device or property data.
        messages.delivered_events = {SelectionRequest, ClientMessage};
        XRecordRange *ranges[] = {&ownership, &messages};
        m_context = m_api.XRecordCreateContextFn(m_control, XRecordFromClientSequence,
                                               &client, 1, ranges, 2);
        if (!m_context) return;
        m_api.XSyncFn(m_control, false);
        if (!m_api.XRecordEnableContextAsyncFn(m_data, m_context, record, reinterpret_cast<XPointer>(this)))
            return;
        m_ready = m_started;
        auto *notifier = new QSocketNotifier(m_api.XConnectionNumberFn(m_data), QSocketNotifier::Read, this);
        connect(notifier, &QSocketNotifier::activated, this, [this] { m_api.XRecordProcessRepliesFn(m_data); });
    }
    ~DeskReceiptObserver() override
    {
        if (m_context) {
            m_api.XRecordDisableContextFn(m_control, m_context);
            m_api.XRecordFreeContextFn(m_control, m_context);
            m_api.XSyncFn(m_control, false);
        }
        if (m_data) m_api.XCloseDisplayFn(m_data);
        if (m_control) m_api.XCloseDisplayFn(m_control);
    }
    void attach(DeskDragReceipt *receipt, const QStringList &formats)
    {
        if (!m_ready) return;
        for (const auto &format : formats) {
            const auto name = format.toLatin1();
            const auto atom = quint32(m_api.XInternAtomFn(m_control, name.constData(), false));
            if (atom) receipt->m_formats.insert(atom);
        }
        receipt->m_firstSequence = fence();
        m_api.XRecordProcessRepliesFn(m_data);
        m_receipts.removeIf([](const auto &entry) { return entry.isNull(); });
        m_receipts.append(receipt);
        receipt->m_observer = this;
    }
    void returned(DeskDragReceipt *receipt)
    {
        receipt->m_lastSequence = fence();
        m_api.XRecordProcessRepliesFn(m_data);
    }
};
#endif

DeskDragReceipt *DeskDragReceipt::begin(QWindow *window, const QString &token, const QStringList &formats, Completion completion)
{
    auto *receipt = new DeskDragReceipt(token, std::move(completion));
#ifdef GXDE_DESK_XDND_RECEIPTS
    if (QGuiApplication::platformName() == QStringLiteral("xcb")) {
        static QPointer<DeskReceiptObserver> observer;
        if (!observer) observer = new DeskReceiptObserver(window);
        observer->attach(receipt, formats);
    }
#else
    Q_UNUSED(window);
    Q_UNUSED(formats);
#endif
    return receipt;
}

void DeskDragReceipt::returned(Qt::DropAction action, bool internal)
{
#ifdef GXDE_DESK_XDND_RECEIPTS
    if (m_observer) m_observer->returned(this);
#endif
    m_returned = true;
    if (action == Qt::IgnoreAction || internal || !m_observer) {
        // Qt's internal result and cancellation always override an external hint.
        m_delivery = internal ? DeskDelivery::Internal
                   : action == Qt::IgnoreAction ? DeskDelivery::NotDelivered : DeskDelivery::Unconfirmed;
        m_resolved = true;
    }
    // Only a matching native receipt confirms. The post-exec timeout retains
    // the item; it neither limits gesture duration nor implies acceptance.
    if (!m_resolved)
        QTimer::singleShot(5000, this, [this] { resolve(DeskDelivery::Unconfirmed); });
    dispatch();
}
} // namespace
