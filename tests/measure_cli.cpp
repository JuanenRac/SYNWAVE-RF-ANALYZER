// =============================================================================
// SYNWAVE - tests/measure_cli.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// Measures the cases of a parity file and prints every figure, one "key value" per line, for tests/test_parity.py.
// Usage: measure_cli <parity_cases.txt>
#include "synwave/measure.hpp"

#include <cstdio>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

namespace {

using synwave::analyzer::Config;
using synwave::analyzer::Measurement;

void number(const char* key, double value) { std::printf("%s %.17g\n", key, value); }

void optional_number(const char* key, const std::optional<double>& value) {
    if (value) {
        number(key, *value);
    } else {
        std::printf("%s none\n", key);
    }
}

std::vector<double> split(const std::string& text) {
    std::vector<double> values;
    if (text == "-") {
        return values;
    }
    std::stringstream stream(text);
    std::string part;
    while (std::getline(stream, part, ',')) {
        values.push_back(std::stod(part));
    }
    return values;
}

void print(const Measurement& m) {
    number("frequency_hz", m.frequency_hz);
    number("frequency_uncertainty_hz", m.frequency_uncertainty_hz);
    number("level_dbfs", m.level_dbfs);
    number("level_uncertainty_db", m.level_uncertainty_db);
    number("total_power_dbfs", m.total_power_dbfs);
    optional_number("thd_db", m.thd_db);
    optional_number("noise_density_dbfs_per_hz", m.noise_density_dbfs_per_hz);
    number("coverage_factor", m.coverage_factor);
    std::string skipped;
    for (const int order : m.harmonics_not_evaluated) {
        skipped += (skipped.empty() ? "" : ",") + std::to_string(order);
    }
    std::printf("harmonics_not_evaluated %s\n", skipped.empty() ? "-" : skipped.c_str());
    for (const auto& h : m.harmonics) {
        std::printf("harmonic_%d %.17g %.17g %.17g %d\n", h.order, h.frequency_hz, h.level_dbc, h.uncertainty_db,
                    h.significant ? 1 : 0);
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "usage: measure_cli <parity_cases.txt>\n");
        return 2;
    }
    std::ifstream file(argv[1]);
    if (!file) {
        std::fprintf(stderr, "cannot open %s\n", argv[1]);
        return 2;
    }
    const Config config;
    std::printf("config %.17g %d %.17g %d %d %d %d %d %d %.17g %.17g %.17g %.17g\n", config.sample_rate_hz,
                config.block_size, config.full_scale_amplitude, config.main_lobe_half_width_bins,
                config.harmonics_count, config.harmonic_search_bins, config.harmonic_edge_margin_bins,
                config.noise_exclusion_bins, config.noise_min_bins, config.level_systematic_db,
                config.frequency_systematic_bins, config.reference_clock_ppm, config.coverage_factor);
    std::string line;
    while (std::getline(file, line)) {
        if (line.empty() || line[0] == '#') {
            continue;
        }
        std::stringstream fields(line);
        std::string name;
        std::string harmonics;
        double frequency = 0.0;
        double level = 0.0;
        double noise = 0.0;
        double phase = 0.0;
        unsigned long long seed = 0;
        if (!(fields >> name >> frequency >> level >> noise >> phase >> seed >> harmonics)) {
            std::fprintf(stderr, "bad line: %s\n", line.c_str());
            return 2;
        }
        std::printf("case %s\n", name.c_str());
        try {
            const auto samples = synwave::analyzer::synthesize(config, frequency, level, split(harmonics), noise, phase, seed);
            print(synwave::analyzer::measure(samples, config));
        } catch (const synwave::analyzer::MeasureError& error) {
            std::printf("error %s\n", error.what());
        }
    }
    return 0;
}
