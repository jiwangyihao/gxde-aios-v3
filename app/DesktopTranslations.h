#pragma once

#include <QLocale>
#include <QTranslator>

// Keep this object alive for the application's lifetime. Install before
// constructing widgets/QML; the source language of the desktop UI is Chinese.
class DesktopTranslations final
{
public:
    DesktopTranslations();
    ~DesktopTranslations();
    DesktopTranslations(const DesktopTranslations &) = delete;
    DesktopTranslations &operator=(const DesktopTranslations &) = delete;

    bool install(const QLocale &locale = QLocale::system());

private:
    void remove();
    QTranslator m_english;
    QTranslator m_language;
    QTranslator m_regional;
};
