#include "MathTypesetter.h"

#include <QFontInfo>
#include <QFontMetricsF>
#include <QPainter>
#include <QPainterPath>
#include <QtMath>

#include <utility>
#include <vector>

namespace {
constexpr int MaximumExpressionLength = 2048;
constexpr int MaximumNodes = 1024;
constexpr int MaximumDepth = 24;
constexpr int RasterScale = 2;

struct Child {
    int index;
    qreal x = 0;
    qreal y = 0;
};

struct Node {
    enum Kind { Text, Space, Row, Fraction, Radical, Scripts } kind = Text;
    QString text;
    bool italic = false;
    std::vector<Child> children;
    qreal width = 0;
    qreal ascent = 0;
    qreal descent = 0;
    qreal inset = 0;
    qreal spacing = 0;
    qreal ruleWidth = 0;
    QFont font;
    QPainterPath rules;
};

// The grammar deliberately has no expansion, macros, environments or resource
// commands. Any unconsumed/unknown syntax rejects the entire expression.
class Formula final
{
public:
    Formula(QStringView source, const QFont &font, bool display)
        : m_source(source), m_font(font), m_display(display),
          m_pixels(QFontInfo(font).pixelSize()) {}

    QImage image(const QColor &color, qint64 pixelBudget)
    {
        if (m_source.isEmpty() || m_source.size() > MaximumExpressionLength
                || m_pixels <= 0 || m_pixels > 256 || pixelBudget <= 0)
            return {};
        const int root = row(QChar(), 0);
        if (root < 0 || m_position != m_source.size())
            return {};
        layout(root, m_display ? 1.12 : 1.0);
        const auto &box = m_nodes[root];
        constexpr qreal padding = 2;
        const int width = qCeil((box.width + 2 * padding) * RasterScale);
        const int height = qCeil((box.ascent + box.descent + 2 * padding) * RasterScale);
        if (width <= 0 || height <= 0 || width > 4096 || height > 2048
                || qint64(width) * height > qMin<qint64>(pixelBudget, 1024 * 1024))
            return {};
        QImage result(width, height, QImage::Format_ARGB32_Premultiplied);
        if (result.isNull())
            return {};
        result.setDevicePixelRatio(RasterScale);
        result.fill(Qt::transparent);
        QPainter painter(&result);
        painter.setRenderHints(QPainter::Antialiasing | QPainter::TextAntialiasing);
        painter.translate(padding, padding + box.ascent);
        paint(painter, root, color);
        return result;
    }

private:
    int append(Node node)
    {
        if (m_nodes.size() >= MaximumNodes)
            return -1;
        m_nodes.push_back(std::move(node));
        return int(m_nodes.size()) - 1;
    }

    void spaces()
    {
        while (m_position < m_source.size() && m_source.at(m_position).isSpace())
            ++m_position;
    }

    int row(QChar closing, int depth)
    {
        if (depth > MaximumDepth)
            return -1;
        Node result;
        result.kind = Node::Row;
        while (m_position < m_source.size()) {
            if (!closing.isNull() && m_source.at(m_position) == closing) {
                ++m_position;
                return result.children.empty() ? -1 : append(std::move(result));
            }
            if (m_source.at(m_position).isSpace()) {
                spaces();
                if (!result.children.empty() && m_position < m_source.size()
                        && (closing.isNull() || m_source.at(m_position) != closing)) {
                    Node space;
                    space.kind = Node::Space;
                    space.spacing = 0.23;
                    const int index = append(std::move(space));
                    if (index < 0)
                        return -1;
                    result.children.push_back({index});
                }
                continue;
            }
            int base = atom(depth + 1);
            if (base < 0)
                return -1;
            int superscript = -1;
            int subscript = -1;
            for (;;) {
                const qsizetype beforeSpaces = m_position;
                spaces();
                if (m_position == m_source.size()
                        || (m_source.at(m_position) != QLatin1Char('^')
                            && m_source.at(m_position) != QLatin1Char('_'))) {
                    m_position = beforeSpaces;
                    break;
                }
                const bool upper = m_source.at(m_position++) == QLatin1Char('^');
                int &script = upper ? superscript : subscript;
                if (script >= 0)
                    return -1;
                script = argument(depth + 1);
                if (script < 0)
                    return -1;
            }
            if (superscript >= 0 || subscript >= 0) {
                Node scripts;
                scripts.kind = Node::Scripts;
                scripts.children = {{base}, {superscript}, {subscript}};
                base = append(std::move(scripts));
                if (base < 0)
                    return -1;
            }
            result.children.push_back({base});
        }
        return closing.isNull() && !result.children.empty() ? append(std::move(result)) : -1;
    }

