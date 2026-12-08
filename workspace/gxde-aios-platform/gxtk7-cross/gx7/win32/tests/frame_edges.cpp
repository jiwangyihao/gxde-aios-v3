// SPDX-License-Identifier: GPL-3.0-or-later
#include "../gx7_frame_edges.h"
#include <cstdio>

namespace {
constexpr int width = 301, height = 209;
enum { left = 1, top = 2, right = 4, bottom = 8 };

bool check(int x, int y, int cx, int cy, int expected)
{
    const auto e = gx7::win32::clientEdges(x, y, width, height, cx, cy);
    const int actual = e.left * left + e.top * top + e.right * right + e.bottom * bottom;
    if (actual != expected)
        std::fprintf(stderr, "(%d,%d), band (%d,%d): expected %d, got %d\n",
                     x, y, cx, cy, expected, actual);
    return actual == expected;
}
} // namespace

int main()
{
    // Representative physical metrics, not observations of a Windows monitor.
    // Include unequal axes and the smaller caption-button band.
    constexpr int bands[][2] = {{8, 8}, {14, 14}, {12, 18}, {2, 2}};
    bool ok = true;
    for (const auto &band : bands) {
        const int cx = band[0], cy = band[1];
        ok &= check(cx - 1, height / 2, cx, cy, left);
        ok &= check(cx, height / 2, cx, cy, 0);
        ok &= check(width - cx, height / 2, cx, cy, right);
        ok &= check(width - cx - 1, height / 2, cx, cy, 0);
        ok &= check(width / 2, cy - 1, cx, cy, top);
        ok &= check(width / 2, cy, cx, cy, 0);
        ok &= check(width / 2, height - cy, cx, cy, bottom);
        ok &= check(width / 2, height - cy - 1, cx, cy, 0);
        ok &= check(0, 0, cx, cy, left | top);
        ok &= check(width - 1, 0, cx, cy, right | top);
        ok &= check(0, height - 1, cx, cy, left | bottom);
        ok &= check(width - 1, height - 1, cx, cy, right | bottom);
        ok &= check(-1, 0, cx, cy, 0);
        ok &= check(0, -1, cx, cy, 0);
        ok &= check(width, height - 1, cx, cy, 0);
        ok &= check(width - 1, height, cx, cy, 0);
    }
    ok &= check(0, 0, 0, 0, 0);
    ok &= check(width - 1, height - 1, 0, 0, 0);
    return ok ? 0 : 1;
}
