#include "MessageVersionIndex.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QSaveFile>
#include <QStandardPaths>
#include <algorithm>
#include <limits>
#include <utility>
#ifdef Q_OS_UNIX
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace {
constexpr auto privateDirectory = QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner;
constexpr auto privateFile = QFile::ReadOwner | QFile::WriteOwner;
constexpr auto foreignAccess = QFile::ReadGroup | QFile::WriteGroup | QFile::ExeGroup
    | QFile::ReadOther | QFile::WriteOther | QFile::ExeOther;
constexpr auto foreignWrite = QFile::WriteGroup | QFile::WriteOther;
constexpr qint64 maximumStateSize = 16 * 1024 * 1024;

bool fail(QString *error, const QString &reason) {
    if (error) *error = reason;
    return false;
}

bool validId(const QString &id) {
    if (id.isEmpty() || id.size() > 1024) return false;
    for (const QChar c : id)
        if (c.isSpace() || c.category() == QChar::Other_Control || c.isNull()) return false;
    return true;
}

bool validRef(const MessageVersionRef &ref) {
    return validId(ref.sessionId) && validId(ref.messageId) && ref.seq >= 0;
}

bool emptyRef(const MessageVersionRef &ref) {
    return ref.sessionId.isEmpty() && ref.messageId.isEmpty() && ref.seq == -1;
}

bool sameRef(const MessageVersionRef &a, const MessageVersionRef &b) {
    return a.sessionId == b.sessionId && a.messageId == b.messageId && a.seq == b.seq;
}

bool sameEdge(const MessageVersionEdge &a, const MessageVersionEdge &b) {
    return sameRef(a.parent, b.parent) && sameRef(a.child, b.child)
        && a.cutSeq == b.cutSeq && a.requestId == b.requestId;
}

QPair<QString, QString> key(const MessageVersionRef &ref) {
    return {ref.sessionId, ref.messageId};
}

bool canonicalAuthority(const QUrl &url, QString *result, QString *error) {
    if (!url.isValid() || url.isRelative() || url.host().isEmpty()
        || (url.scheme() != QStringLiteral("http") && url.scheme() != QStringLiteral("https"))
        || !url.userInfo().isEmpty() || url.authority(QUrl::FullyEncoded).contains(QLatin1Char('@'))
        || url.hasQuery() || url.hasFragment() || url.port() == 0) {
        return fail(error, QStringLiteral("Message versions require an HTTP(S) authenticated origin/mount without credentials, query or fragment."));
    }
    const QString decoded = url.path(QUrl::FullyDecoded);
    if ((!decoded.isEmpty() && !decoded.startsWith(QLatin1Char('/')))
        || decoded.contains(QStringLiteral("//")) || decoded.contains(QLatin1Char('\\'))
        || decoded.contains(QLatin1Char('%'))) {
        return fail(error, QStringLiteral("Message-version authority has an unsafe or ambiguous mount path."));
    }
    for (const QChar c : decoded) {
        if (c.isSpace() || c.category() == QChar::Other_Control || c.isNull())
            return fail(error, QStringLiteral("Message-version mount contains whitespace or control characters."));
    }
    const auto segments = decoded.split(QLatin1Char('/'));
    if (segments.contains(QStringLiteral(".")) || segments.contains(QStringLiteral("..")))
        return fail(error, QStringLiteral("Message-version mount must not contain dot path segments."));
    QString path = url.path(QUrl::FullyEncoded);
    if (path.contains(QStringLiteral("%2f"), Qt::CaseInsensitive)
        || path.contains(QStringLiteral("%5c"), Qt::CaseInsensitive))
        return fail(error, QStringLiteral("Message-version mount must not contain encoded path separators."));
    if (path.endsWith(QLatin1Char('/'))) path.chop(1);
    QUrl canonical = url;
    canonical.setPath(path, QUrl::StrictMode);
    const int defaultPort = url.scheme() == QStringLiteral("https") ? 443 : 80;
    if (canonical.port() == defaultPort) canonical.setPort(-1);
    *result = canonical.toString(QUrl::FullyEncoded);
    return true;
}

bool ownedByUser(const QFileInfo &info) {
#ifdef Q_OS_UNIX
    return info.ownerId() == uint(geteuid());
#else
    Q_UNUSED(info)
    return true;
#endif
}

bool safeAncestor(const QFileInfo &info) {
#ifdef Q_OS_UNIX
    if (!ownedByUser(info) && info.ownerId() != 0) return false;
    if (info.permissions() & foreignWrite) {
        struct stat status {};
        const QByteArray path = QFile::encodeName(info.absoluteFilePath());
        // A root-owned sticky temporary directory cannot replace another user's private child.
        return info.ownerId() == 0 && ::lstat(path.constData(), &status) == 0
            && (status.st_mode & S_ISVTX);
    }
    return true;
#else
    return !(info.permissions() & foreignWrite);
#endif
}

bool prepareDirectory(const QString &directory, bool create, bool writable, QString *error) {
    if (directory.isEmpty() || !QDir::isAbsolutePath(directory) || QDir::cleanPath(directory) != directory
        || directory == QDir::rootPath() || directory.contains(QChar::Null)
        || directory.contains(QLatin1Char('\\'))) {
        return fail(error, QStringLiteral("Message-version storage must be a clean absolute private directory path."));
    }
    QStringList missing;
    QFileInfo nearest(directory);
    while (!nearest.exists() && !nearest.isSymLink()) {
        missing.prepend(nearest.absoluteFilePath());
        nearest.setFile(nearest.absolutePath());
    }
    for (QFileInfo entry = nearest;; entry.setFile(entry.absolutePath())) {
        if (!entry.isDir() || entry.isSymLink() || entry.canonicalFilePath() != entry.absoluteFilePath()
            || !safeAncestor(entry)) {
            return fail(error, QStringLiteral("Unsafe message-version directory: links, foreign owners and replaceable parents are not allowed."));
        }
        if (entry.absoluteFilePath() == entry.absolutePath()) break;
    }
    if (!missing.isEmpty()) {
        if (!create) return fail(error, QStringLiteral("Message-version storage directory disappeared; reopen the index."));
        if (!nearest.isWritable() || !(nearest.permissions() & QFile::WriteOwner))
            return fail(error, QStringLiteral("Cannot create the private message-version directory: its parent is not writable."));
        for (const QString &path : std::as_const(missing)) {
            if (!QDir().mkdir(path, privateDirectory))
                return fail(error, QStringLiteral("Cannot create the private message-version directory."));
        }
    }
    const QFileInfo leaf(directory);
    if (!ownedByUser(leaf) || (leaf.permissions() & foreignAccess)
        || !(leaf.permissions() & QFile::ReadOwner) || !(leaf.permissions() & QFile::ExeOwner)
        || !leaf.isReadable()) {
        return fail(error, QStringLiteral("Message-version storage must be readable, owned by the current user and accessible only to that user."));
    }
    if (writable && (!(leaf.permissions() & QFile::WriteOwner) || !leaf.isWritable()))
        return fail(error, QStringLiteral("Message-version storage directory is not writable; existing receipts are unchanged."));
    return true;
}

bool safeFile(const QString &path, bool writable, QString *error) {
    const QFileInfo info(path);
    if (info.isSymLink() || !info.isFile() || !ownedByUser(info) || (info.permissions() & foreignAccess))
        return fail(error, QStringLiteral("Message-version metadata must be a private, user-owned regular file, not a link."));
#ifdef Q_OS_UNIX
    struct stat status {};
    const QByteArray native = QFile::encodeName(path);
    if (::lstat(native.constData(), &status) != 0 || status.st_nlink != 1)
        return fail(error, QStringLiteral("Cannot safely access message-version metadata with multiple file links."));
#endif
    if (!(info.permissions() & QFile::ReadOwner) || !info.isReadable())
        return fail(error, QStringLiteral("Message-version metadata is unreadable; it will not be overwritten."));
    if (writable && (!(info.permissions() & QFile::WriteOwner) || !info.isWritable()))
        return fail(error, QStringLiteral("Message-version metadata is read-only; it will not be overwritten."));
    return true;
}

bool integer(const QJsonValue &value, int *result) {
    if (!value.isDouble()) return false;
    const double number = value.toDouble();
    if (!(number >= 0 && number <= std::numeric_limits<int>::max())) return false;
    const int converted = int(number);
    if (converted != number) return false;
    *result = converted;
    return true;
}

bool parseRef(const QJsonValue &value, MessageVersionRef *ref) {
    if (!value.isObject()) return false;
    const auto object = value.toObject();
    if (object.size() != 3 || !object.value(QStringLiteral("sessionId")).isString()
        || !object.value(QStringLiteral("messageId")).isString()
        || !integer(object.value(QStringLiteral("seq")), &ref->seq)) return false;
    ref->sessionId = object.value(QStringLiteral("sessionId")).toString();
    ref->messageId = object.value(QStringLiteral("messageId")).toString();
    return validRef(*ref);
}

QJsonObject jsonRef(const MessageVersionRef &ref) {
    return {{QStringLiteral("sessionId"), ref.sessionId}, {QStringLiteral("messageId"), ref.messageId},
            {QStringLiteral("seq"), ref.seq}};
}

QJsonObject jsonEdge(const MessageVersionEdge &edge) {
    return {{QStringLiteral("parent"), jsonRef(edge.parent)}, {QStringLiteral("child"), jsonRef(edge.child)},
            {QStringLiteral("cutSeq"), edge.cutSeq}, {QStringLiteral("requestId"), edge.requestId}};
}
}

