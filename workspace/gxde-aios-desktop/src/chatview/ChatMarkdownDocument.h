#pragma once

#include <QColor>
#include <QObject>
#include <QPointer>
#include <QQuickTextDocument>

class QTextDocument;
class QSyntaxHighlighter;

// Parse untrusted Markdown in isolation; keep the Qt Quick editor's document identity stable.
class ChatMarkdownDocument : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QQuickTextDocument *document READ document WRITE setDocument NOTIFY documentChanged)
    Q_PROPERTY(QString source READ source WRITE setSource NOTIFY sourceChanged)
    Q_PROPERTY(QColor foreground READ foreground WRITE setForeground NOTIFY colorsChanged)
    Q_PROPERTY(QColor background READ background WRITE setBackground NOTIFY colorsChanged)
    Q_PROPERTY(QString plainText READ plainText NOTIFY rendered)

public:
    explicit ChatMarkdownDocument(QObject *parent = nullptr);
    ~ChatMarkdownDocument() override;
    QQuickTextDocument *document() const { return m_target; }
    void setDocument(QQuickTextDocument *target);
    QString source() const { return m_source; }
    void setSource(const QString &source);
    QColor foreground() const { return m_foreground; }
    void setForeground(const QColor &color);
    QColor background() const { return m_background; }
    void setBackground(const QColor &color);
    QString plainText() const;

signals:
    void documentChanged();
    void sourceChanged();
    void colorsChanged();
    void rendered();

private slots:
    void syncFont();

private:
    void render();
    void updateColors();
    void releaseMathResources();
    QPointer<QQuickTextDocument> m_target;
    QPointer<QTextDocument> m_text;
    QTextDocument *m_parser;
    QPointer<QSyntaxHighlighter> m_highlighter;
    QMetaObject::Connection m_fontConnection;
    int m_mathResourceCount = 0;
    QString m_source;
    QColor m_foreground = QColor(QStringLiteral("#202735"));
    QColor m_background = QColor(QStringLiteral("#f2f4f8"));
};
