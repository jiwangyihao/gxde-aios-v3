#pragma once

#include <atomic>
#include <cstdint>
#include <sys/types.h>

namespace gxde::platform::detail {

// Process-independent native stop state; no Qt application or running helper is needed.
// Each instance permanently belongs to its constructor's journal generation. A stop,
// reset, replacement or I/O fault invalidates existing grants even if no dispatch
// observed the stopped interval. Keep this gate alive as long as those grants.
class LocalStopGate final {
public:
    LocalStopGate() noexcept;
    ~LocalStopGate();
    LocalStopGate(const LocalStopGate &) = delete;
    LocalStopGate &operator=(const LocalStopGate &) = delete;

    bool valid() const noexcept;
    bool blocked() const noexcept;

    // Thread-safe, stop-only and independent of any event loop. Repeated stops also
    // advance the generation, including when called through an already-old gate.
    // False means persistence failed: callers must keep their local stop latched.
    bool trip() noexcept;

    // LOCAL CONFIRMATION ONLY. Construct a fresh gate BEFORE asking the user and
    // call reset on that same instance. Only its exact stopped generation can be
    // cleared; it never rearms this instance. New grants require a new gate.
    bool reset() noexcept;

private:
    struct View {
        std::uint64_t generation = 0;
        bool stopped = true;
    };
    bool inspect(View &view) const noexcept;
    bool fail() const noexcept;
    bool append(bool clearing, std::uint64_t expected) noexcept;

    int parent_ = -1;
    int directory_ = -1;
    int journal_ = -1;
    uid_t user_ = 0;
    dev_t directoryDevice_ = 0, journalDevice_ = 0;
    ino_t directoryInode_ = 0, journalInode_ = 0;
    std::uint64_t generation_ = 0;
    bool wasStopped_ = true;
    mutable std::atomic_bool unusable_{true};
    mutable std::atomic_bool latched_{true};
};

} // namespace gxde::platform::detail