MessageVersionIndex::MessageVersionIndex(QString directory) : m_directory(std::move(directory)) {
    if (m_directory.isEmpty()) {
        const QString profile = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
        if (!profile.isEmpty()) m_directory = QDir(profile).filePath(QStringLiteral("message-versions"));
    }
}

void MessageVersionIndex::reset() {
    m_authority.clear();
    m_filePath.clear();
    m_digest.clear();
    m_hasState = false;
    m_edges.clear();
    m_nodes.clear();
    m_positions.clear();
    m_childSessions.clear();
    m_selected = {};
}

bool MessageVersionIndex::open(const QUrl &authority, QString *error) {
    reset();
    if (error) error->clear();
    QString canonical;
    if (!canonicalAuthority(authority, &canonical, error)
        || !prepareDirectory(m_directory, true, false, error)) return false;
    m_authority = std::move(canonical);
    const QByteArray scope = QCryptographicHash::hash(m_authority.toUtf8(), QCryptographicHash::Sha256).toHex();
    m_filePath = QDir(m_directory).filePath(QString::fromLatin1(scope) + QStringLiteral(".json"));
    QByteArray bytes;
    bool exists = false;
    if (!readState(&bytes, &exists, false, error) || (exists && !load(bytes, error))) {
        reset();
        return false;
    }
    m_hasState = exists;
    if (exists) m_digest = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
    return true;
}

