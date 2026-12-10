#include "chatview/ChatMarkdownDocument.h"
#include <QAccessible>
#include <QAbstractTextDocumentLayout>
#include <QClipboard>

#include <QImage>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickTextDocument>
#include <QTemporaryDir>
#include <QTest>
#include <QTextBlock>
#include <QTextDocument>
#include <QTextFragment>
#include <QTextLayout>
#include <QTextTable>
#include <memory>

class ChatViewTest final : public QObject
{
    Q_OBJECT
private:
    QQmlEngine m_engine;
    std::unique_ptr<QObject> editor()
    {
        QQmlComponent component(&m_engine);
        component.setData("import QtQuick\nTextEdit { width: 600; readOnly: true; wrapMode: TextEdit.Wrap; "
                          "textFormat: TextEdit.RichText; Accessible.role: Accessible.StaticText }", QUrl());
        auto result = std::unique_ptr<QObject>(component.create());
        if (!result)
            qWarning() << component.errors();
        return result;
    }
    static QQuickTextDocument *document(QObject *editor)
    {
        return editor->property("textDocument").value<QQuickTextDocument *>();
    }
    static QColor tokenColor(const QTextBlock &block, int position)
    {
        for (const auto &range : block.layout()->formats()) {
            if (range.start <= position && range.start + range.length > position)
                return range.format.foreground().color();
        }
        return {};
    }

private slots:
    void untrustedMarkupCannotLoadResources()
    {
        const auto view = editor();
        QVERIFY(view);
        auto *target = document(view.get());
        QVERIFY(target);
        auto *original = target->textDocument();
        auto *access = QAccessible::queryAccessibleInterface(view.get());
        QVERIFY(access && access->textInterface());
        QCOMPARE(access->textInterface()->characterCount(), 0);
        ChatMarkdownDocument renderer;
        renderer.setDocument(target);
        renderer.setSource(QStringLiteral("# 安全\n\n<script>alert('x')</script>\n\n"
                                          "<img src=\"https://example.invalid/tracker\">\n\n"
                                          "![跟踪图](https://example.invalid/pixel)\n\n"
                                          "![本地文件](file:///etc/passwd)\n\n"
                                          "[危险](javascript:alert) [本地](file:///etc/passwd) "
                                          "[网页](https://example.invalid/page)"));
        auto *text = target->textDocument();
        QCOMPARE(text,original);
        QCOMPARE(access->textInterface()->characterCount(),text->toPlainText().size());
        QVERIFY(renderer.plainText().contains(QStringLiteral("alert('x')")));
        QVERIFY(renderer.plainText().contains(QStringLiteral("跟踪图")));
        QVERIFY(renderer.plainText().contains(QStringLiteral("本地文件")));
        bool hasWebLink = false;
        for (auto block = text->begin(); block.isValid(); block = block.next()) {
            for (auto it = block.begin(); !it.atEnd(); ++it) {
                const auto format = it.fragment().charFormat();
                QVERIFY(!format.isImageFormat());
                if (format.isAnchor()) {
                    QCOMPARE(format.anchorHref(), QStringLiteral("https://example.invalid/page"));
                    hasWebLink = true;
                }
            }
        }
        QVERIFY(hasWebLink);
        // The parser, not the display document, is the resource security boundary.
        auto *parser = renderer.findChild<QTextDocument *>(); QVERIFY(parser);
        const auto remote = parser->resource(QTextDocument::ImageResource,
                                             QUrl(QStringLiteral("https://example.invalid/never-fetch"))).value<QImage>();
        QCOMPARE(remote.size(), QSize(1, 1));
        QCOMPARE(remote.pixelColor(0, 0).alpha(), 0);
    }

    void localImagesCannotReadFiles()
    {
        QTemporaryDir directory;
        QVERIFY(directory.isValid());
        const auto file = directory.filePath(QStringLiteral("private.png"));
        QImage secret(7, 9, QImage::Format_ARGB32);
        secret.fill(Qt::red);
        QVERIFY(secret.save(file));
        const auto view = editor();
        QVERIFY(view);
        auto *target = document(view.get());
        ChatMarkdownDocument renderer;
        renderer.setDocument(target);
        renderer.setSource(QStringLiteral("![私有图片](%1)").arg(QUrl::fromLocalFile(file).toString()));
        auto *parser = renderer.findChild<QTextDocument *>(); QVERIFY(parser);
        const auto resource = parser->resource(QTextDocument::ImageResource,
                                              QUrl::fromLocalFile(file)).value<QImage>();
        QCOMPARE(resource.size(), QSize(1, 1));
        QCOMPARE(resource.pixelColor(0, 0).alpha(), 0);
        QVERIFY(renderer.plainText().contains(QStringLiteral("私有图片")));
        for (auto block = target->textDocument()->begin(); block.isValid(); block = block.next())
            for (auto it = block.begin(); !it.atEnd(); ++it) QVERIFY(!it.fragment().charFormat().isImageFormat());
    }

