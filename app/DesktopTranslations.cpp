#include "DesktopTranslations.h"
#include <QCoreApplication>

DesktopTranslations::DesktopTranslations()
{
    Q_INIT_RESOURCE(desktop_about_translations);
}

DesktopTranslations::~DesktopTranslations()
{
    remove();
}

void DesktopTranslations::remove()
{
    QCoreApplication::removeTranslator(&m_regional);
    QCoreApplication::removeTranslator(&m_language);
    QCoreApplication::removeTranslator(&m_english);
}

bool DesktopTranslations::install(const QLocale &locale)
{
    remove();
    // Chinese is the source UI, including Chinese locales without a catalog.
    // Installing English as their fallback would silently turn Chinese into English.
    const bool chinese = locale.language() == QLocale::Chinese;
    if (!chinese) {
        if (!m_english.load(QStringLiteral(":/gxde/i18n/gxde_desktop_en.qm"))) return false;
        if (!QCoreApplication::installTranslator(&m_english)) return false;
    }

    // Exact filenames: QTranslator's automatic filename stripping must not
    // select a language catalog twice or bypass the explicit priority order.
    const QString full = locale.name();
    const QString language = full.section(QLatin1Char('_'), 0, 0);
    const auto load = [](QTranslator &translator, const QString &name) {
        return translator.load(QStringLiteral(":/gxde/i18n/gxde_desktop_") + name
                               + QStringLiteral(".qm"), {}, QStringLiteral("!"), QStringLiteral(""));
    };
    if (language != QStringLiteral("en") && load(m_language, language))
        QCoreApplication::installTranslator(&m_language);
    if (full != language && load(m_regional, full))
        QCoreApplication::installTranslator(&m_regional);
    return true;
}
