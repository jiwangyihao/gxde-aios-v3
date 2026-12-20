#include "DesktopServices.h"
#include <QClipboard>
#include <QDesktopServices>
#include <QGuiApplication>
#include <QDir>
#include <QFileDialog>
#include <QFileInfo>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QPointer>
#include <QStyle>
#include <QStyleFactory>
#include <QWindow>
#include <utility>

namespace {
class DownloadReplaceRequest final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString targetPath READ targetPath CONSTANT)
public:
    DownloadReplaceRequest(QWindow &window, QString path, QObject *owner,
                           std::function<void(const QString &, bool)> done)
        : QObject(owner), m_window(&window), m_owner(owner), m_targetPath(std::move(path)), m_done(std::move(done))
    {
        connect(&window, &QObject::destroyed, this, &DownloadReplaceRequest::reject);
        connect(&window, &QWindow::visibleChanged, this, [this](bool visible) {
            if (!visible) reject();
        });
        connect(owner, &QObject::destroyed, this, &DownloadReplaceRequest::reject);
    }

    const QString &targetPath() const { return m_targetPath; }

    void open()
    {
        auto *engine = qmlEngine(m_window);
        if (!engine || !m_owner || !m_window || !m_window->isVisible()) { reject(); return; }
        connect(engine, &QObject::destroyed, this, &DownloadReplaceRequest::reject);
        const QPointer<DownloadReplaceRequest> guard(this);
        QQmlComponent component(engine, u"Gxde.Desktop", u"DownloadReplaceDialog", QQmlComponent::PreferSynchronous);
        if (!guard || m_finished) return;
        if (!component.isReady()) { reject(); return; }
        auto *object = component.createWithInitialProperties({
            {QStringLiteral("request"), QVariant::fromValue(static_cast<QObject *>(this))},
            {QStringLiteral("transientParent"), QVariant::fromValue(m_window.data())}
        }, qmlContext(m_window));
        if (!guard || m_finished) {
            if (object) object->deleteLater();
            return;
        }
        m_dialog = qobject_cast<QWindow *>(object);
        if (!m_dialog) {
            if (object) object->deleteLater();
            reject();
            return;
        }
        object->setParent(this);
        connect(m_dialog, &QObject::destroyed, this, &DownloadReplaceRequest::reject);
        connect(m_dialog, &QWindow::visibleChanged, this, [this](bool visible) {
            if (!visible) reject();
        });
        const bool opened = QMetaObject::invokeMethod(m_dialog, "open", Qt::DirectConnection);
        if (guard && !m_finished && (!opened || !m_dialog || !m_dialog->isVisible())) reject();
    }

    Q_INVOKABLE void accept() { finish(m_dialog && m_dialog->isVisible()); }
    Q_INVOKABLE void reject() { finish(false); }

signals:
    void settled();

private:
    void finish(bool replace)
    {
        if (m_finished) return;
        m_finished = true;
        const auto owner = m_owner;
        const auto window = m_window;
        const QString path = m_targetPath;
        auto done = std::move(m_done);
        deleteLater();
        // Leave the QML signal stack before a consumer can destroy its owner and this dialog.
        // The owner context drops delivery if it dies; a hidden/destroyed window cannot authorize replacement.
        if (owner) {
            QMetaObject::invokeMethod(owner.data(), [window, path, replace, done = std::move(done)] {
                const bool confirmed = replace && window && window->isVisible();
                done(confirmed ? path : QString{}, confirmed);
            }, Qt::QueuedConnection);
        }
        emit settled();
    }

    QPointer<QWindow> m_window;
    QPointer<QObject> m_owner;
    QPointer<QWindow> m_dialog;
    const QString m_targetPath;
    std::function<void(const QString &, bool)> m_done;
    bool m_finished = false;
};

void styleFileDialog(QFileDialog &dialog, QWindow &parent)
{
    // QQuickStyle doesn't reach widgets. Keep the GXDE widget layout local to this
    // picker and read the same per-engine theme as the opening Quick window.
    auto *engine = qmlEngine(&parent);
    auto *gx = engine ? engine->singletonInstance<QObject *>(u"QtQuick.Controls.Gxde", u"GxdePalette") : nullptr;
    if (!gx) return;

    if (auto *style = QStyleFactory::create(QStringLiteral("Fusion"))) {
        style->setParent(&dialog);
        dialog.setStyle(style);
        for (auto *child : dialog.findChildren<QWidget *>()) child->setStyle(style);
    }
    const auto color = [gx](const char *name) { return gx->property(name).value<QColor>(); };
    const auto background = color("dialogBackground");
    const auto text = color("text");
    const auto disabled = color("textDisabled");
    QPalette palette(color("window"), background);
    palette.setColor(QPalette::Base, color("window"));
    palette.setColor(QPalette::AlternateBase, background);
    palette.setColor(QPalette::Highlight, color("highlight"));
    palette.setColor(QPalette::HighlightedText, color("highlightedText"));
    palette.setColor(QPalette::ButtonText, color("buttonText"));
    palette.setColor(QPalette::Disabled, QPalette::ButtonText, color("buttonDisabledText"));
    for (auto role : {QPalette::WindowText, QPalette::Text}) {
        palette.setColor(role, text);
        palette.setColor(QPalette::Disabled, role, disabled);
    }
    dialog.setPalette(palette);
}

