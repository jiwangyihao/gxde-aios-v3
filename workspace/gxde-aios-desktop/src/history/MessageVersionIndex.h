#pragma once

#include <QByteArray>
#include <QHash>
#include <QList>
#include <QPair>
#include <QString>
#include <QUrl>
#include <QVariantList>

struct MessageVersionRef {
    QString sessionId;
    QString messageId;
    int seq = -1;
};

struct MessageVersionEdge {
    MessageVersionRef parent;
    MessageVersionRef child;
    int cutSeq = -1;
    QString requestId;
};

// Receipts of explicitly observed edits, never a cache of host message text.
// The caller supplies the authenticated transport's origin and mount, not a launch URL.
class MessageVersionIndex {
public:
    explicit MessageVersionIndex(QString directory = {});
    bool open(const QUrl &authority, QString *error);
    void reset();
    bool record(const MessageVersionEdge &edge, bool selectChild, QString *error);
    bool select(const MessageVersionRef &node, QString *error);
    MessageVersionRef selected() const;
    QVariantList family(const QString &sessionId, const QString &messageId) const;

private:
    using Key = QPair<QString, QString>;
    struct Node {
        MessageVersionRef ref;
        qsizetype parentEdge = -1;
        QList<qsizetype> children;
    };

    bool validate(const MessageVersionEdge &edge, bool *duplicate, QString *error) const;
    void append(const MessageVersionEdge &edge);
    bool load(const QByteArray &bytes, QString *error);
    bool readState(QByteArray *bytes, bool *exists, bool writable, QString *error) const;
    bool save(const MessageVersionEdge *addition, const MessageVersionRef &selection, QString *error);

    QString m_directory;
    QString m_authority;
    QString m_filePath;
    QByteArray m_digest;
    bool m_hasState = false;
    QList<MessageVersionEdge> m_edges;
    QHash<Key, Node> m_nodes;
    QHash<QPair<QString, int>, QString> m_positions;
    QHash<QString, qsizetype> m_childSessions;
    MessageVersionRef m_selected;
};
