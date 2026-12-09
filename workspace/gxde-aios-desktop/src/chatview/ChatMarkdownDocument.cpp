#include "ChatMarkdownDocument.h"
#include "MathTypesetter.h"

#include <QFontDatabase>
#include <QImage>
#include <QMetaProperty>
#include <QSet>
#include <QSyntaxHighlighter>
#include <QTextBlock>
#include <QTextCursor>
#include <QTextDocument>
#include <QTextDocumentFragment>
#include <QTextFragment>
#include <QTextImageFormat>
#include <QTextTable>
#include <QUrl>
#include <QUuid>

namespace {
class IsolatedDocument final : public QTextDocument
{
public:
    explicit IsolatedDocument(QObject *parent) : QTextDocument(parent)
    {
        setUndoRedoEnabled(false);
    }

protected:
    QVariant loadResource(int, const QUrl &) override
    {
        // Never delegate to QTextDocument: even file: URLs are untrusted here.
        QImage placeholder(1, 1, QImage::Format_ARGB32_Premultiplied);
        placeholder.fill(Qt::transparent);
        return placeholder;
    }
};

void formatMarkdownTables(QTextFrame *parent)
{
    for (auto *frame : parent->childFrames()) {
        formatMarkdownTables(frame);
        auto *table = qobject_cast<QTextTable *>(frame);
        if (!table) continue;

        // Translucent neutrals follow the canvas without rewriting the document on a theme switch.
        // Qt's scene graph paints shared edges twice; keep a single, lighter rule there.
        const QColor rule(119, 119, 119, 94);
        const QColor innerRule(119, 119, 119, 52);
        const QColor headerFill(160, 160, 170, 22);
        auto format = table->format();
        format.setWidth(QTextLength(QTextLength::PercentageLength, 100));
        format.setTopMargin(8);
        format.setBottomMargin(16);
        format.setCellSpacing(0);
        format.setCellPadding(0);
        format.setBorderCollapse(true);
        format.setBorder(1);
        format.setBorderStyle(QTextFrameFormat::BorderStyle_Solid);
        format.setBorderBrush(rule);
        // Pipe tables always start with a heading row. Qt 6.8 does not mark it as repeating.
        format.setHeaderRowCount(1);
        table->setFormat(format);

        const auto font = table->document()->defaultFont();
        QTextCharFormat bodyText;
        if (font.pixelSize() > 0)
            bodyText.setProperty(QTextFormat::FontPixelSize, qMax(1, qRound(font.pixelSize() * 0.875)));
        else if (font.pointSizeF() > 0)
            bodyText.setFontPointSize(font.pointSizeF() * 0.875);
        auto headerText = bodyText;
        headerText.setFontWeight(QFont::DemiBold);
        for (int row = 0; row < table->rows(); ++row) {
            const bool header = row < format.headerRowCount();
            for (int column = 0; column < table->columns(); ++column) {
                auto cell = table->cellAt(row, column);
                auto style = cell.format().toTableCellFormat();
                if (header) {
                    // Qt Quick fills the cell's content box. Use paragraph insets so the
                    // heading wash reaches the dividing lines instead of surrounding only the text.
                    style.setPadding(0);
                    style.setBackground(headerFill);
                } else {
                    style.setLeftPadding(12);
                    style.setRightPadding(12);
                    style.setTopPadding(4);
                    style.setBottomPadding(4);
                }
                style.setBorderBrush(innerRule);
                cell.setFormat(style);
                auto contents = cell.firstCursorPosition();
                if (header) {
                    auto paragraph = contents.blockFormat();
                    paragraph.setLeftMargin(12);
                    paragraph.setRightMargin(12);
                    paragraph.setTopMargin(4);
                    paragraph.setBottomMargin(4);
                    contents.setBlockFormat(paragraph);
                }
                contents.setPosition(cell.lastPosition(), QTextCursor::KeepAnchor);
                contents.mergeCharFormat(header ? headerText : bodyText);
            }
        }
    }
}

class CodeHighlighter final : public QSyntaxHighlighter
{
public:
    explicit CodeHighlighter(QTextDocument *document) : QSyntaxHighlighter(document) {}
    QColor foreground;
    QColor background;

protected:
    void highlightBlock(const QString &text) override
    {
        const auto block = currentBlock().blockFormat();
        if (!block.hasProperty(QTextFormat::BlockCodeFence)
                && !block.hasProperty(QTextFormat::BlockCodeLanguage)) {
            setCurrentBlockState(0);
            return;
        }
        const bool dark = foreground.lightness() > background.lightness();
        QTextCharFormat base;
        base.setFontFamilies({QFontDatabase::systemFont(QFontDatabase::FixedFont).family()});
        base.setForeground(foreground);
        base.setBackground(background);
        setFormat(0, text.size(), base);
        const QColor keyword(dark ? "#c5a5ff" : "#7235a3");
        const QColor string(dark ? "#a8d98c" : "#32763a");
        const QColor number(dark ? "#efb36d" : "#98600d");
        const QColor comment(dark ? "#9aa5b5" : "#657083");
        const QColor function(dark ? "#8acaff" : "#1467a8");
        const QString language = block.stringProperty(QTextFormat::BlockCodeLanguage).toLower();
        const bool hashComment = language == QLatin1String("python") || language == QLatin1String("py")
                || language == QLatin1String("bash") || language == QLatin1String("sh")
                || language == QLatin1String("shell") || language == QLatin1String("yaml")
                || language == QLatin1String("yml") || language == QLatin1String("ruby")
                || language == QLatin1String("toml") || language == QLatin1String("r");
        const bool sql = language == QLatin1String("sql");
        static const QSet<QString> keywords = {
            QStringLiteral("if"), QStringLiteral("else"), QStringLiteral("elif"), QStringLiteral("for"),
            QStringLiteral("while"), QStringLiteral("do"), QStringLiteral("return"), QStringLiteral("break"),
            QStringLiteral("continue"), QStringLiteral("class"), QStringLiteral("struct"), QStringLiteral("enum"),
            QStringLiteral("namespace"), QStringLiteral("using"), QStringLiteral("public"), QStringLiteral("private"),
            QStringLiteral("protected"), QStringLiteral("const"), QStringLiteral("constexpr"), QStringLiteral("static"),
            QStringLiteral("void"), QStringLiteral("int"), QStringLiteral("bool"), QStringLiteral("float"),
            QStringLiteral("double"), QStringLiteral("char"), QStringLiteral("auto"), QStringLiteral("new"),
            QStringLiteral("delete"), QStringLiteral("nullptr"), QStringLiteral("true"), QStringLiteral("false"),
            QStringLiteral("null"), QStringLiteral("undefined"), QStringLiteral("let"), QStringLiteral("var"),
            QStringLiteral("function"), QStringLiteral("async"), QStringLiteral("await"), QStringLiteral("yield"),
            QStringLiteral("import"), QStringLiteral("export"), QStringLiteral("from"), QStringLiteral("default"),
            QStringLiteral("def"), QStringLiteral("lambda"), QStringLiteral("in"), QStringLiteral("is"),
            QStringLiteral("not"), QStringLiteral("and"), QStringLiteral("or"), QStringLiteral("with"),
            QStringLiteral("as"), QStringLiteral("try"), QStringLiteral("except"), QStringLiteral("finally"),
            QStringLiteral("raise"), QStringLiteral("pass"), QStringLiteral("None"), QStringLiteral("True"),
            QStringLiteral("False"), QStringLiteral("fn"), QStringLiteral("mut"), QStringLiteral("impl"),
            QStringLiteral("trait"), QStringLiteral("match"), QStringLiteral("pub"), QStringLiteral("use"),
            QStringLiteral("self"), QStringLiteral("Self"), QStringLiteral("func"), QStringLiteral("package"),
            QStringLiteral("defer"), QStringLiteral("go"), QStringLiteral("range"), QStringLiteral("type"),
            QStringLiteral("interface"), QStringLiteral("switch"), QStringLiteral("case"), QStringLiteral("catch"),
            QStringLiteral("throw"), QStringLiteral("throws"), QStringLiteral("this"), QStringLiteral("super"),
            QStringLiteral("extends"), QStringLiteral("implements"), QStringLiteral("select"), QStringLiteral("where"),
            QStringLiteral("insert"), QStringLiteral("update"), QStringLiteral("join"), QStringLiteral("into"),
            QStringLiteral("values"), QStringLiteral("create"), QStringLiteral("table"), QStringLiteral("then"),
            QStringLiteral("fi"), QStringLiteral("done"), QStringLiteral("esac")
        };
        auto color = [&](int start, int length, const QColor &value) {
            auto format = base;
            format.setForeground(value);
            setFormat(start, length, format);
        };
        int state = qMax(0, previousBlockState());
        const QStringView view(text);
        int i = 0;
        while (i < text.size()) {
            const int start = i;
            if (state != 0) {
                const QString end = state == 1 ? QStringLiteral("*/") : state == 2
                        ? QStringLiteral("\"\"\"") : state == 3 ? QStringLiteral("'''") : QStringLiteral("`");
                const int close = text.indexOf(end, i);
                if (close < 0) {
                    color(i, text.size() - i, state == 1 ? comment : string);
                    break;
                }
                i = close + end.size();
                color(start, i - start, state == 1 ? comment : string);
                state = 0;
                continue;
            }
            if ((hashComment && text.at(i) == QLatin1Char('#'))
                    || view.mid(i, 2) == QLatin1String("//")
                    || (sql && view.mid(i, 2) == QLatin1String("--"))) {
                color(i, text.size() - i, comment);
                break;
            }
            if (view.mid(i, 2) == QLatin1String("/*")) {
                const int close = text.indexOf(QStringLiteral("*/"), i + 2);
                i = close < 0 ? text.size() : close + 2;
                color(start, i - start, comment);
                state = close < 0 ? 1 : 0;
                continue;
            }
            if (text.at(i) == QLatin1Char('\'') || text.at(i) == QLatin1Char('"') || text.at(i) == QLatin1Char('`')) {
                const QChar quote = text.at(i);
                const bool triple = quote != QLatin1Char('`') && i + 2 < text.size()
                        && text.at(i + 1) == quote && text.at(i + 2) == quote;
                const int delimiter = triple ? 3 : 1;
                i += delimiter;
                bool closed = false;
                while (i < text.size()) {
                    if (text.at(i) == QLatin1Char('\\')) {
                        i = qMin(i + 2, int(text.size()));
                    } else if (text.at(i) == quote && (!triple || (i + 2 < text.size()
                               && text.at(i + 1) == quote && text.at(i + 2) == quote))) {
                        i += delimiter;
                        closed = true;
                        break;
                    } else {
                        ++i;
                    }
                }
                if (!closed && (triple || quote == QLatin1Char('`')))
                    state = triple ? (quote == QLatin1Char('"') ? 2 : 3) : 4;
                color(start, i - start, string);
                continue;
            }
            if (text.at(i).isDigit()) {
                while (++i < text.size() && (text.at(i).isLetterOrNumber()
                        || text.at(i) == QLatin1Char('.') || text.at(i) == QLatin1Char('_'))) {}
                color(start, i - start, number);
                continue;
            }
            if (text.at(i).isLetter() || text.at(i) == QLatin1Char('_')) {
                while (++i < text.size() && (text.at(i).isLetterOrNumber() || text.at(i) == QLatin1Char('_'))) {}
                const QString word = text.mid(start, i - start);
                if (keywords.contains(sql ? word.toLower() : word)) {
                    color(start, i - start, keyword);
                } else {
                    int next = i;
                    while (next < text.size() && text.at(next).isSpace()) ++next;
                    if (next < text.size() && text.at(next) == QLatin1Char('('))
                        color(start, i - start, function);
                }
                continue;
            }
            ++i;
        }
        setCurrentBlockState(state);
    }
};

bool permittedLink(const QString &href)
{
    const QUrl url(href);
    return url.isValid() && (url.scheme() == QLatin1String("https")
                            || url.scheme() == QLatin1String("http")
                            || url.scheme() == QLatin1String("mailto"));
}

constexpr int MaximumMathResources = 128;
constexpr qint64 MathPixelBudget = 2 * 1024 * 1024;

QUrl mathResourceUrl(int index)
{
    // A fixed, bounded set of slots in each QTextDocument, not a global cache or
    // an input URL allowlist. Every source image is removed before these exist.
    return QUrl(QStringLiteral("chat-math:/%1").arg(index));
}

struct MathSpan {
    qsizetype start;
    qsizetype length;
    qsizetype bodyStart;
    qsizetype bodyLength;
    bool display;
    bool complete;
    bool eligible = false;
    int first = -1;
    int last = -1;
};

bool escapedAt(QStringView source, qsizetype position)
{
    qsizetype backslashes = 0;
    while (position > 0 && source.at(--position) == QLatin1Char('\\'))
        ++backslashes;
    return backslashes % 2 != 0;
}

QList<MathSpan> mathSpans(QStringView source)
{
    QList<MathSpan> spans;
    qsizetype position = 0;
    while (position < source.size()) {
        if (source.at(position) != QLatin1Char('$') || escapedAt(source, position)) {
            ++position;
            continue;
        }
        const qsizetype start = position;
        while (position < source.size() && source.at(position) == QLatin1Char('$'))
            ++position;
        const qsizetype delimiter = position - start;
        if (delimiter > 2 || (delimiter == 1 && (position == source.size()
                || source.at(position).isSpace())))
            continue;
        const qsizetype bodyStart = position;
        bool complete = false;
        while (position < source.size()) {
            if (delimiter == 1 && (source.at(position) == QLatin1Char('\n')
                                   || source.at(position) == QLatin1Char('\r')))
                break;
            if (source.at(position) != QLatin1Char('$') || escapedAt(source, position)) {
                ++position;
                continue;
            }
            const qsizetype close = position;
            while (position < source.size() && source.at(position) == QLatin1Char('$'))
                ++position;
            if (position - close == delimiter && (delimiter == 2
                    || (close > bodyStart && !source.at(close - 1).isSpace()
                        && (position == source.size() || !source.at(position).isDigit())))) {
                spans.append({start, position - start, bodyStart, close - bodyStart,
                              delimiter == 2, true});
                complete = true;
                break;
            }
        }
        if (!complete)
            spans.append({start, position - start, bodyStart, position - bodyStart,
                          delimiter == 2, false});
    }
    return spans;
}

QString mathMarker(const QString &prefix, qsizetype index, bool opening)
{
    return prefix + QString::number(index) + (opening ? QLatin1Char('A') : QLatin1Char('B'));
}

// Keep all Markdown syntax in the context probe: only dollar delimiters change.
// Qt, rather than a second partial Markdown grammar, decides which ranges are
// code, anchors, images, table cells or ordinary prose.
QString protectMath(const QString &source, const QList<MathSpan> &spans,
                    const QString &prefix, bool probe)
{
    QString result;
    result.reserve(source.size());
    qsizetype previous = 0;
    for (qsizetype i = 0; i < spans.size(); ++i) {
        const auto &span = spans[i];
        if (!probe && !span.eligible)
            continue;
        result += QStringView(source).mid(previous, span.start - previous);
        result += mathMarker(prefix, i, true);
        if (probe) {
            result += QStringView(source).mid(span.bodyStart, span.bodyLength);
            result += mathMarker(prefix, i, false);
        }
        previous = span.start + span.length;
    }
    result += QStringView(source).mid(previous);
    return result;
}

int markerIndex(QStringView text, qsizetype &end, qsizetype count)
{
    const qsizetype start = end;
    while (end < text.size() && text.at(end) >= QLatin1Char('0') && text.at(end) <= QLatin1Char('9'))
        ++end;
    bool valid = false;
    const int index = text.mid(start, end - start).toInt(&valid);
    return valid && index >= 0 && index < count ? index : -1;
}

void locateMathMarkers(QTextDocument *document, QList<MathSpan> &spans, const QString &prefix)
{
    for (auto &span : spans) {
        span.first = -1;
        span.last = -1;
    }
    for (auto block = document->begin(); block.isValid(); block = block.next()) {
        const QString text = block.text();
        qsizetype position = 0;
        while ((position = text.indexOf(prefix, position)) >= 0) {
            qsizetype end = position + prefix.size();
            const int index = markerIndex(text, end, spans.size());
            if (index >= 0 && end < text.size()) {
                if (text.at(end) == QLatin1Char('A'))
                    spans[index].first = block.position() + int(position);
                else if (text.at(end) == QLatin1Char('B'))
                    spans[index].last = block.position() + int(end + 1);
            }
            position = end;
        }
    }
}

bool mathContext(QTextDocument *document, int start, int end)
{
    if (start < 0 || end <= start)
        return false;
    const auto block = document->findBlock(start);
    // Multiline display math is one Markdown paragraph. Never collapse actual
    // paragraph, list, table-cell or code boundaries to manufacture a formula.
    if (!block.isValid() || block != document->findBlock(end - 1))
        return false;
    const auto blockFormat = block.blockFormat();
    if (blockFormat.hasProperty(QTextFormat::BlockCodeFence)
            || blockFormat.hasProperty(QTextFormat::BlockCodeLanguage)
            || blockFormat.nonBreakableLines())
        return false;
    for (auto it = block.begin(); !it.atEnd(); ++it) {
        const auto fragment = it.fragment();
        if (fragment.position() >= end)
            break;
        if (fragment.position() + fragment.length() <= start)
            continue;
        const auto format = fragment.charFormat();
        if (format.isAnchor() || format.isImageFormat() || format.fontFixedPitch()
                || (format.hasProperty(QTextFormat::FontStyleHint)
                    && format.fontStyleHint() == QFont::Monospace))
            return false;
    }
    return true;
}

QString literalMarkers(const QString &text, const QString &source,
                       const QList<MathSpan> &spans, const QString &prefix)
{
    if (prefix.isEmpty() || !text.contains(prefix))
        return text;
    QString result;
    qsizetype previous = 0;
    qsizetype position = 0;
    while ((position = text.indexOf(prefix, position)) >= 0) {
        qsizetype end = position + prefix.size();
        const int index = markerIndex(text, end, spans.size());
        if (index >= 0 && end < text.size() && text.at(end) == QLatin1Char('A')) {
            const auto &span = spans[index];
            result += QStringView(text).mid(previous, position - previous);
            result += QStringView(source).mid(span.start, span.length);
            previous = end + 1;
        }
        position = end;
    }
    result += QStringView(text).mid(previous);
    return result;
}

void insertMath(QTextCursor cursor, const QTextImageFormat &image, bool display)
{
    if (!display) {
        cursor.insertImage(image);
        return;
    }
    const auto originalFormat = cursor.blockFormat();
    auto continuationFormat = originalFormat;
    continuationFormat.clearProperty(QTextFormat::ObjectIndex);
    cursor.removeSelectedText();
    const QString text = cursor.block().text();
    const bool before = !QStringView(text).left(cursor.positionInBlock()).trimmed().isEmpty();
    const bool after = !QStringView(text).mid(cursor.positionInBlock()).trimmed().isEmpty();
    if (before)
        cursor.insertBlock(continuationFormat);
    auto displayFormat = cursor.blockFormat();
    displayFormat.setAlignment(Qt::AlignHCenter);
    displayFormat.setTopMargin(qMax<qreal>(displayFormat.topMargin(), 6));
    displayFormat.setBottomMargin(qMax<qreal>(displayFormat.bottomMargin(), 6));
    cursor.setBlockFormat(displayFormat);
    cursor.insertImage(image);
    if (after)
        cursor.insertBlock(continuationFormat);
}
}

