#include "LegacyIni.h"

#include <QIODevice>

namespace {
class Literal {
public:
    explicit Literal(const char *text) : m_text(text) {}

    void append(char c) {
        if (m_matches) {
            if (m_text[m_position] == c)
                ++m_position;
            else
                m_matches = false;
        }
    }
    bool matches() const { return m_matches && m_text[m_position] == '\0'; }

private:
    const char *m_text;
    unsigned int m_position = 0;
    bool m_matches = true;
};

bool space(unsigned char c) { return c == ' ' || c == '\t'; }

class Parser {
public:
    bool append(unsigned char c) {
        if (!utf8(c) || (c < 0x20 && !space(c) && c != '\r' && c != '\n') || c == 0x7f)
            return false;

        // Consume CRLF (and LFCR) as one terminator, including after a continuation.
        if (c == '\r' || c == '\n') {
            if (m_lastNewline && m_lastNewline != c) {
                m_lastNewline = 0;
                return true;
            }
            m_lastNewline = c;
            return endLine();
        }
        m_lastNewline = 0;

        switch (m_state) {
        case State::Start:
            if (space(c))
                return true;
            if (c == ';') {
                m_state = State::Comment;
                return true;
            }
            m_namePresent = m_nameSpace = false;
            if (c == '[') {
                m_panel = Literal("panel");
                m_todo = Literal("todo");
                m_staging = Literal("staging");
                m_general = Literal("general");
                m_state = State::Group;
                return true;
            }
            m_key = Literal(m_group == Group::Panel ? "hideOnFullscreen"
                            : m_group == Group::Todo ? "keepAbove"
                            : m_group == Group::Staging ? "maxItems" : "");
            m_state = State::Key;
            return name(c);
        case State::Group:
            if (c == ']') {
                if (!m_namePresent)
                    return false;
                m_group = m_panel.matches() ? Group::Panel
                        : m_todo.matches() ? Group::Todo
                        : m_staging.matches() ? Group::Staging
                        : m_general.matches() ? Group::Root : Group::Other;
                m_state = State::AfterGroup;
                return true;
            }
            return name(c);
        case State::AfterGroup:
            if (space(c))
                return true;
            if (c == ';') {
                m_state = State::Comment;
                return true;
            }
            return false;
        case State::Key:
            if (c == '=') {
                if (m_escapeDigits)
                    return false;
                m_knownKey = m_key.matches();
                m_true = Literal("true");
                m_false = Literal("false");
                m_valuePresent = m_valueSpace = m_quoted = m_escaped = false;
                m_state = State::Value;
                return true;
            }
            return name(c);
        case State::Value:
            if (m_escaped) {
                m_escaped = false;
            } else if (c == '\\') {
                m_escaped = true;
            } else if (c == '"') {
                m_quoted = !m_quoted;
            } else if (c == ';' && !m_quoted) {
                finishValue();
                m_state = State::Comment;
                return true;
            }
            if (m_knownKey && m_group != Group::Staging) {
                if (space(c)) {
                    if (m_valuePresent)
                        m_valueSpace = true;
                } else {
                    if (m_valueSpace) {
                        m_true.append(' ');
                        m_false.append(' ');
                        m_valueSpace = false;
                    }
                    m_valuePresent = true;
                    m_true.append(char(c));
                    m_false.append(char(c));
                }
            }
            return true;
        case State::Comment:
            return true;
        }
        return false;
    }

    LegacyIni::Selection finish() {
        if (m_utf8Remaining || m_state == State::Group || m_state == State::Key
            || (m_state == State::Value && (m_quoted || m_escaped)))
            return {};
        if (m_state == State::Value)
            finishValue();
        m_selection.valid = true;
        return m_selection;
    }

private:
    enum class State { Start, Group, AfterGroup, Key, Value, Comment };
    enum class Group { Root, Other, Panel, Todo, Staging };

    // Validate UTF-8 incrementally, without decoding or retaining opaque values.
    bool utf8(unsigned char c) {
        if (m_utf8Remaining) {
            if (c < m_utf8Min || c > m_utf8Max)
                return false;
            --m_utf8Remaining;
            m_utf8Min = 0x80;
            m_utf8Max = 0xbf;
        } else if (c >= 0x80) {
            m_utf8Min = 0x80;
            m_utf8Max = 0xbf;
            if (c >= 0xc2 && c <= 0xdf) {
                m_utf8Remaining = 1;
            } else if (c >= 0xe0 && c <= 0xef) {
                m_utf8Remaining = 2;
                if (c == 0xe0)
                    m_utf8Min = 0xa0;
                else if (c == 0xed)
                    m_utf8Max = 0x9f;
            } else if (c >= 0xf0 && c <= 0xf4) {
                m_utf8Remaining = 3;
                if (c == 0xf0)
                    m_utf8Min = 0x90;
                else if (c == 0xf4)
                    m_utf8Max = 0x8f;
            } else {
                return false;
            }
        }
        return true;
    }