    int argument(int depth)
    {
        spaces();
        return atom(depth + 1);
    }

    int atom(int depth)
    {
        if (depth > MaximumDepth || m_position == m_source.size())
            return -1;
        const QChar character = m_source.at(m_position++);
        if (character == QLatin1Char('{'))
            return row(QLatin1Char('}'), depth + 1);
        if (character == QLatin1Char('}') || character == QLatin1Char('^')
                || character == QLatin1Char('_') || character == QLatin1Char('$')
                || character == QLatin1Char('`') || character == QLatin1Char('&')
                || character == QLatin1Char('#') || character == QLatin1Char('%')
                || !character.isPrint())
            return -1;
        if (character == QLatin1Char('\\'))
            return command(depth + 1);
        Node text;
        text.italic = character.isLetter();
        if (character.isHighSurrogate()) {
            if (m_position == m_source.size() || !m_source.at(m_position).isLowSurrogate())
                return -1;
            text.text = m_source.mid(m_position - 1, 2).toString();
            ++m_position;
        } else {
            if (character.isLowSurrogate())
                return -1;
            text.text = QString(character);
        }
        return append(std::move(text));
    }

    int command(int depth)
    {
        if (depth > MaximumDepth || m_position == m_source.size())
            return -1;
        const qsizetype start = m_position;
        while (m_position < m_source.size()
               && ((m_source.at(m_position) >= QLatin1Char('a') && m_source.at(m_position) <= QLatin1Char('z'))
                   || (m_source.at(m_position) >= QLatin1Char('A') && m_source.at(m_position) <= QLatin1Char('Z'))))
            ++m_position;
        if (m_position == start) {
            const QChar escaped = m_source.at(m_position++);
            Node node;
            if (escaped == QLatin1Char(',') || escaped == QLatin1Char(';')
                    || escaped == QLatin1Char(':') || escaped == QLatin1Char(' ')) {
                node.kind = Node::Space;
                node.spacing = escaped == QLatin1Char(',') ? 0.17 : 0.28;
            } else if (escaped == QLatin1Char('{') || escaped == QLatin1Char('}')
                       || escaped == QLatin1Char('_') || escaped == QLatin1Char('^')) {
                node.text = QString(escaped);
            } else {
                return -1;
            }
            return append(std::move(node));
        }
        const QStringView name = m_source.mid(start, m_position - start);
        if (name == QLatin1String("frac") || name == QLatin1String("dfrac")
                || name == QLatin1String("tfrac")) {
            const int numerator = argument(depth + 1);
            if (numerator < 0)
                return -1;
            const int denominator = argument(depth + 1);
            if (denominator < 0)
                return -1;
            Node fraction;
            fraction.kind = Node::Fraction;
            fraction.children = {{numerator}, {denominator}};
            return append(std::move(fraction));
        }
        if (name == QLatin1String("sqrt")) {
            spaces();
            int index = -1;
            if (m_position < m_source.size() && m_source.at(m_position) == QLatin1Char('[')) {
                ++m_position;
                index = row(QLatin1Char(']'), depth + 1);
                if (index < 0)
                    return -1;
            }
            const int body = argument(depth + 1);
            if (body < 0)
                return -1;
            Node radical;
            radical.kind = Node::Radical;
            radical.children = {{body}, {index}};
            return append(std::move(radical));
        }
        if (name == QLatin1String("text")) {
            spaces();
            if (m_position == m_source.size() || m_source.at(m_position++) != QLatin1Char('{'))
                return -1;
            const qsizetype textStart = m_position;
            while (m_position < m_source.size() && m_source.at(m_position) != QLatin1Char('}')) {
                const QChar c = m_source.at(m_position++);
                if (c == QLatin1Char('{') || c == QLatin1Char('\\') || !c.isPrint())
                    return -1;
            }
            if (m_position == m_source.size() || m_position == textStart)
                return -1;
            Node text;
            text.text = m_source.mid(textStart, m_position++ - textStart).toString();
            return append(std::move(text));
        }
        struct Symbol { const char *command; char16_t character; bool italic; };
        static constexpr Symbol symbols[] = {
            {"alpha", u'α', true}, {"beta", u'β', true}, {"gamma", u'γ', true},
            {"delta", u'δ', true}, {"epsilon", u'ε', true}, {"theta", u'θ', true},
            {"lambda", u'λ', true}, {"mu", u'μ', true}, {"pi", u'π', true},
            {"rho", u'ρ', true}, {"sigma", u'σ', true}, {"phi", u'φ', true},
            {"omega", u'ω', true}, {"Delta", u'Δ', false}, {"Sigma", u'Σ', false},
            {"Omega", u'Ω', false}, {"cdot", u'·', false}, {"times", u'×', false},
            {"div", u'÷', false}, {"pm", u'±', false}, {"mp", u'∓', false},
            {"le", u'≤', false}, {"leq", u'≤', false}, {"ge", u'≥', false},
            {"geq", u'≥', false}, {"ne", u'≠', false}, {"neq", u'≠', false},
            {"approx", u'≈', false}, {"infty", u'∞', false}, {"in", u'∈', false},
            {"to", u'→', false}, {"partial", u'∂', false}, {"nabla", u'∇', false}
        };
        for (const auto &symbol : symbols) {
            if (name == QLatin1String(symbol.command)) {
                Node node;
                node.text = QString(QChar(symbol.character));
                node.italic = symbol.italic;
                return append(std::move(node));
            }
        }
        if (name == QLatin1String("sin") || name == QLatin1String("cos")
                || name == QLatin1String("tan") || name == QLatin1String("log")
                || name == QLatin1String("ln") || name == QLatin1String("exp")) {
            Node node;
            node.text = name.toString();
            return append(std::move(node));
        }
        return -1;
    }

