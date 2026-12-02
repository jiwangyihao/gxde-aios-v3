#pragma once
#include <QByteArray>
namespace f135 {
inline bool allowedCase(const QByteArray &c) {
    return c=="accept-unpinned" || c=="accept-pinned" || c=="cancel" || c=="reject-enter" || c=="reject-drop";
}
// Shared by the producer and the independent verifier, never built into the receiver.
inline QByteArray sample(const QByteArray &c) {
    return c=="accept-pinned" || c=="reject-enter"
        ? QByteArray(u8"  F135 山茶 Δ ü\n另一行  B A\tZ\n请保留  \n")
        : QByteArray(u8"  F135 星火 Ω e\u0301\n第二行  A B\tC\n尾行  \n");
}
inline QByteArray guardText(){ return QByteArray(u8"F135 独立对照行：不要拖动"); }
}