    bool name(unsigned char c) {
        if (m_escapeDigits) {
            if (m_escapeFirst && c == 'U') {
                m_escapeFirst = false;
                m_escapeDigits = 4;
                return true;
            }
            m_escapeFirst = false;
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')))
                return false;
            --m_escapeDigits;
            return true;
        }
        // An encoded key in an unrelated section cannot alias a selected preference.
        // Validate Qt's %HH / %UHHHH spelling, but never decode or retain the name.
        if (c == '%') {
            if (m_state != State::Key || m_group != Group::Other)
                return false;
            m_escapeDigits = 2;
            m_escapeFirst = true;
        }
        // Root/General and candidate-group aliases remain unsafe, as do ambiguous names.
        if (c == '"' || c == '\'' || c == '\\' || c == '/'
            || c == '[' || c == ']' || c == ';' || c == '=')
            return false;
        if (space(c)) {
            if (m_namePresent)
                m_nameSpace = true;
            return true;
        }
        if (m_nameSpace) {
            nameByte(' ');
            m_nameSpace = false;
        }
        m_namePresent = true;
        nameByte(char(c));
        return true;
    }

    void nameByte(char c) {
        if (m_state == State::Group) {
            m_panel.append(c);
            m_todo.append(c);
            m_staging.append(c);
            m_general.append(c >= 'A' && c <= 'Z' ? char(c + ('a' - 'A')) : c);
        } else {
            m_key.append(c);
        }
    }

    bool endLine() {
        if (m_state == State::Group || m_state == State::Key)
            return false;
        if (m_state == State::Value) {
            if (m_escaped) {
                m_escaped = false;
                return true;
            }
            // Raw multiline quotes are deliberately rejected; escaped newlines above
            // stay inside the same value and can never introduce a key or section.
            if (m_quoted)
                return false;
            finishValue();
        }
        m_state = State::Start;
        return true;
    }

    void finishValue() {
        if (!m_knownKey)
            return;
        if (m_group == Group::Staging) {
            m_selection.capacity = true;
            return;
        }
        auto &value = m_group == Group::Panel ? m_selection.panel : m_selection.todo;
        value = value != LegacyIni::Value::Missing ? LegacyIni::Value::Duplicate
              : m_true.matches() ? LegacyIni::Value::True
              : m_false.matches() ? LegacyIni::Value::False : LegacyIni::Value::Invalid;
    }

    LegacyIni::Selection m_selection;
    State m_state = State::Start;
    Group m_group = Group::Root;
    Literal m_panel{"panel"}, m_todo{"todo"}, m_staging{"staging"}, m_general{"general"};
    Literal m_key{""}, m_true{"true"}, m_false{"false"};
    bool m_namePresent = false, m_nameSpace = false, m_knownKey = false;
    bool m_escapeFirst = false;
    unsigned int m_escapeDigits = 0;
    bool m_valuePresent = false, m_valueSpace = false, m_quoted = false, m_escaped = false;
    unsigned char m_lastNewline = 0, m_utf8Min = 0x80, m_utf8Max = 0xbf;
    unsigned int m_utf8Remaining = 0;
};
}

LegacyIni::Selection LegacyIni::read(QIODevice &input) {
    if (!input.isOpen() || !input.isReadable())
        return {};

    Parser parser;
    char buffer[4096];
    unsigned char prefix[3];
    unsigned int prefixSize = 0;
    for (;;) {
        const auto size = input.read(buffer, sizeof buffer);
        if (size < 0 || (size == 0 && !input.atEnd()))
            return {};
        if (size == 0)
            break;
        for (qint64 i = 0; i < size; ++i) {
            const auto c = static_cast<unsigned char>(buffer[i]);
            if (prefixSize < 3) {
                prefix[prefixSize++] = c;
                if (prefixSize != 3)
                    continue;
                if (prefix[0] == 0xef && prefix[1] == 0xbb && prefix[2] == 0xbf)
                    continue;
                for (const auto byte : prefix) {
                    if (!parser.append(byte))
                        return {};
                }
            } else if (!parser.append(c)) {
                return {};
            }
        }
    }
    // A short input may be empty or a comment, but not a truncated UTF-8 BOM.
    if (prefixSize < 3) {
        for (unsigned int i = 0; i < prefixSize; ++i) {
            if (!parser.append(prefix[i]))
                return {};
        }
    }
    return parser.finish();
}
