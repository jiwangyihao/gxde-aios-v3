#pragma once

#include <QFileInfo>

namespace DesktopDataPaths::detail {
// Resolve again after mkpath; another process may have removed or replaced the entry.
inline const char *resolveDirectory(const QString &path, QString &canonical) {
    canonical = QFileInfo(path).canonicalFilePath();
    if (canonical.isEmpty()) return "canonical-empty";
    if (!QFileInfo(canonical).isDir()) return "canonical-not-dir";
    return nullptr;
}

// Return the first failed operation. The temporary file retains its ordinary RAII cleanup.
template<class File>
const char *checkTemporaryFile(File &file) {
    if (!file.open()) return "temp-open";
    if (file.write("1", 1) != 1) return "temp-write";
    if (!file.flush()) return "temp-flush";
    if (!file.remove()) return "temp-remove";
    return nullptr;
}
}
