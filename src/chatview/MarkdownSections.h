#pragma once

#include <QAbstractListModel>
#include <QString>

// Source offsets, not QTextDocument positions: presentation may expand tabs or reflow lines.
class MarkdownSections : public QAbstractListModel {
    Q_OBJECT
    Q_PROPERTY(QString source READ source WRITE setSource NOTIFY sourceChanged)
public:
    explicit MarkdownSections(QObject *parent = nullptr) : QAbstractListModel(parent) {}
    QString source() const { return m_source; }
    void setSource(const QString &source);
    int rowCount(const QModelIndex &parent = {}) const override;
    QVariant data(const QModelIndex &index, int role) const override;
    QHash<int, QByteArray> roleNames() const override;
    Q_INVOKABLE bool copyCode(int row) const;

signals:
    void sourceChanged();

private:
    enum Role { Kind = Qt::UserRole + 1, Markdown, Code, Language };
    struct Section {
        qsizetype start, end;
        qsizetype body = -1, bodyEnd = -1;
        qsizetype lang = 0, langSize = 0;
        int quotes = 0, indentation = 0;
        bool fenced = false;
        bool isCode() const { return body >= 0; }
    };
    static QList<Section> scan(QStringView text);
    QString contents(const Section &section) const;
    QString m_source;
    QList<Section> m_sections;
};
