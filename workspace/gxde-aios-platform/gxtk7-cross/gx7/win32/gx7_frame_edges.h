// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

namespace gx7::win32 {
struct Edges {
    bool left, top, right, bottom;
};

// GetClientRect is half-open. All arguments are in the HWND's native pixels.
constexpr Edges clientEdges(int x, int y, int width, int height, int cx, int cy) noexcept
{
    if (x < 0 || x >= width || y < 0 || y >= height)
        return {};
    return {x < cx, y < cy, x >= width - cx, y >= height - cy};
}
} // namespace gx7::win32
