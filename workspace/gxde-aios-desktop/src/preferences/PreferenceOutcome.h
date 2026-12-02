#pragma once

// Owner-observed state for one proposed preference; never includes source contents.
enum class PreferenceOutcome { Eligible, Kept, Conflict, Unavailable, Applied, WriteFailed };
