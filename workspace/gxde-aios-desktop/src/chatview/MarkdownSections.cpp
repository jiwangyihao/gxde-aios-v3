#include "MarkdownSections.h"
#include "platform/DesktopServices.h"
#include <algorithm>

namespace {
struct Line { qsizetype start, end, next; };
Line lineAt(QStringView text, qsizetype pos) {
    qsizetype end = pos;
    while (end < text.size() && text[end] != u'\n' && text[end] != u'\r') ++end;
    qsizetype next = end;
    if (next < text.size() && text[next] == u'\r') ++next;
    if (next < text.size() && text[next] == u'\n') ++next;
    return {pos, end, next};
}
bool blank(QChar ch) { return ch == u' ' || ch == u'\t'; }
bool blankLine(QStringView line) {
    return std::all_of(line.begin(), line.end(), blank);
}
// Consume exactly the blockquote markers, not the indentation or text following them.
qsizetype quotePrefix(QStringView line, int &depth, int maximum = -1) {
    qsizetype pos = 0;
    depth = 0;
    while (maximum < 0 || depth < maximum) {
        qsizetype p = pos;
        while (p < line.size() && p - pos < 3 && line[p] == u' ') ++p;
        if (p == line.size() || line[p] != u'>') break;
        ++depth;
        pos = p + 1;
        if (pos < line.size() && line[pos] == u' ') ++pos;
    }
    return pos;
}
qsizetype spaces(QStringView line, qsizetype p, int max) {
    qsizetype start = p;
    while (p < line.size() && p-start < max && line[p] == u' ') ++p;
    return p;
}
// A marker on the same line as a fence is container syntax, not code.
qsizetype listPrefix(QStringView line, qsizetype p) {
    if (p == line.size()) return p;
    qsizetype end = p;
    if (line[p] == u'-' || line[p] == u'+' || line[p] == u'*') ++end;
    else {
        while (end < line.size() && end-p < 9 && line[end] >= u'0' && line[end] <= u'9') ++end;
        if (end == p || end == line.size() || (line[end] != u'.' && line[end] != u')')) return p;
        ++end;
    }
    if (end == line.size() || line[end] != u' ') return p;
    return spaces(line, end, 4);
}
qsizetype indentEnd(QStringView line, qsizetype p, int columns) {
    int taken = 0;
    while (p < line.size() && taken < columns && blank(line[p])) {
        taken += line[p++] == u'\t' ? 4 - taken % 4 : 1;
    }
    return p;
}
int leadingColumns(QStringView line, qsizetype p) {
    int columns = 0;
    while (p < line.size() && blank(line[p])) columns += line[p++] == u'\t' ? 4 - columns % 4 : 1;
    return columns;
}
qsizetype fenceEnd(QStringView line, qsizetype p, QChar marker) {
    while (p < line.size() && line[p] == marker) ++p;
    return p;
}
}

QList<MarkdownSections::Section> MarkdownSections::scan(QStringView text) {
    QList<Section> rows;
    qsizetype prose = 0, pos = 0;
    bool afterBlank = true;
    const auto flushProse = [&](qsizetype end) {
        if (end > prose && !text.sliced(prose, end-prose).trimmed().isEmpty()) rows.append({prose,end});
    };
    while (pos < text.size()) {
        const Line head = lineAt(text,pos);
        const QStringView line = text.sliced(pos,head.end-pos);
        int depth = 0;
        const qsizetype q = quotePrefix(line,depth);
        const qsizetype p = spaces(line,q,3);
        const qsizetype marker = listPrefix(line,p);
        const QChar ch = marker < line.size() ? line[marker] : QChar();
        const qsizetype markerEnd = (ch == u'`' || ch == u'~') ? fenceEnd(line,marker,ch) : marker;
        const qsizetype length = markerEnd-marker;
        if (length >= 3 && (ch != u'`' || !line.sliced(markerEnd).contains(u'`'))) {
            flushProse(pos);
            // Only a list container owns indentation inside the fence. An indented
            // top-level opening delimiter must not strip bytes from copied source.
            const int indent = marker == p ? 0 : int(marker-q);
            qsizetype lang = markerEnd;
            while (lang < line.size() && blank(line[lang])) ++lang;
            qsizetype langEnd = lang;
            while (langEnd < line.size() && !line[langEnd].isSpace()) ++langEnd;
            qsizetype end = head.next, bodyEnd = head.next;
            while (end < text.size()) {
                const Line candidate = lineAt(text,end);
                const QStringView value = text.sliced(end,candidate.end-end);
                int actualDepth;
                const qsizetype prefix = quotePrefix(value,actualDepth,depth);
                if (actualDepth < depth) break;
                const qsizetype first = spaces(value,prefix,3+indent);
                const qsizetype run = fenceEnd(value,first,ch);
                if (run-first >= length && blankLine(value.sliced(run))) { end=candidate.next; break; }
                end = bodyEnd = candidate.next;
            }
            rows.append({pos,end,head.next,bodyEnd,pos+lang,langEnd-lang,depth,indent,true});
            pos = prose = end;
            afterBlank = true;
        } else if (afterBlank && !blankLine(line.sliced(q)) && leadingColumns(line,q) >= 4) {
            flushProse(pos);
            qsizetype end = head.next, last = head.next;
            while (end < text.size()) {
                const Line candidate = lineAt(text,end);
                const QStringView value = text.sliced(end,candidate.end-end);
                int actualDepth;
                const qsizetype prefix = quotePrefix(value,actualDepth,depth);
                if (actualDepth < depth) break;
                if (!blankLine(value.sliced(prefix))) {
                    if (leadingColumns(value,prefix) < 4) break;
                    last = candidate.next;
                }
                end = candidate.next;
            }
            rows.append({pos,last,pos,last,0,0,depth,4,false});
            pos = prose = last;
            afterBlank = true;
        } else {
            afterBlank = blankLine(line.sliced(q));
            pos = head.next;
        }
    }
    flushProse(text.size());
    return rows;
}