    void include(Node &parent, const Child &child)
    {
        const auto &box = m_nodes[child.index];
        parent.ascent = qMax(parent.ascent, box.ascent - child.y);
        parent.descent = qMax(parent.descent, box.descent + child.y);
    }

    void layout(int index, qreal scale)
    {
        auto &node = m_nodes[index];
        const qreal em = qMax<qreal>(6, m_pixels * scale);
        if (node.kind == Node::Text) {
            node.font = m_font;
            node.font.setPixelSize(qRound(em));
            node.font.setItalic(m_font.italic() || node.italic);
            const QFontMetricsF metrics(node.font);
            const QRectF ink = metrics.boundingRect(node.text);
            node.inset = qMax<qreal>(0, -ink.left());
            node.width = qMax(metrics.horizontalAdvance(node.text), ink.right()) + node.inset;
            node.ascent = qMax(metrics.ascent(), -ink.top());
            node.descent = qMax(metrics.descent(), ink.bottom());
            return;
        }
        if (node.kind == Node::Space) {
            node.width = em * node.spacing;
            return;
        }
        if (node.kind == Node::Row) {
            for (auto &child : node.children) {
                layout(child.index, scale);
                child.x = node.width;
                node.width += m_nodes[child.index].width;
                include(node, child);
            }
            return;
        }
        node.ruleWidth = qMax<qreal>(0.65, em * 0.055);
        if (node.kind == Node::Fraction) {
            for (auto &child : node.children)
                layout(child.index, scale * (m_display ? 0.9 : 0.85));
            auto &top = node.children[0];
            auto &bottom = node.children[1];
            const auto &numerator = m_nodes[top.index];
            const auto &denominator = m_nodes[bottom.index];
            const qreal axis = -0.25 * em;
            const qreal gap = 0.16 * em + node.ruleWidth / 2;
            node.width = qMax(numerator.width, denominator.width) + 0.28 * em;
            top.x = (node.width - numerator.width) / 2;
            top.y = axis - gap - numerator.descent;
            bottom.x = (node.width - denominator.width) / 2;
            bottom.y = axis + gap + denominator.ascent;
            include(node, top);
            include(node, bottom);
            node.rules.moveTo(0, axis);
            node.rules.lineTo(node.width, axis);
            return;
        }
        if (node.kind == Node::Radical) {
            auto &body = node.children[0];
            auto &rootIndex = node.children[1];
            layout(body.index, scale);
            const auto &radicand = m_nodes[body.index];
            const qreal top = -radicand.ascent - 0.12 * em - node.ruleWidth / 2;
            qreal inset = 0;
            if (rootIndex.index >= 0) {
                layout(rootIndex.index, scale * 0.55);
                const auto &degree = m_nodes[rootIndex.index];
                inset = qMax<qreal>(0, degree.width - 0.45 * em);
                rootIndex.y = top + 0.4 * em - degree.descent;
                include(node, rootIndex);
            }
            body.x = inset + 0.78 * em;
            node.width = body.x + radicand.width + 0.12 * em;
            include(node, body);
            node.ascent = qMax(node.ascent, -top + node.ruleWidth / 2);
            node.descent = qMax(node.descent, 0.08 * em + node.ruleWidth / 2);
            node.rules.moveTo(inset + 0.04 * em, -0.12 * em);
            node.rules.lineTo(inset + 0.18 * em, -0.22 * em);
            node.rules.lineTo(inset + 0.36 * em, 0.08 * em);
            node.rules.lineTo(inset + 0.65 * em, top);
            node.rules.lineTo(node.width, top);
            return;
        }
        auto &base = node.children[0];
        auto &upper = node.children[1];
        auto &lower = node.children[2];
        layout(base.index, scale);
        const auto &baseBox = m_nodes[base.index];
        node.width = baseBox.width;
        include(node, base);
        qreal scriptWidth = 0;
        if (upper.index >= 0) {
            layout(upper.index, scale * 0.7);
            const auto &box = m_nodes[upper.index];
            upper.x = baseBox.width + 0.06 * em;
            upper.y = -qMax(0.65 * em, baseBox.ascent - 0.3 * em);
            upper.y = qMin(upper.y, -0.2 * em - box.descent);
            scriptWidth = box.width;
        }
        if (lower.index >= 0) {
            layout(lower.index, scale * 0.7);
            const auto &box = m_nodes[lower.index];
            lower.x = baseBox.width + 0.06 * em;
            lower.y = qMax(0.32 * em, baseBox.descent + 0.12 * em + 0.3 * box.ascent);
            if (upper.index >= 0) {
                const auto &upperBox = m_nodes[upper.index];
                lower.y = qMax(lower.y, upper.y + upperBox.descent + 0.18 * em + box.ascent);
            }
            scriptWidth = qMax(scriptWidth, box.width);
        }
        for (const auto &child : node.children)
            if (child.index >= 0)
                include(node, child);
        node.width += scriptWidth + 0.06 * em;
    }

    void paint(QPainter &painter, int index, const QColor &color) const
    {
        const auto &node = m_nodes[index];
        if (node.kind == Node::Text) {
            painter.setPen(color);
            painter.setFont(node.font);
            painter.drawText(QPointF(node.inset, 0), node.text);
        }
        if (!node.rules.isEmpty()) {
            painter.setPen(QPen(color, node.ruleWidth, Qt::SolidLine, Qt::SquareCap, Qt::MiterJoin));
            painter.drawPath(node.rules);
        }
        for (const auto &child : node.children) {
            if (child.index < 0)
                continue;
            painter.save();
            painter.translate(child.x, child.y);
            paint(painter, child.index, color);
            painter.restore();
        }
    }

    QStringView m_source;
    QFont m_font;
    bool m_display;
    int m_pixels;
    qsizetype m_position = 0;
    std::vector<Node> m_nodes;
};
}

QImage MathTypesetter::render(QStringView expression, const QFont &font, const QColor &color,
                              bool display, qint64 pixelBudget)
{
    return Formula(expression, font, display).image(color, pixelBudget);
}