bool MessageVersionIndex::validate(const MessageVersionEdge &edge, bool *duplicate, QString *error) const {
    *duplicate = false;
    if (!validRef(edge.parent) || !validRef(edge.child) || !validId(edge.requestId))
        return fail(error, QStringLiteral("An edit receipt requires nonempty session, message and request IDs and nonnegative integer sequences."));
    if (edge.parent.sessionId == edge.child.sessionId)
        return fail(error, QStringLiteral("An edit must fork into a different child session; self edges are invalid."));
    if (edge.cutSeq < 0 || edge.cutSeq >= edge.parent.seq || edge.child.seq <= edge.cutSeq)
        return fail(error, QStringLiteral("An inclusive fork cut must precede both the original and committed child user messages."));
    const auto existing = m_childSessions.constFind(edge.child.sessionId);
    if (existing != m_childSessions.cend()) {
        if (sameEdge(m_edges.at(*existing), edge)) {
            *duplicate = true;
            return true;
        }
        return fail(error, QStringLiteral("The child session already has a different immutable edit receipt; relinking or reusing it is not allowed."));
    }
    for (const MessageVersionRef *ref : {&edge.parent, &edge.child}) {
        const auto node = m_nodes.constFind(key(*ref));
        if (node != m_nodes.cend() && node->ref.seq != ref->seq)
            return fail(error, QStringLiteral("A known message ID has a conflicting event sequence."));
        const auto position = m_positions.constFind({ref->sessionId, ref->seq});
        if (position != m_positions.cend() && *position != ref->messageId)
            return fail(error, QStringLiteral("Different messages cannot occupy the same session event sequence."));
    }
    // Fork ancestry is session-scoped even when separate edited messages have separate families.
    QString ancestor = edge.parent.sessionId;
    for (;;) {
        if (ancestor == edge.child.sessionId)
            return fail(error, QStringLiteral("The edit receipt would create a fork ancestry cycle."));
        const auto incoming = m_childSessions.constFind(ancestor);
        if (incoming == m_childSessions.cend()) break;
        ancestor = m_edges.at(*incoming).parent.sessionId;
    }
    return true;
}

void MessageVersionIndex::append(const MessageVersionEdge &edge) {
    const qsizetype index = m_edges.size();
    m_edges.append(edge);
    const Key parent = key(edge.parent);
    const Key child = key(edge.child);
    if (!m_nodes.contains(parent)) m_nodes.insert(parent, Node{edge.parent, -1, {}});
    if (!m_nodes.contains(child)) m_nodes.insert(child, Node{edge.child, -1, {}});
    m_nodes[child].parentEdge = index;
    auto &children = m_nodes[parent].children;
    const auto at = std::lower_bound(children.cbegin(), children.cend(), child,
        [this](qsizetype existing, const Key &candidate) { return key(m_edges.at(existing).child) < candidate; });
    children.insert(at, index);
    m_positions.insert({edge.parent.sessionId, edge.parent.seq}, edge.parent.messageId);
    m_positions.insert({edge.child.sessionId, edge.child.seq}, edge.child.messageId);
    m_childSessions.insert(edge.child.sessionId, index);
}

