#include "ChatFilePicker.h"
#include "platform/DesktopServices.h"
#include <QFileInfo>
#include <QPointer>

void ChatFilePicker::open(QWindow *window, const QString &workspacePath, QObject *draft) {
    if (m_open || !window || !draft) return;
    m_open = true;
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::ChatAttachments, workspacePath, this,
        [this, owner = QPointer<QObject>(draft)](const QList<QUrl> &files) {
            m_open = false;
            if (!owner) return;
            if (files.isEmpty()) {
                emit canceled(owner);
                return;
            }
            QVariantList items;
            items.reserve(files.size());
            for (const auto &file : files) {
                if (!file.isLocalFile()) return;
                items.append(QVariantMap{{"name", QFileInfo(file.toLocalFile()).fileName()}, {"url", file}});
            }
            emit filesPicked(owner, items);
        });
}
