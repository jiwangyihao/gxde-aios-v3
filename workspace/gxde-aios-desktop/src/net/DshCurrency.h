#pragma once

#include <QStringView>
#include <algorithm>

namespace DshCurrency {
// Native settlement and pricing settings carry unit identifiers, not a list of legal tender.
inline bool isCode(QStringView unit) noexcept
{
    return unit.size() == 3 && std::all_of(unit.begin(), unit.end(), [](QChar c) { return c >= u'A' && c <= u'Z'; });
}
}
