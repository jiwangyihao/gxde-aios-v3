#pragma once

#include <QByteArray>
#include <QString>
#include <QUrl>
#include <functional>
#include <memory>

// A picker-approved, absent local destination. Keep the selected directory's
// identity across the network request; never follow a replacement directory,
// overwrite another file, or fall back to another folder/non-atomic copy.
class AccountExportTarget final {
public:
    static std::shared_ptr<AccountExportTarget> select(const QUrl &url);
    ~AccountExportTarget();
    bool write(const QByteArray &bytes, const std::function<bool()> &authorized);

private:
    explicit AccountExportTarget(QString path);
    bool current() const;
    struct Directory;
    const QString m_path;
    std::unique_ptr<Directory> m_directory;
};