ChatMarkdownDocument::ChatMarkdownDocument(QObject *parent)
    : QObject(parent), m_parser(new IsolatedDocument(this)) {}

ChatMarkdownDocument::~ChatMarkdownDocument()
{
    releaseMathResources();
}

void ChatMarkdownDocument::setDocument(QQuickTextDocument *target)
{
    if (m_target == target)
        return;
    disconnect(m_fontConnection);
    releaseMathResources();
    m_target = target;
    delete m_highlighter.data();
    m_text = target ? target->textDocument() : nullptr;
    if (m_text) {
        // Qt's accessible Text interface can already hold this document. Replacing it
        // invalidates existing cursors (including screen-reader queries during a stream).
        m_parser->setDefaultFont(m_text->defaultFont());
        m_text->setDocumentMargin(0);
        m_text->setUndoRedoEnabled(false);
        m_highlighter = new CodeHighlighter(m_text);
        m_highlighter->setParent(this);
        updateColors();
        render();
        // QQuickTextDocument belongs to the actual editor. Listen to its public
        // font property without depending on a private QQuickTextEdit C++ type.
        if (auto *editor = target->parent()) {
            const int index = editor->metaObject()->indexOfProperty("font");
            if (index >= 0) {
                const auto property = editor->metaObject()->property(index);
                if (property.hasNotifySignal()) {
                    m_fontConnection = connect(editor, property.notifySignal(), this,
                            metaObject()->method(metaObject()->indexOfSlot("syncFont()")));
                }
            }
        }
    }
    emit documentChanged();
}