bool MessageVersionIndex::load(const QByteArray &bytes, QString *error) {
    QJsonParseError parse;
    const QJsonDocument document = QJsonDocument::fromJson(bytes, &parse);
    if (parse.error != QJsonParseError::NoError || !document.isObject())
        return fail(error, QStringLiteral("Message-version metadata is not valid JSON; it will not be overwritten."));
    const QJsonObject state = document.object();
    int version = 0;
    if (state.size() != 4 || !integer(state.value(QStringLiteral("version")), &version) || version != 1
        || !state.value(QStringLiteral("authority")).isString()
        || state.value(QStringLiteral("authority")).toString() != m_authority
        || !state.value(QStringLiteral("edges")).isArray() || !state.contains(QStringLiteral("selected"))) {
        return fail(error, QStringLiteral("Message-version metadata has an unsupported schema or mismatched authority; it will not be overwritten."));
    }
    const QJsonArray edges = state.value(QStringLiteral("edges")).toArray();
    m_edges.reserve(edges.size());
    for (const QJsonValue &value : edges) {
        const QJsonObject object = value.toObject();
        MessageVersionEdge edge;
        if (!value.isObject() || object.size() != 4
            || !parseRef(object.value(QStringLiteral("parent")), &edge.parent)
            || !parseRef(object.value(QStringLiteral("child")), &edge.child)
            || !integer(object.value(QStringLiteral("cutSeq")), &edge.cutSeq)
            || !object.value(QStringLiteral("requestId")).isString()) {
            return fail(error, QStringLiteral("Message-version metadata contains a malformed edit receipt; it will not be overwritten."));
        }
        edge.requestId = object.value(QStringLiteral("requestId")).toString();
        bool duplicate = false;
        if (!validate(edge, &duplicate, error)) return false;
        if (duplicate) return fail(error, QStringLiteral("Message-version metadata repeats an edit receipt."));
        append(edge);
    }
    const QJsonValue selection = state.value(QStringLiteral("selected"));
    if (!selection.isNull()) {
        MessageVersionRef node;
        if (!parseRef(selection, &node))
            return fail(error, QStringLiteral("Message-version metadata has an invalid selected message."));
        const auto known = m_nodes.constFind(key(node));
        if (known == m_nodes.cend() || !sameRef(node, known->ref))
            return fail(error, QStringLiteral("Message-version metadata selects a message without a matching edit receipt."));
        m_selected = std::move(node);
    }
    return true;
}

bool MessageVersionIndex::readState(QByteArray *bytes, bool *exists, bool writable, QString *error) const {
    if (!prepareDirectory(m_directory, false, writable, error)) return false;
    const QFileInfo info(m_filePath);
    *exists = info.exists() || info.isSymLink();
    if (!*exists) return true;
    if (!safeFile(m_filePath, writable, error)) return false;
    QFile file(m_filePath);
    if (info.size() > maximumStateSize || !file.open(QIODevice::ReadOnly))
        return fail(error, QStringLiteral("Message-version metadata is unreadable or exceeds the size limit; it will not be overwritten."));
    *bytes = file.read(maximumStateSize + 1);
    if (file.error() != QFileDevice::NoError || bytes->size() > maximumStateSize || !file.atEnd())
        return fail(error, QStringLiteral("Cannot completely read message-version metadata; it will not be overwritten."));
    return true;
}

