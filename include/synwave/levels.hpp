// =============================================================================
// SYNWAVE - include/synwave/levels.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
#pragma once

#include <algorithm>
#include <cmath>
#include <optional>
#include <vector>

namespace synwave::analyzer {

struct Levels {
    double rms;
    double peak;
};

// Root mean square and peak of a block of samples; nothing for an empty block, never zero.
inline std::optional<Levels> levels(const std::vector<double>& samples) {
    if (samples.empty()) {
        return std::nullopt;
    }
    double sum = 0.0;
    double peak = 0.0;
    for (const double sample : samples) {
        sum += sample * sample;
        peak = std::max(peak, std::fabs(sample));
    }
    return Levels{std::sqrt(sum / static_cast<double>(samples.size())), peak};
}

}  // namespace synwave::analyzer