void ChatMarkdownDocument::syncFont()
{
    if (!m_text)
        return;
    QFont font = m_text->defaultFont();
    if (m_target && m_target->parent()) {
        const auto value = m_target->parent()->property("font");
        if (value.canConvert<QFont>())
            font = value.value<QFont>();
    }
    if (font != m_parser->defaultFont()) {
        m_parser->setDefaultFont(font);
        render();
    }
}

void ChatMarkdownDocument::releaseMathResources()
{
    if (!m_mathResourceCount)
        return;
    QImage empty(1, 1, QImage::Format_ARGB32_Premultiplied);
    empty.fill(Qt::transparent);
    for (int index = 0; index < m_mathResourceCount; ++index) {
        const auto url = mathResourceUrl(index);
        m_parser->addResource(QTextDocument::ImageResource, url, empty);
        if (m_text)
            m_text->addResource(QTextDocument::ImageResource, url, empty);
    }
    m_mathResourceCount = 0;
}

void ChatMarkdownDocument::setSource(const QString &source)
{
    if (m_source == source)
        return;
    m_source = source;
    render();
    emit sourceChanged();
}

void ChatMarkdownDocument::setForeground(const QColor &color)
{
    if (color == m_foreground)
        return;
    m_foreground = color;
    updateColors();
    if (m_mathResourceCount)
        render();
    emit colorsChanged();
}

