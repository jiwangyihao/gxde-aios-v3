#pragma once

class QIODevice;

namespace LegacyIni {
enum class Value { Missing, False, True, Invalid, Duplicate };

struct Selection {
    Value panel = Value::Missing;
    Value todo = Value::Missing;
    bool capacity = false;
    bool valid = false;
};

// Reads from the current position of an already open, readable device.
// Invalid structure discards every selection; no source text leaves the reader.
Selection read(QIODevice &input);
}
