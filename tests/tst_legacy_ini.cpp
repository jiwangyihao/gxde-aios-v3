#include "preferences/LegacyIni.h"

#include <QBuffer>
#include <QFile>
#include <QTest>
#include <algorithm>
#include <cstring>
#include <utility>

Q_DECLARE_METATYPE(LegacyIni::Value)

namespace {
using LegacyIni::Value;

LegacyIni::Selection parse(const QByteArray &text) {
    QBuffer input;
    input.setData(text);
    input.open(QIODevice::ReadOnly);
    return LegacyIni::read(input);
}

void rejected(const LegacyIni::Selection &selection) {
    QVERIFY(!selection.valid);
    QCOMPARE(selection.panel, Value::Missing);
    QCOMPARE(selection.todo, Value::Missing);
    QVERIFY(!selection.capacity);
}

class FragmentedInput : public QIODevice {
public:
    enum class End { Eof, Error, Pending };

    FragmentedInput(QByteArray text, qint64 fragment, End end = End::Eof)
        : m_text(std::move(text)), m_fragment(fragment), m_end(end) {
        open(QIODevice::ReadOnly | QIODevice::Unbuffered);
    }

    bool isSequential() const override { return true; }
    bool atEnd() const override { return m_offset == m_text.size() && m_end == End::Eof; }
    qint64 bytesAvailable() const override {
        return m_text.size() - m_offset + QIODevice::bytesAvailable();
    }

protected:
    qint64 readData(char *data, qint64 maximum) override {
        if (m_offset == m_text.size())
            return m_end == End::Error ? -1 : 0;
        const auto count = std::min({maximum, m_fragment, qint64(m_text.size() - m_offset)});
        std::memcpy(data, m_text.constData() + m_offset, size_t(count));
        m_offset += count;
        return count;
    }
    qint64 writeData(const char *, qint64) override { return -1; }

private:
    QByteArray m_text;
    qint64 m_fragment;
    End m_end;
    qint64 m_offset = 0;
};
}

class LegacyIniTest : public QObject {
    Q_OBJECT
private slots:
    void contractFixture() {
        QFile input(QStringLiteral(GXDE_CONTRACTS_DIR "/migration/preferences-only.ini"));
        QVERIFY(input.open(QIODevice::ReadOnly));
        const auto selection = LegacyIni::read(input);
        QVERIFY(selection.valid);
        QCOMPARE(selection.panel, Value::True);
        QCOMPARE(selection.todo, Value::False);
        QVERIFY(selection.capacity);
    }

