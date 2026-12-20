// =============================================================================
// SYNWAVE - tests/test_levels.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
#include "synwave/levels.hpp"

#include <cstdio>

#define CHECK(condition) do { if (!(condition)) { std::printf("FAIL line %d\n", __LINE__); return 1; } } while (false)

int main() {
    using synwave::analyzer::levels;
    CHECK(!levels({}).has_value());
    const auto result = levels({1.0, -1.0, 1.0, -1.0});
    CHECK(result.has_value());
    CHECK(result->rms == 1.0);
    CHECK(result->peak == 1.0);
    return 0;
}