int MarkdownSections::rowCount(const QModelIndex &parent) const { return parent.isValid() ? 0 : int(m_sections.size()); }
QHash<int, QByteArray> MarkdownSections::roleNames() const {
    return {{Kind,"sectionKind"},{Markdown,"markdownSource"},{Code,"codeSource"},{Language,"language"}};
}
QString MarkdownSections::contents(const Section &s) const {
    if (!s.quotes && !s.indentation) return m_source.mid(s.body,s.bodyEnd-s.body);
    const QStringView text(m_source);
    QString out;
    out.reserve(s.bodyEnd-s.body);
    for (qsizetype pos=s.body; pos<s.bodyEnd;) {
        const auto ln=lineAt(text,pos);
        const auto line=text.sliced(pos,ln.end-pos);
        int depth;
        auto start=quotePrefix(line,depth,s.quotes);
        // Inside a fence, tabs (and whitespace after the container's indentation) are source bytes.
        start=s.fenced ? spaces(line,start,s.indentation) : indentEnd(line,start,s.indentation);
        out+=text.sliced(pos+start,ln.next-pos-start);
        pos=ln.next;
    }
    return out;
}
QVariant MarkdownSections::data(const QModelIndex &index, int role) const {
    if (!index.isValid() || index.row()<0 || index.row()>=m_sections.size()) return {};
    const auto &s=m_sections[index.row()];
    switch(role) {
    case Kind: return s.isCode() ? QStringLiteral("code") : QStringLiteral("prose");
    case Markdown: return m_source.mid(s.start,s.end-s.start);
    case Code: return s.isCode() ? contents(s) : QString();
    case Language: return s.langSize ? m_source.mid(s.lang,s.langSize) : QString();
    default: return {};
    }
}
bool MarkdownSections::copyCode(int row) const {
    if (row<0 || row>=m_sections.size() || !m_sections[row].isCode()) return false;
    desktopServices().copyText(contents(m_sections[row]));
    return true;
}

void MarkdownSections::setSource(const QString &source) {
    if (m_source == source) return;
    const auto next = scan(source);
    // Keep delegates (and each code block's wrap preference) alive across streamed appends.
    qsizetype common=0, unchanged=0;
    const QStringView oldText(m_source), newText(source);
    while (common<m_sections.size() && common<next.size()) {
        const auto &a=m_sections[common], &b=next[common];
        if (a.isCode()!=b.isCode() || a.start!=b.start) break;
        if (common==unchanged && oldText.sliced(a.start,a.end-a.start)==newText.sliced(b.start,b.end-b.start)) ++unchanged;
        ++common;
    }
    if (common<m_sections.size()) {
        beginRemoveRows({},int(common),int(m_sections.size()-1));
        m_sections.resize(common);
        endRemoveRows();
    }
    m_source=source;
    for (qsizetype i=unchanged;i<common;++i) m_sections[i]=next[i];
    if (unchanged<common) emit dataChanged(index(int(unchanged)),index(int(common-1)));
    if (common<next.size()) {
        beginInsertRows({},int(common),int(next.size()-1));
        m_sections.reserve(next.size());
        for (qsizetype i=common;i<next.size();++i) m_sections.append(next[i]);
        endInsertRows();
    }
    emit sourceChanged();
}