    void independentKeys_data() {
        QTest::addColumn<QByteArray>("text");
        QTest::addColumn<Value>("panel");
        QTest::addColumn<Value>("todo");
        const auto row = [](const char *label, const char *text, Value panel, Value todo) {
            QTest::newRow(label) << QByteArray(text) << panel << todo;
        };
        row("empty", "", Value::Missing, Value::Missing);
        row("panel-only", "[panel]\nhideOnFullscreen=true", Value::True, Value::Missing);
        row("todo-only", "[todo]\nkeepAbove=false", Value::Missing, Value::False);
        row("opposite-literals", "[panel]\nhideOnFullscreen=false\n[todo]\nkeepAbove=true",
            Value::False, Value::True);
        row("missing-panel-key", "[panel]\nother=false\n[todo]\nkeepAbove=false",
            Value::Missing, Value::False);
        row("missing-todo-key", "[panel]\nhideOnFullscreen=true\n[todo]\nother=true",
            Value::True, Value::Missing);
        row("invalid-panel", "[panel]\nhideOnFullscreen=1\n[todo]\nkeepAbove=false",
            Value::Invalid, Value::False);
        row("invalid-todo", "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=yes",
            Value::True, Value::Invalid);
        row("duplicate-panel-different", "[panel]\nhideOnFullscreen=true\nhideOnFullscreen=false\n[todo]\nkeepAbove=false",
            Value::Duplicate, Value::False);
        row("duplicate-panel-identical", "[panel]\nhideOnFullscreen=true\nhideOnFullscreen=true\n[todo]\nkeepAbove=false",
            Value::Duplicate, Value::False);
        row("duplicate-panel-invalid-first", "[panel]\nhideOnFullscreen=yes\nhideOnFullscreen=true\n[todo]\nkeepAbove=false",
            Value::Duplicate, Value::False);
        row("duplicate-panel-invalid-last", "[panel]\nhideOnFullscreen=true\nhideOnFullscreen=yes\n[todo]\nkeepAbove=false",
            Value::Duplicate, Value::False);
        row("duplicate-todo-identical", "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\nkeepAbove=false",
            Value::True, Value::Duplicate);
        row("duplicate-todo-different", "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=true\nkeepAbove=false",
            Value::True, Value::Duplicate);
        row("duplicate-repeated-group", "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n[panel]\nhideOnFullscreen=true",
            Value::Duplicate, Value::False);
        row("third-occurrence-stays-duplicate", "[panel]\nhideOnFullscreen=true\nhideOnFullscreen=true\nhideOnFullscreen=true\n[todo]\nkeepAbove=false",
            Value::Duplicate, Value::False);
        row("repeated-group-distinct-keys", "[panel]\nother=true\n[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false",
            Value::True, Value::False);
        row("case-sensitive", "[Panel]\nhideOnFullscreen=true\n[todo]\nkeepabove=false",
            Value::Missing, Value::Missing);
        row("wrong-groups", "[todo]\nhideOnFullscreen=true\n[panel]\nkeepAbove=false",
            Value::Missing, Value::Missing);
        row("root-is-not-a-group", "hideOnFullscreen=true\nkeepAbove=false\n[General]\nhideOnFullscreen=true",
            Value::Missing, Value::Missing);
        row("similar-names-not-duplicates", "[panel]\nhideOnFullscreen=true\nHideOnFullscreen=false\nhideOnFullscreenExtra=false\n[todo]\nkeepAbove=false\nKeepAbove=true",
            Value::True, Value::False);
    }

    void independentKeys() {
        QFETCH(QByteArray, text);
        QFETCH(Value, panel);
        QFETCH(Value, todo);
        const auto selection = parse(text);
        QVERIFY(selection.valid);
        QCOMPARE(selection.panel, panel);
        QCOMPARE(selection.todo, todo);
        QVERIFY(!selection.capacity);
    }

    void onlyBooleanLiterals_data() {
        QTest::addColumn<QByteArray>("value");
        const auto row = [](const char *label, const char *value) {
            QTest::newRow(label) << QByteArray(value);
        };
        row("empty", "");
        row("uppercase", "TRUE");
        row("title-case", "False");
        row("zero", "0");
        row("one", "1");
        row("yes", "yes");
        row("on", "on");
        row("quoted", "\"true\"");
        row("single-quoted", "'false'");
        row("list", "true, false");
        row("internal-space", "tr ue");
        row("extra-equals", "true=false");
        row("hash-is-not-inline-comment", "true # note");
        row("escape", "tr\\ue");
        row("hex-escape", "tru\\x65");
        row("typed-bool", "@Bool(true)");
        row("typed-byte-array", "@ByteArray(true)");
        row("typed-variant", "@Variant(\\0\\0\\0\\x1\\x1)");
        row("escaped-at", "@@true");
    }

    void onlyBooleanLiterals() {
        QFETCH(QByteArray, value);
        const auto panel = parse("[panel]\nhideOnFullscreen=" + value + "\n[todo]\nkeepAbove=false\n");
        QVERIFY(panel.valid);
        QCOMPARE(panel.panel, Value::Invalid);
        QCOMPARE(panel.todo, Value::False);
        const auto todo = parse("[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=" + value + '\n');
        QVERIFY(todo.valid);
        QCOMPARE(todo.panel, Value::True);
        QCOMPARE(todo.todo, Value::Invalid);
    }

