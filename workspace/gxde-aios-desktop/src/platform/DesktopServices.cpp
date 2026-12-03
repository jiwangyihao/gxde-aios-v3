#include "DesktopServices.h"
#include <QClipboard>
#include <QDesktopServices>
#include <QGuiApplication>
#include <QDir>
#include <QFileDialog>
#include <QFileInfo>
#include <QMessageBox>
#include <QPointer>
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
        const bool download = purpose == FilePurpose::SaveDownload;
        const QFileInfo suggestion(startDirectory);
        const QFileInfo directory(download ? suggestion.absolutePath() : startDirectory);
        const auto start = !startDirectory.isEmpty() && directory.isAbsolute() && directory.isDir() && directory.isReadable()
            ? directory.absoluteFilePath() : QDir::homePath();
        const bool saving = download || purpose == FilePurpose::RestoreLegacyChat || purpose == FilePurpose::SaveFactoryOriginal;
        const auto title = download ? QObject::tr("下载另存为")
            : purpose == FilePurpose::SaveFactoryOriginal ? QObject::tr("原件另存为新文件")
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
            // Downloads ask separately so the writer receives the overwrite decision; other saves are new-only.
            dialog->setOption(QFileDialog::DontConfirmOverwrite);
            dialog->setOption(QFileDialog::DontResolveSymlinks);
            if (download) dialog->selectFile(suggestion.fileName());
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

void IDesktopServices::chooseDownloadTarget(QWindow &parent, const QString &suggestedPath, QObject *owner,
                                           std::function<void(const QString &, bool)> done)
{
    chooseFiles(parent, FilePurpose::SaveDownload, suggestedPath, owner,
        [window = QPointer<QWindow>(&parent), owner, done = std::move(done)](const QList<QUrl> &urls) {
            if (!window || urls.size() != 1 || !urls.first().isLocalFile()) { done({}, false); return; }
            const QString path = urls.first().toLocalFile();
            const QFileInfo target(path);
            if (!target.exists() && !target.isSymLink()) { done(path, false); return; }
            auto *box = new QMessageBox(QMessageBox::Question, QObject::tr("确认替换下载文件"),
                QObject::tr("替换已有文件 %1？").arg(path), QMessageBox::Yes | QMessageBox::No);
            box->setTextFormat(Qt::PlainText);
            box->setDefaultButton(QMessageBox::No);
            box->setAttribute(Qt::WA_DeleteOnClose);
            box->setWindowModality(Qt::WindowModal);
            box->winId();
            box->windowHandle()->setTransientParent(window);
            QObject::connect(window, &QObject::destroyed, box, &QDialog::reject);
            QObject::connect(owner, &QObject::destroyed, box, &QDialog::reject);
            QObject::connect(box, &QDialog::finished, owner, [path, done](int choice) {
                if (choice == QMessageBox::Yes) done(path, true);
                else done({}, false);
            });
            box->open();
        });
}