    void incompleteFencesHighlightWithoutExecutingMarkup()
    {
        const auto view = editor();
        QVERIFY(view);
        auto *target = document(view.get());
        ChatMarkdownDocument renderer;
        renderer.setDocument(target);
        const QString partial = QStringLiteral("```cpp\nconst int answer = 42;\n");
        renderer.setSource(partial);
        auto *text = target->textDocument();
        QTextBlock code;
        for (auto block = text->begin(); block.isValid(); block = block.next()) {
            if (block.text().contains(QStringLiteral("answer"))) {
                code = block;
                break;
            }
        }
        QVERIFY(code.isValid());
        QVERIFY(code.blockFormat().hasProperty(QTextFormat::BlockCodeFence));
        const auto keyword = tokenColor(code, 0);
        const auto number = tokenColor(code, code.text().indexOf(QStringLiteral("42")));
        QVERIFY(keyword.isValid());
        QVERIFY(number.isValid());
        QVERIFY(keyword != number);
        renderer.setSource(partial + QStringLiteral("```\n\n普通文本\n\n```html\n<b>你好 & world</b>\n```"));
        QVERIFY(renderer.plainText().contains(QStringLiteral("<b>你好 & world</b>")));
        for (auto block = text->begin(); block.isValid(); block = block.next()) {
            if (block.text() == QStringLiteral("普通文本"))
                QVERIFY(block.layout()->formats().isEmpty());
        }
    }

    void tableTracksReadingWidthAndKeepsSelection() {
        const auto view = editor();
        QVERIFY(view);
        auto *target = document(view.get());
        ChatMarkdownDocument renderer;
        renderer.setDocument(target);
        const QString note(120, u'X');
        renderer.setSource(QStringLiteral("| 时段 | 事项 |\n| --- | --- |\n| 晨光 | 散步十分钟 |\n| 午后 | %1 |").arg(note));
        auto *doc = target->textDocument();
        auto *table = qobject_cast<QTextTable *>(doc->rootFrame()->childFrames().value(0));
        QVERIFY(table);
        const auto header = table->cellAt(0, 0).format().toTableCellFormat();
        QVERIFY(header.background().style() != Qt::NoBrush);
        QCOMPARE(table->cellAt(1, 0).format().background().style(), Qt::NoBrush);
        const auto body = table->cellAt(1, 0).format().toTableCellFormat();
        QVERIFY(body.leftPadding() > body.topPadding() && body.topPadding() > 0);
        const auto text = doc->toPlainText();
        const QString selected = QStringLiteral("散步十分钟");
        const auto found = doc->find(selected);
        QVERIFY(!found.isNull());
        QVERIFY(QMetaObject::invokeMethod(view.get(), "select", Q_ARG(int, found.selectionStart()), Q_ARG(int, found.selectionEnd())));
        qreal previousHeight = 0;
        for (int width : {588, 320, 220}) {
            view->setProperty("width", width);
            QTRY_VERIFY(qAbs(doc->documentLayout()->frameBoundingRect(table).width() - width) <= 2);
            const qreal height = doc->documentLayout()->frameBoundingRect(table).height();
            QVERIFY(height > previousHeight);
            previousHeight = height;
            QCOMPARE(doc->toPlainText(), text);
            QCOMPARE(view->property("selectedText").toString(), selected);
        }
        QVERIFY(QMetaObject::invokeMethod(view.get(), "copy"));
        QCOMPARE(QGuiApplication::clipboard()->text(), selected);
        QVERIFY(renderer.plainText().contains(note));
    }

    void documentsRemainIndependent()
    {
        const auto first = editor();
        const auto second = editor();
        QVERIFY(first);
        QVERIFY(second);
        ChatMarkdownDocument a, b;
        a.setDocument(document(first.get()));
        b.setDocument(document(second.get()));
        a.setSource(QStringLiteral("会话 A\n\n```python\nreturn 1\n```"));
        b.setSource(QStringLiteral("会话 B"));
        const auto before = b.plainText();
        a.setSource(QStringLiteral("会话 A 的新片段"));
        QCOMPARE(b.plainText(), before);
        QCOMPARE(a.plainText(), QStringLiteral("会话 A 的新片段"));
    }
};

QTEST_MAIN(ChatViewTest)
#include "tst_chatview.moc"