    void normalSyntax_data() {
        QTest::addColumn<QByteArray>("text");
        const QByteArray normal =
            "; comment with quotes \" and a trailing backslash \\\n"
            " \t[ panel \t] \t; section comment\n"
            "\thideOnFullscreen \t= \ttrue \t; inline comment\n"
            "[todo]\nkeepAbove=false;inline comment\n"
            "[staging]\nmaxItems=not-a-number\n"
            "[fixture]\nopaque=\"; [panel] hideOnFullscreen=false\"; comment\n"
            "display=合成样本\n";
        for (const auto &ending : {QByteArray("\n"), QByteArray("\r\n"), QByteArray("\r"), QByteArray("\n\r")}) {
            const char *label = ending == "\n" ? "lf" : ending == "\r\n" ? "crlf" : ending == "\r" ? "cr" : "lfcr";
            QTest::newRow(label) << QByteArray(normal).replace("\n", ending);
        }
        QTest::newRow("utf8-bom") << QByteArray("\xef\xbb\xbf") + normal;
        QTest::newRow("no-final-newline") << normal.chopped(1);
        QTest::newRow("trailing-comment") << normal + "; last comment without newline";
    }

    void normalSyntax() {
        QFETCH(QByteArray, text);
        const auto selection = parse(text);
        QVERIFY(selection.valid);
        QCOMPARE(selection.panel, Value::True);
        QCOMPARE(selection.todo, Value::False);
        QVERIFY(selection.capacity);
    }

    void malformedStructure_data() {
        QTest::addColumn<QByteArray>("text");
        const QByteArray selected = "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n[staging]\nmaxItems=3\n";
        const auto row = [&selected](const char *label, QByteArray tail) {
            QTest::newRow(label) << selected + tail;
        };
        row("unterminated-group", "[panel");
        row("empty-group", "[ ]\n");
        row("group-trailing-data", "[panel] trailing\n");
        row("two-groups-one-line", "[panel][todo]\n");
        row("bare-line", "not an assignment\n");
        row("empty-key", "=true\n");
        row("unknown-key-without-equals", "[fixture]\nopaque\n");
        row("unsupported-hash-comment", "# not a Qt semicolon comment\n");
        row("quoted-group", "[\"panel\"]\nhideOnFullscreen=false\n");
        row("percent-escaped-group", "[%70anel]\nhideOnFullscreen=false\n");
        row("backslash-group", "[pa\\nel]\nhideOnFullscreen=false\n");
        row("hierarchical-group", "[panel/child]\nhideOnFullscreen=false\n");
        row("quoted-key", "[panel]\n\"hideOnFullscreen\"=false\n");
        row("single-quoted-key", "[panel]\n'hideOnFullscreen'=false\n");
        row("percent-escaped-key", "[panel]\n%68ideOnFullscreen=false\n");
        row("backslash-key", "[panel]\nhideOnFull\\screen=false\n");
        row("hierarchical-key", "[General]\npanel/hideOnFullscreen=false\n");
        row("general-encoded-key", "[General]\n%70anel%2FhideOnFullscreen=false\n");
        row("mixed-case-general-encoded-key", "[gEnErAl]\n%70anel%2FhideOnFullscreen=false\n");
        row("unknown-key-invalid-escape", "[fixture]\nextra%2Gflag=value\n");
        row("unknown-key-short-escape", "[fixture]\nextra%2=value\n");
        row("unknown-key-short-unicode-escape", "[fixture]\nextra%U123=value\n");
        row("unknown-key-invalid-unicode-escape", "[fixture]\nextra%Uzzzz=value\n");
        QTest::newRow("root-encoded-key") << QByteArray("%70anel%2FhideOnFullscreen=false\n") + selected;
        row("unterminated-value-quote", "[fixture]\nopaque=\"unfinished");
        row("raw-multiline-quote", "[fixture]\nopaque=\"first\n[panel]\nhideOnFullscreen=false\"\n");
        row("dangling-escape", "[fixture]\nopaque=unfinished\\");
        row("nul", QByteArray("[fixture]\nopaque=") + '\0' + "hidden\n");
        row("control-character", "[fixture]\nopaque=\x01\n");
        row("utf16", QByteArray("\xff\xfe") + "[panel]\n");
        row("invalid-utf8", "[fixture]\nopaque=\xc0\xaf\n");
        row("surrogate-utf8", "[fixture]\nopaque=\xed\xa0\x80\n");
        row("out-of-range-utf8", "[fixture]\nopaque=\xf4\x90\x80\x80\n");
        row("truncated-utf8", "[fixture]\nopaque=\xe2\x82");
        QTest::newRow("short-bom") << QByteArray("\xef\xbb");
        QTest::newRow("repeated-bom") << QByteArray("\xef\xbb\xbf\xef\xbb\xbf") + selected;
    }

