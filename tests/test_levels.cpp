// =============================================================================
// SYNWAVE - tests/test_levels.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
#include "synwave/levels.hpp"

#include <cmath>
#include <cstdio>
#include <vector>

#define CHECK(condition) do { if (!(condition)) { std::printf("FAIL line %d\n", __LINE__); return 1; } } while (false)

int main() {
    using synwave::analyzer::levels;
    CHECK(!levels({}).has_value());
    const auto result = levels({1.0, -1.0, 1.0, -1.0});
    CHECK(result.has_value());
    CHECK(result->rms == 1.0);
    CHECK(result->peak == 1.0);

    // One sample: its magnitude is both the rms and the peak, whatever its sign.
    const auto single = levels({-5.0});
    CHECK(single.has_value() && single->rms == 5.0 && single->peak == 5.0);

    // A silent block has rms and peak zero.
    const auto silent = levels({0.0, 0.0, 0.0});
    CHECK(silent.has_value() && silent->rms == 0.0 && silent->peak == 0.0);

    // The peak is a magnitude, taken from the sample that is furthest from zero on either side.
    const auto mixed = levels({1.0, -3.0, 2.0});
    CHECK(mixed.has_value() && mixed->peak == 3.0);
    CHECK(std::fabs(mixed->rms - std::sqrt(14.0 / 3.0)) < 1e-12);
    const auto positive = levels({1.0, 4.0, -2.0});
    CHECK(positive.has_value() && positive->peak == 4.0);

    // A constant block has rms equal to the magnitude of the constant.
    const auto constant = levels(std::vector<double>(1000, -0.25));
    CHECK(constant.has_value() && std::fabs(constant->rms - 0.25) < 1e-12 && constant->peak == 0.25);

    // The rms never exceeds the peak.
    const auto uneven = levels({0.5, 0.0, 0.0, 2.0, -1.0});
    CHECK(uneven.has_value() && uneven->rms <= uneven->peak && uneven->peak == 2.0);

    // An infinite sample gives an infinite peak and rms.
    const auto infinite = levels({1.0, HUGE_VAL});
    CHECK(infinite.has_value() && std::isinf(infinite->peak) && std::isinf(infinite->rms));
    return 0;
}
