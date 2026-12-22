// =============================================================================
// SYNWAVE - tests/test_measure.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
#include "synwave/measure.hpp"

#include <cmath>
#include <complex>
#include <cstdio>
#include <vector>

#define CHECK(condition) do { if (!(condition)) { std::printf("FAIL line %d\n", __LINE__); return 1; } } while (false)

namespace {

using namespace synwave::analyzer;

bool near(double a, double b, double tolerance) { return std::fabs(a - b) <= tolerance; }

template <typename F>
bool throws_measure_error(F&& call) {
    try {
        call();
    } catch (const MeasureError&) {
        return true;
    }
    return false;
}

}  // namespace

int main() {
    const Config config;
    const double bin = config.bin_hz();

    // The FFT matches the definition.
    {
        std::vector<std::complex<double>> values;
        for (int n = 0; n < 16; ++n) {
            values.emplace_back(std::sin(n) + 0.5 * std::cos(3 * n), 0.0);
        }
        const auto result = fft(values);
        for (int k = 0; k < 16; ++k) {
            std::complex<double> direct(0.0, 0.0);
            for (int n = 0; n < 16; ++n) {
                const double angle = 2.0 * kPi * k * n / 16.0;
                direct += values[static_cast<std::size_t>(n)] * std::complex<double>(std::cos(angle), -std::sin(angle));
            }
            CHECK(std::abs(result[static_cast<std::size_t>(k)] - direct) < 1e-9);
        }
        CHECK(throws_measure_error([] { fft(std::vector<std::complex<double>>(12)); }));
    }

    // The portable noise source is the one the Python side repeats: splitmix64 with seed 1.
    {
        PortableNoise noise(1);
        CHECK(noise.next_u64() == 0x910A2DEC89025CC1ULL);
        PortableNoise a(9);
        PortableNoise b(9);
        PortableNoise c(10);
        CHECK(a.gauss(1.0) == b.gauss(1.0));
        CHECK(a.gauss(1.0) != c.gauss(1.0));
        const auto same_a = synthesize(config, 1000.0, -6.0, {}, 1e-3, 0.0, 9);
        const auto same_b = synthesize(config, 1000.0, -6.0, {}, 1e-3, 0.0, 9);
        const auto other = synthesize(config, 1000.0, -6.0, {}, 1e-3, 0.0, 10);
        CHECK(same_a == same_b);
        CHECK(same_a != other);
    }

    // Level whatever the frequency, from full scale to far below.
    for (int step = 0; step <= 40; ++step) {
        const double frequency = (300.0 + step * 0.025) * bin;
        const auto result = measure(synthesize(config, frequency, -10.0, {}, 0.0, step * 0.37), config);
        CHECK(near(result.level_dbfs, -10.0, 0.01));
        CHECK(std::fabs(result.frequency_hz - frequency) <= result.frequency_uncertainty_hz);
    }
    for (const double level : {0.0, -6.0, -20.0, -60.0, -90.0}) {
        const auto result = measure(synthesize(config, 20000.3, level), config);
        CHECK(near(result.level_dbfs, level, 0.01));
        CHECK(near(result.total_power_dbfs, level, 0.05));
        CHECK(result.simulated);
    }

    // Harmonics and distortion.
    {
        const std::vector<double> harmonics{-40.0, -50.0, -60.0};
        const auto result = measure(synthesize(config, 12345.6, -6.0, harmonics), config);
        CHECK(result.harmonics.size() >= 3);
        for (std::size_t i = 0; i < 3; ++i) {
            CHECK(result.harmonics[i].order == static_cast<int>(i) + 2);
            CHECK(near(result.harmonics[i].level_dbc, harmonics[i], 0.05));
            CHECK(result.harmonics[i].significant);
        }
        const double expected = 10.0 * std::log10(1e-4 + 1e-5 + 1e-6);
        CHECK(result.thd_db.has_value());
        CHECK(near(*result.thd_db, expected, 0.1));
    }
    {
        const auto result = measure(synthesize(config, 40000.0, -6.0), config);
        CHECK(result.harmonics.size() == 1);
        CHECK((result.harmonics_not_evaluated == std::vector<int>{3, 4, 5, 6}));
        const auto beyond = measure(synthesize(config, 60000.0, -6.0), config);
        CHECK(!beyond.thd_db.has_value());
        CHECK((beyond.harmonics_not_evaluated == std::vector<int>{2, 3, 4, 5, 6}));
    }

    // Noise density follows the noise that was put in; more noise declares more uncertainty.
    for (const double sigma : {1e-4, 1e-3, 1e-2}) {
        for (int seed = 1; seed <= 8; ++seed) {
            const auto result = measure(synthesize(config, 12345.6, -6.0, {}, sigma, 0.0, static_cast<std::uint64_t>(seed)), config);
            CHECK(result.noise_density_dbfs_per_hz.has_value());
            const double expected = 10.0 * std::log10(2.0 * sigma * sigma / config.sample_rate_hz / 0.5);
            CHECK(near(*result.noise_density_dbfs_per_hz, expected, 0.6));
        }
    }
    {
        const auto quiet = measure(synthesize(config, 20000.0, -20.0, {}, 1e-4, 0.0, 2), config);
        const auto loud = measure(synthesize(config, 20000.0, -20.0, {}, 3e-2, 0.0, 2), config);
        CHECK(loud.level_uncertainty_db > quiet.level_uncertainty_db);
        CHECK(loud.frequency_uncertainty_hz > quiet.frequency_uncertainty_hz);
    }

    // Refused input.
    {
        CHECK(throws_measure_error([&] { measure(std::vector<double>(100, 0.0), config); }));
        auto block = synthesize(config, 1000.0, -6.0);
        block[5] = std::nan("");
        CHECK(throws_measure_error([&] { measure(block, config); }));
        CHECK(throws_measure_error([&] { measure(std::vector<double>(static_cast<std::size_t>(config.block_size), 0.0), config); }));
    }
    return 0;
}