    void malformedStructure() {
        QFETCH(QByteArray, text);
        rejected(parse(text));
    }

    void opaqueValuesAndContinuations_data() {
        QTest::addColumn<QByteArray>("text");
        QTest::addColumn<Value>("panel");
        QTest::addColumn<Value>("todo");
        const auto row = [](const char *label, const char *text, Value panel, Value todo) {
            QTest::newRow(label) << QByteArray(text) << panel << todo;
        };
        row("opaque-typed-payload", "[panel]\nopaque=@Variant(\\0\\0\\0\\x7f synthetic)\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n",
            Value::True, Value::False);
        row("quoted-semicolon-and-escaped-quotes", "[panel]\nopaque=\"a; \\\"quote\\\" [todo] keepAbove=true\"; ignored\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n",
            Value::True, Value::False);
        row("continued-unknown-hides-key", "[panel]\nopaque=one\\\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n",
            Value::Missing, Value::False);
        row("continued-unknown-hides-section", "[panel]\nopaque=one\\\n[todo]\nkeepAbove=false\n",
            Value::Missing, Value::Missing);
        row("continued-bool-not-literal", "[panel]\nhideOnFullscreen=tr\\\nue\n[todo]\nkeepAbove=false\n",
            Value::Invalid, Value::False);
        row("continued-value-not-second-key", "[panel]\nhideOnFullscreen=true\\\nhideOnFullscreen=false\n[todo]\nkeepAbove=false\n",
            Value::Invalid, Value::False);
        row("continued-quote-hides-key", "[panel]\nopaque=\"one\\\nhideOnFullscreen=true\"\n[todo]\nkeepAbove=false\n",
            Value::Missing, Value::False);
        row("even-backslashes-do-not-continue", "[panel]\nopaque=one\\\\\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n",
            Value::True, Value::False);
        row("odd-backslashes-continue", "[panel]\nopaque=one\\\\\\\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n",
            Value::Missing, Value::False);
        row("comment-does-not-continue", "[panel]\n; quoted \" comment with backslash \\\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n",
            Value::True, Value::False);
        row("escaped-semicolon-is-data", "[panel]\nhideOnFullscreen=true\\;not-comment\n[todo]\nkeepAbove=false\n",
            Value::Invalid, Value::False);
        row("encoded-unknown-keys-preserve-preferences", "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n[fixture]\nextra%20flag=value\n%68ideOnFullscreen=false\n%U006b%U0065epAbove=true\nopaque%2Fname=@ByteArray(ignored)\n",
            Value::True, Value::False);
    }

    void opaqueValuesAndContinuations() {
        QFETCH(QByteArray, text);
        QFETCH(Value, panel);
        QFETCH(Value, todo);
        for (const auto &ending : {QByteArray("\n"), QByteArray("\r\n"), QByteArray("\r"), QByteArray("\n\r")}) {
            const auto selection = parse(QByteArray(text).replace("\n", ending));
            QVERIFY(selection.valid);
            QCOMPARE(selection.panel, panel);
            QCOMPARE(selection.todo, todo);
            QVERIFY(!selection.capacity);
        }
    }

    void capacityPresenceOnly_data() {
        QTest::addColumn<QByteArray>("text");
        QTest::addColumn<bool>("capacity");
        QTest::newRow("absent") << QByteArray("[staging]\nother=3\n") << false;
        QTest::newRow("wrong-case") << QByteArray("[staging]\nMaxItems=3\n") << false;
        QTest::newRow("wrong-group") << QByteArray("[fixture]\nmaxItems=3\n") << false;
        QTest::newRow("integer") << QByteArray("[staging]\nmaxItems=3\n") << true;
        QTest::newRow("empty") << QByteArray("[staging]\nmaxItems=\n") << true;
        QTest::newRow("negative") << QByteArray("[staging]\nmaxItems=-9\n") << true;
        QTest::newRow("overflow") << QByteArray("[staging]\nmaxItems=999999999999999999999999999999\n") << true;
        QTest::newRow("boolean") << QByteArray("[staging]\nmaxItems=false\n") << true;
        QTest::newRow("typed") << QByteArray("[staging]\nmaxItems=@Variant(\\0\\0\\0\\x7f synthetic)\n") << true;
        QTest::newRow("quoted") << QByteArray("[staging]\nmaxItems=\"not a count\"\n") << true;
        QTest::newRow("duplicate") << QByteArray("[staging]\nmaxItems=3\nmaxItems=200\n") << true;
    }

