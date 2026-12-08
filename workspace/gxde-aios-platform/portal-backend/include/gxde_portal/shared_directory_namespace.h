#pragma once

#include <QtGlobal>

namespace gxde::platform {
// The caller owns the live process. Unknown or inaccessible identities do not match.
bool sharesDirectoryNamespace(qint64 processId);
}
