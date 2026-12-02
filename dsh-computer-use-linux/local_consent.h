#pragma once

#include <gxde_platform/computer_use.h>

// Helper-private UI. Neither the agent nor the wire protocol can resolve a prompt.
namespace gxde::platform::local {
const char *route(Channel channel);
QString displayText(QString text);
bool ask(const QString &message, const QString &detail = {});
bool grant(const ComputerWindow &window, LeaseLevel level, int ttlMs);
}