    void capacityPresenceOnly() {
        QFETCH(QByteArray, text);
        QFETCH(bool, capacity);
        const auto selection = parse(text + "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n");
        QVERIFY(selection.valid);
        QCOMPARE(selection.capacity, capacity);
        QCOMPARE(selection.panel, Value::True);
        QCOMPARE(selection.todo, Value::False);
    }

    void fragmentedStream_data() {
        QTest::addColumn<int>("fragment");
        QTest::newRow("one-byte") << 1;
        QTest::newRow("two-bytes") << 2;
        QTest::newRow("seven-bytes") << 7;
        QTest::newRow("full-buffer") << 4096;
    }

    void fragmentedStream() {
        QFETCH(int, fragment);
        FragmentedInput input(QByteArray("\xef\xbb\xbf") +
            "[panel]\r\nopaque=\"合成 \\\r\nhideOnFullscreen=false\"\r\n"
            "hideOnFullscreen=true\r\n[todo]\r\nkeepAbove=false\r\n"
            "[staging]\r\nmaxItems=@ByteArray(opaque)\r\n", fragment);
        const auto selection = LegacyIni::read(input);
        QVERIFY(selection.valid);
        QCOMPARE(selection.panel, Value::True);
        QCOMPARE(selection.todo, Value::False);
        QVERIFY(selection.capacity);
    }

    void largeFieldsRemainIndependent() {
        const QByteArray large(256 * 1024, 'x');
        const auto unknown = parse("[panel]\nopaque=" + large
            + "\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n[staging]\nmaxItems=" + large);
        QVERIFY(unknown.valid);
        QCOMPARE(unknown.panel, Value::True);
        QCOMPARE(unknown.todo, Value::False);
        QVERIFY(unknown.capacity);

        const auto recognized = parse("[panel]\nhideOnFullscreen=true" + large
            + "\n[todo]\nkeepAbove=false\n");
        QVERIFY(recognized.valid);
        QCOMPARE(recognized.panel, Value::Invalid);
        QCOMPARE(recognized.todo, Value::False);
    }

    void requiresOpenReadableDevice() {
        QBuffer closed;
        rejected(LegacyIni::read(closed));
        QVERIFY(!closed.isOpen());
        QBuffer writeOnly;
        QVERIFY(writeOnly.open(QIODevice::WriteOnly));
        rejected(LegacyIni::read(writeOnly));
    }

    void incompleteReadsFailClosed_data() {
        QTest::addColumn<bool>("error");
        QTest::newRow("read-error") << true;
        QTest::newRow("not-at-eof") << false;
    }

    void incompleteReadsFailClosed() {
        QFETCH(bool, error);
        FragmentedInput input("[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n[staging]\nmaxItems=3\n",
                              7, error ? FragmentedInput::End::Error : FragmentedInput::End::Pending);
        rejected(LegacyIni::read(input));
    }

    void preservesDeviceOwnershipAndPosition() {
        const QByteArray prefix("not part of the INI\n");
        QBuffer input;
        input.setData(prefix + "[panel]\nhideOnFullscreen=true\n[todo]\nkeepAbove=false\n");
        QVERIFY(input.open(QIODevice::ReadOnly));
        const auto originalMode = input.openMode();
        QVERIFY(input.seek(prefix.size()));
        const auto selection = LegacyIni::read(input);
        QVERIFY(selection.valid);
        QCOMPARE(selection.panel, Value::True);
        QCOMPARE(selection.todo, Value::False);
        QVERIFY(input.isOpen());
        QCOMPARE(input.openMode(), originalMode);
        QCOMPARE(input.pos(), input.size());
    }
};

QTEST_GUILESS_MAIN(LegacyIniTest)
#include "tst_legacy_ini.moc"
