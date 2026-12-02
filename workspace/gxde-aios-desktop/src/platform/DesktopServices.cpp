#include "DesktopServices.h"
#include <QClipboard>
#include <QDesktopServices>
#include <QGuiApplication>
#include <QDir>
#include <QFileDialog>
#include <QFileInfo>
#include <QWindow>
#include <utility>

namespace {
class QtDesktopServices final : public IDesktopServices {
public:
    const QMimeData *clipboard() const override { return QGuiApplication::clipboard()->mimeData(); }
    void setClipboard(QMimeData *data) override { QGuiApplication::clipboard()->setMimeData(data); }
    void copyText(const QString &text) override { QGuiApplication::clipboard()->setText(text); }
    void chooseFiles(QWindow &parent, FilePurpose purpose, const QString &startDirectory,
                     QObject *owner, FileSelection done) override {
        const QFileInfo directory(startDirectory);
        const auto start = !startDirectory.isEmpty() && directory.isAbsolute() && directory.isDir() && directory.isReadable()
            ? directory.absoluteFilePath() : QDir::homePath();
        const bool saving = purpose == FilePurpose::RestoreLegacyChat || purpose == FilePurpose::SaveFactoryOriginal;
        const auto title = purpose == FilePurpose::SaveFactoryOriginal ? QObject::tr("原件另存为新文件")
            : purpose == FilePurpose::RestoreLegacyChat ? QObject::tr("恢复旧版聊天到新文件")
            : purpose == FilePurpose::ImportLegacyChat ? QObject::tr("导入旧版聊天文件")
            : purpose == FilePurpose::ImportPreferences ? QObject::tr("选择旧版偏好文件")
            : purpose == FilePurpose::DesktopDataDirectory ? QObject::tr("选择桌面数据目录")
            : QObject::tr("添加文件（保留原始内容）");
        auto *dialog = new QFileDialog(nullptr, title, start);
        dialog->setAccessibleName(title); // Stable dialog label, independent of the window manager's caption suffix.
        dialog->setAttribute(Qt::WA_DeleteOnClose);
        dialog->setSupportedSchemes({QStringLiteral("file")});
        dialog->setAcceptMode(saving ? QFileDialog::AcceptSave : QFileDialog::AcceptOpen);
        if (purpose == FilePurpose::DesktopDataDirectory) {
            dialog->setFileMode(QFileDialog::Directory);
            dialog->setOption(QFileDialog::ShowDirsOnly);
        } else {
            dialog->setFileMode(saving ? QFileDialog::AnyFile : purpose == FilePurpose::ChatAttachments
                ? QFileDialog::ExistingFiles : QFileDialog::ExistingFile);
        }
        if (saving) {
            // Both save operations publish to new files only; let the consumer refuse the exact target.
            dialog->setOption(QFileDialog::DontConfirmOverwrite);
            dialog->setOption(QFileDialog::DontResolveSymlinks);
        } else if (purpose == FilePurpose::ImportLegacyChat) {
            dialog->setNameFilters({QObject::tr("JSON 文件 (*.json)"), QObject::tr("所有文件 (*)")});
        } else if (purpose == FilePurpose::ImportPreferences) {
            dialog->setOption(QFileDialog::DontResolveSymlinks);
            dialog->setNameFilter(QObject::tr("INI 配置文件 (*.ini)"));
        }
        dialog->setWindowModality(Qt::WindowModal);
        dialog->winId(); // A transient child of the Quick window, not an unrelated QWidget.
        dialog->windowHandle()->setTransientParent(&parent);
        QObject::connect(&parent, &QObject::destroyed, dialog, &QDialog::reject);
        QObject::connect(owner, &QObject::destroyed, dialog, &QDialog::reject);
        QObject::connect(dialog, &QDialog::finished, owner, [dialog, done=std::move(done)](int result) {
            done(result == QDialog::Accepted ? dialog->selectedUrls() : QList<QUrl>{});
        });
        dialog->open();
    }
    bool openExternal(const QUrl &url) override {
        if (!url.isValid() || url.host().isEmpty() || !url.userInfo().isEmpty() ||
            (url.scheme() != "https" && url.scheme() != "http")) return false;
        return QDesktopServices::openUrl(url);
    }
};
}
IDesktopServices &desktopServices() { static QtDesktopServices service; return service; }
