#pragma once

#include <gxde_platform/status.h>

class QUrl;

namespace gxde::platform {
// GUI-thread entry for an explicitly confirmed, absolute local file URL without
// authority, query or fragment. Accepts reachable regular files and directories,
// not executable files, application bundles or launchers. Never runs the target.
// mimeType is a bare MIME type; directories always use inode/directory.
// Success acknowledges system handoff only, not opening, rendering or playback.
Status openLocalFile(const QUrl &url, const QString &mimeType);
} // namespace gxde::platform