bool MessageVersionIndex::save(const MessageVersionEdge *addition, const MessageVersionRef &selection, QString *error) {
    if (!prepareDirectory(m_directory, false, true, error)) return false;
    const QString lockPath = m_filePath + QStringLiteral(".lock");
    const QFileInfo lockInfo(lockPath);
    if ((lockInfo.exists() || lockInfo.isSymLink()) && !safeFile(lockPath, true, error)) return false;
    QLockFile lock(lockPath);
    lock.setStaleLockTime(0);
    if (!lock.tryLock(0))
        return fail(error, QStringLiteral("Message-version metadata is locked by another writer; existing receipts are unchanged."));
    if (!QFile::setPermissions(lockPath, privateFile))
        return fail(error, QStringLiteral("Cannot make the message-version write lock private."));
    QByteArray previous;
    bool exists = false;
    if (!readState(&previous, &exists, true, error)) return false;
    if (exists != m_hasState || (exists && QCryptographicHash::hash(previous, QCryptographicHash::Sha256) != m_digest))
        return fail(error, QStringLiteral("Message-version metadata changed since opening; reopen the index before saving. Nothing was overwritten."));

    QJsonArray edges;
    for (const MessageVersionEdge &edge : std::as_const(m_edges)) edges.append(jsonEdge(edge));
    if (addition) edges.append(jsonEdge(*addition));
    const QJsonObject state{{QStringLiteral("version"), 1}, {QStringLiteral("authority"), m_authority},
                           {QStringLiteral("edges"), edges},
                           {QStringLiteral("selected"), emptyRef(selection) ? QJsonValue(QJsonValue::Null) : QJsonValue(jsonRef(selection))}};
    const QByteArray bytes = QJsonDocument(state).toJson(QJsonDocument::Compact);
    if (bytes.size() > maximumStateSize)
        return fail(error, QStringLiteral("Message-version metadata exceeds the size limit; existing receipts are unchanged."));
    QSaveFile file(m_filePath);
    file.setDirectWriteFallback(false);
    if (!file.open(QIODevice::WriteOnly) || !file.setPermissions(privateFile))
        return fail(error, QStringLiteral("Cannot open private message-version metadata for atomic saving: %1").arg(file.errorString()));
    if (file.write(bytes) != bytes.size() || !file.commit())
        return fail(error, QStringLiteral("Cannot atomically save message-version metadata; existing receipts are unchanged: %1").arg(file.errorString()));
    m_hasState = true;
    m_digest = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
    return true;
}

bool MessageVersionIndex::record(const MessageVersionEdge &edge, bool selectChild, QString *error) {
    if (error) error->clear();
    if (m_authority.isEmpty()) return fail(error, QStringLiteral("Open an authenticated message-version authority before recording edits."));
    bool duplicate = false;
    if (!validate(edge, &duplicate, error)) return false;
    const MessageVersionRef &selection = selectChild ? edge.child : m_selected;
    if (duplicate && sameRef(selection, m_selected)) return true;
    if (!save(duplicate ? nullptr : &edge, selection, error)) return false;
    if (!duplicate) append(edge);
    m_selected = selection;
    return true;
}

bool MessageVersionIndex::select(const MessageVersionRef &node, QString *error) {
    if (error) error->clear();
    if (m_authority.isEmpty()) return fail(error, QStringLiteral("Open an authenticated message-version authority before selecting a version."));
    if (!emptyRef(node)) {
        const auto known = m_nodes.constFind(key(node));
        if (!validRef(node) || known == m_nodes.cend() || !sameRef(node, known->ref))
            return fail(error, QStringLiteral("The selected message does not match a recorded version."));
    }
    if (sameRef(node, m_selected)) return true;
    if (!save(nullptr, node, error)) return false;
    m_selected = node;
    return true;
}

MessageVersionRef MessageVersionIndex::selected() const {
    return m_selected;
}

QVariantList MessageVersionIndex::family(const QString &sessionId, const QString &messageId) const {
    auto root = m_nodes.constFind({sessionId, messageId});
    if (root == m_nodes.cend()) return {};
    while (root->parentEdge >= 0) root = m_nodes.constFind(key(m_edges.at(root->parentEdge).parent));
    QList<QPair<Key, int>> pending{{key(root->ref), 0}};
    QVariantList result;
    while (!pending.isEmpty()) {
        const auto [nodeKey, depth] = pending.takeLast();
        const Node &node = m_nodes.constFind(nodeKey).value();
        const MessageVersionEdge *incoming = node.parentEdge < 0 ? nullptr : &m_edges.at(node.parentEdge);
        result.append(QVariantMap{{QStringLiteral("sessionId"), node.ref.sessionId},
                                  {QStringLiteral("messageId"), node.ref.messageId},
                                  {QStringLiteral("seq"), node.ref.seq},
                                  {QStringLiteral("parentSessionId"), incoming ? incoming->parent.sessionId : QString()},
                                  {QStringLiteral("parentMessageId"), incoming ? incoming->parent.messageId : QString()},
                                  {QStringLiteral("cutSeq"), incoming ? incoming->cutSeq : -1},
                                  {QStringLiteral("depth"), depth}});
        for (auto child = node.children.crbegin(); child != node.children.crend(); ++child)
            pending.append({key(m_edges.at(*child).child), depth + 1});
    }
    return result;
}
