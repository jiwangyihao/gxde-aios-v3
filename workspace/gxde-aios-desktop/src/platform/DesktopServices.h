#pragma once

#include <QUrl>
#include <QList>
#include <functional>
class QObject;
class QWindow;
class QMimeData;

// Portable host actions not part of the W5 window/portal ABI. Views do not
// choose a platform backend or execute URLs, shell commands or native APIs.
class IDesktopServices {
public:
    virtual ~IDesktopServices() = default;
    virtual const QMimeData *clipboard() const = 0;
    virtual void setClipboard(QMimeData *data) = 0; // transfers ownership
    virtual void copyText(const QString &text) = 0;
    enum class FilePurpose { ChatAttachments, ImportLegacyChat, RestoreLegacyChat, ImportPreferences, SaveFactoryOriginal, DesktopDataDirectory };
    using FileSelection = std::function<void(const QList<QUrl> &)>;
    virtual void chooseFiles(QWindow &parent, FilePurpose purpose, const QString &startDirectory,
                             QObject *owner, FileSelection done) = 0;
    virtual bool openExternal(const QUrl &url) = 0;
};
IDesktopServices &desktopServices();