class QtDesktopServices final : public IDesktopServices {
public:
    const QMimeData *clipboard() const override { return QGuiApplication::clipboard()->mimeData(); }
    void setClipboard(QMimeData *data) override { QGuiApplication::clipboard()->setMimeData(data); }
    void copyText(const QString &text) override { QGuiApplication::clipboard()->setText(text); }
    void chooseFiles(QWindow &parent, FilePurpose purpose, const QString &startDirectory,
                     QObject *owner, FileSelection done) override {
        const bool download = purpose == FilePurpose::SaveDownload;
        const bool searchExport = purpose == FilePurpose::ExportSearchConfiguration;
        const bool searchImport = purpose == FilePurpose::ImportSearchConfiguration;
        const bool accountExport = purpose == FilePurpose::ExportAccountConfiguration || searchExport;
        const QFileInfo suggestion(startDirectory);
        const QFileInfo directory(download ? suggestion.absolutePath() : startDirectory);
        const auto start = !startDirectory.isEmpty() && directory.isAbsolute() && directory.isDir() && directory.isReadable()
            ? directory.absoluteFilePath() : QDir::homePath();
        const bool saving = download || accountExport || purpose == FilePurpose::RestoreLegacyChat || purpose == FilePurpose::SaveFactoryOriginal;
        const auto title = download ? QObject::tr("下载另存为")
            : searchImport ? QObject::tr("导入搜索设置")
            : searchExport ? QObject::tr("导出搜索设置")
            : accountExport ? QObject::tr("导出账号配置")
            : purpose == FilePurpose::SaveFactoryOriginal ? QObject::tr("原件另存为新文件")
            : purpose == FilePurpose::RestoreLegacyChat ? QObject::tr("恢复旧版聊天到新文件")
            : purpose == FilePurpose::ImportLegacyChat ? QObject::tr("导入旧版聊天文件")
            : purpose == FilePurpose::ImportPreferences ? QObject::tr("选择旧版偏好文件")
            : purpose == FilePurpose::DesktopDataDirectory ? QObject::tr("选择桌面数据目录")
            : purpose == FilePurpose::WorkspaceDirectory ? QObject::tr("打开工作区文件夹")
            : QObject::tr("添加文件（保留原始内容）");
        auto *dialog = new QFileDialog;
        dialog->setOption(QFileDialog::DontUseNativeDialog);
        dialog->setWindowTitle(title);
        dialog->setDirectory(start);
        dialog->setAccessibleName(title); // Stable dialog label, independent of the window manager's caption suffix.
        dialog->setAttribute(Qt::WA_DeleteOnClose);
        dialog->setSupportedSchemes({QStringLiteral("file")});
        dialog->setAcceptMode(saving ? QFileDialog::AcceptSave : QFileDialog::AcceptOpen);
        if (purpose == FilePurpose::DesktopDataDirectory || purpose == FilePurpose::WorkspaceDirectory) {
            dialog->setFileMode(QFileDialog::Directory);
            dialog->setOption(QFileDialog::ShowDirsOnly);
            if (purpose == FilePurpose::WorkspaceDirectory) dialog->setOption(QFileDialog::ReadOnly);
        } else {
            dialog->setFileMode(saving ? QFileDialog::AnyFile : purpose == FilePurpose::ChatAttachments
                ? QFileDialog::ExistingFiles : QFileDialog::ExistingFile);
        }
        if (saving) {
            // Downloads ask separately so the writer receives the overwrite decision; other saves are new-only.
            dialog->setOption(QFileDialog::DontConfirmOverwrite);
            dialog->setOption(QFileDialog::DontResolveSymlinks);
            if (download) dialog->selectFile(suggestion.fileName());
            if (accountExport) {
                dialog->setLabelText(QFileDialog::Accept, title);
                dialog->setNameFilter(QObject::tr("JSON 文件 (*.json)"));
                dialog->setDefaultSuffix(QStringLiteral("json"));
                dialog->selectFile(searchExport ? QStringLiteral("gxde-search-config.json") : QStringLiteral("gxde-account-config.json"));
            }
        } else if (searchImport) {
            dialog->setOption(QFileDialog::DontResolveSymlinks);
            dialog->setNameFilter(QObject::tr("JSON 文件 (*.json)"));
        } else if (purpose == FilePurpose::ImportLegacyChat) {
            dialog->setNameFilters({QObject::tr("JSON 文件 (*.json)"), QObject::tr("所有文件 (*)")});
        } else if (purpose == FilePurpose::ImportPreferences) {
            dialog->setOption(QFileDialog::DontResolveSymlinks);
            dialog->setNameFilter(QObject::tr("INI 配置文件 (*.ini)"));
        }
        styleFileDialog(*dialog, parent);
        dialog->setScreen(parent.screen());
        dialog->setWindowModality(Qt::WindowModal);
        dialog->winId(); // A transient child of the Quick window, not an unrelated QWidget.
        dialog->windowHandle()->setTransientParent(&parent);
        QObject::connect(&parent, &QObject::destroyed, dialog, &QDialog::reject);
        if (download || accountExport || searchImport || purpose == FilePurpose::WorkspaceDirectory) {
            QObject::connect(&parent, &QWindow::visibleChanged, dialog, [dialog](bool visible) {
                if (!visible) dialog->reject();
            });
        }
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
        [window = QPointer<QWindow>(&parent), owner = QPointer<QObject>(owner), done = std::move(done)](const QList<QUrl> &urls) mutable {
            auto complete = std::exchange(done, {});
            if (!owner || !complete) return;
            if (!window || !window->isVisible() || urls.size() != 1 || !urls.first().isLocalFile()) { complete({}, false); return; }
            const QString path = urls.first().toLocalFile();
            const QFileInfo target(path);
            if (!target.exists() && !target.isSymLink()) { complete(path, false); return; }
            auto *request = new DownloadReplaceRequest(*window, path, owner, std::move(complete));
            request->open();
        });
}

#include "DesktopServices.moc"