void ChatMarkdownDocument::setBackground(const QColor &color)
{
    if (color == m_background)
        return;
    m_background = color;
    updateColors();
    emit colorsChanged();
}

void ChatMarkdownDocument::updateColors()
{
    if (auto *highlighter = static_cast<CodeHighlighter *>(m_highlighter.data())) {
        highlighter->foreground = m_foreground;
        highlighter->background = m_background;
        highlighter->rehighlight();
    }
}

QString ChatMarkdownDocument::plainText() const
{
    if (!m_text)
        return {};
    if (!m_mathResourceCount)
        return m_text->toPlainText();
    QString text;
    for (auto block = m_text->begin(); block.isValid(); block = block.next()) {
        if (block != m_text->begin())
            text += QLatin1Char('\n');
        for (auto it = block.begin(); !it.atEnd(); ++it) {
            const auto fragment = it.fragment();
            const auto format = fragment.charFormat();
            text += format.isImageFormat() ? format.stringProperty(QTextFormat::ImageAltText)
                                          : fragment.text();
        }
    }
    text.replace(QChar::Nbsp, QLatin1Char(' '));
    text.replace(QChar::LineSeparator, QLatin1Char('\n'));
    text.replace(QChar::ParagraphSeparator, QLatin1Char('\n'));
    return text;
}

