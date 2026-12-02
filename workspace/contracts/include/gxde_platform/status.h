#pragma once

#include <QString>

namespace gxde::platform {
inline constexpr int contractVersion = 1;
enum class Code { Ok, Unsupported, Denied, Cancelled, NotFound, Invalid, Busy, Stopped, Failed };
struct Status {
    Code code = Code::Ok;
    QString message;
    explicit operator bool() const noexcept { return code == Code::Ok; }
};
} // namespace gxde::platform