void ChatMarkdownDocument::render()
{
    if (!m_text)
        return;
    releaseMathResources();
    const auto flags = QTextDocument::MarkdownFeatures(QTextDocument::MarkdownDialectGitHub) | QTextDocument::MarkdownNoHTML;
    auto spans = mathSpans(m_source);
    QString prefix;
    if (!spans.isEmpty()) {
        prefix = QStringLiteral("GXDEMath") + QUuid::createUuid().toString(QUuid::Id128);
        while (m_source.contains(prefix))
            prefix += QLatin1Char('Z');
        m_parser->setMarkdown(protectMath(m_source, spans, prefix, true), flags);
        locateMathMarkers(m_parser, spans, prefix);
        for (auto &span : spans)
            span.eligible = mathContext(m_parser, span.first, span.last);
        m_parser->setMarkdown(protectMath(m_source, spans, prefix, false), flags);
    } else {
        m_parser->setMarkdown(m_source, flags);
    }
    struct Replacement { int position; int length; QString label; };
    QList<Replacement> images;
    QList<QTextCursor> unsafeLinks;
    for (QTextBlock block = m_parser->begin(); block.isValid(); block = block.next()) {
        auto blockFormat = block.blockFormat();
        if (blockFormat.hasProperty(QTextFormat::BlockCodeFence)
                || blockFormat.hasProperty(QTextFormat::BlockCodeLanguage)) {
            // The real TextArea's Wrap/NoWrap setting owns visual wrapping.
            // This does not alter the separately held, verbatim code source.
            blockFormat.setNonBreakableLines(false);
            QTextCursor(block).setBlockFormat(blockFormat);
        }
        for (auto it = block.begin(); !it.atEnd(); ++it) {
            const QTextFragment fragment = it.fragment();
            auto format = fragment.charFormat();
            if (format.isAnchor()) {
                const QString href = literalMarkers(format.anchorHref(), m_source, spans, prefix);
                if (href != format.anchorHref()) {
                    format.setAnchorHref(href);
                    QTextCursor cursor(m_parser);
                    cursor.setPosition(fragment.position());
                    cursor.setPosition(fragment.position() + fragment.length(), QTextCursor::KeepAnchor);
                    cursor.setCharFormat(format);
                }
            }
            if (format.isImageFormat()) {
                const QString alt = literalMarkers(format.stringProperty(QTextFormat::ImageAltText),
                                                   m_source, spans, prefix);
                images.append({fragment.position(), fragment.length(), alt.isEmpty()
                        ? tr("[图片未自动加载]") : tr("[图片：%1；未自动加载]").arg(alt)});
            } else if (format.isAnchor() && !permittedLink(format.anchorHref())) {
                QTextCursor cursor(m_parser);
                cursor.setPosition(fragment.position());
                cursor.setPosition(fragment.position() + fragment.length(), QTextCursor::KeepAnchor);
                unsafeLinks.append(cursor);
            }
        }
    }
    for (auto &cursor : unsafeLinks) {
        auto format = cursor.charFormat();
        format.setAnchor(false);
        format.setAnchorHref({});
        format.setFontUnderline(false);
        cursor.setCharFormat(format);
    }
    for (auto it = images.crbegin(); it != images.crend(); ++it) {
        QTextCursor cursor(m_parser);
        cursor.setPosition(it->position);
        cursor.setPosition(it->position + it->length, QTextCursor::KeepAnchor);
        cursor.insertText(it->label, QTextCharFormat());
    }
    // Unconditionally strip source images before creating any trusted image.
    // A user-supplied chat-math: URL receives exactly the same treatment as file:
    // or https:; knowing a resource slot never grants permission to use it.
    struct MathResource { QUrl url; QImage image; };
    QList<MathResource> resources;
    qint64 remainingPixels = MathPixelBudget;
    if (!spans.isEmpty()) {
        locateMathMarkers(m_parser, spans, prefix);
        for (qsizetype i = spans.size(); i-- > 0;) {
            const auto &span = spans[i];
            if (!span.eligible || span.first < 0)
                continue;
            QTextCursor cursor(m_parser);
            cursor.setPosition(span.first);
            const int end = span.first + int(mathMarker(prefix, i, true).size());
            cursor.setPosition(end, QTextCursor::KeepAnchor);
            const auto characterFormat = cursor.charFormat();
            const QString literal = m_source.mid(span.start, span.length);
            QImage image;
            if (span.complete && m_mathResourceCount < MaximumMathResources
                    && mathContext(m_parser, span.first, end)) {
                image = MathTypesetter::render(QStringView(m_source).mid(span.bodyStart, span.bodyLength),
                        characterFormat.font().resolve(m_parser->defaultFont()),
                        m_foreground, span.display, remainingPixels);
            }
            if (image.isNull()) {
                cursor.insertText(literal, characterFormat);
                continue;
            }
            remainingPixels -= qint64(image.width()) * image.height();
            const auto url = mathResourceUrl(m_mathResourceCount++);
            m_parser->addResource(QTextDocument::ImageResource, url, image);
            resources.append({url, image});
            QTextImageFormat imageFormat;
            imageFormat.setName(url.toString());
            imageFormat.setWidth(image.width() / image.devicePixelRatio());
            imageFormat.setHeight(image.height() / image.devicePixelRatio());
            imageFormat.setVerticalAlignment(QTextCharFormat::AlignMiddle);
            imageFormat.setProperty(QTextFormat::ImageAltText, literal);
            imageFormat.setToolTip(literal);
            insertMath(cursor, imageFormat, span.display);
        }
    }
    formatMarkdownTables(m_parser->rootFrame());
    // Qt Quick reads ordinary pre-registered QImages. A QTextObjectInterface's
    // drawObject() would only work in QTextDocument's QPainter layout, not here.
    // Copy native rich text, never HTML, after sanitization and math replacement.
    m_text->clear();
    for (const auto &resource : resources)
        m_text->addResource(QTextDocument::ImageResource, resource.url, resource.image);
    QTextCursor output(m_text);
    output.setBlockFormat(m_parser->begin().blockFormat());
    output.insertFragment(QTextDocumentFragment(m_parser));
    m_highlighter->rehighlight();
    m_text->setModified(false);
    emit rendered();
}
