// =============================================================================
// SYNWAVE - tests/test_measure_limits.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// Limits and failures of the measurement model: refused blocks, odd configurations, the portable noise source and the
// properties that hold for any block (scale, polarity, coverage factor). Every case is deterministic: fixed seeds, no
// clock, no files.
#include "synwave/measure.hpp"

#include <cmath>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <string>
#include <vector>

#define CHECK(condition) do { if (!(condition)) { std::printf("FAIL line %d\n", __LINE__); return 1; } } while (false)

namespace {

using namespace synwave::analyzer;

bool near(double a, double b, double tolerance) { return std::fabs(a - b) <= tolerance; }

// True when `call` throws a MeasureError whose message contains `part`.
template <typename F>
bool refuses(F&& call, const char* part) {
    try {
        call();
    } catch (const MeasureError& error) {
        return std::string(error.what()).find(part) != std::string::npos;
    }
    return false;
}

int test_fft_limits() {
    CHECK(refuses([] { fft(std::vector<std::complex<double>>()); }, "power of two"));
    CHECK(refuses([] { fft(std::vector<std::complex<double>>(3)); }, "power of two"));
    CHECK(refuses([] { fft(std::vector<std::complex<double>>(6)); }, "power of two"));

    // One value is its own transform; two values give the sum and the difference.
    const auto one = fft({std::complex<double>(2.5, -1.0)});
    CHECK(one.size() == 1 && one[0] == std::complex<double>(2.5, -1.0));
    const auto two = fft({std::complex<double>(3.0, 0.0), std::complex<double>(1.0, 0.0)});
    CHECK(two.size() == 2);
    CHECK(near(two[0].real(), 4.0, 1e-12) && near(two[1].real(), 2.0, 1e-12));

    // An impulse has a flat spectrum; a constant has only the first bin.
    std::vector<std::complex<double>> impulse(8, std::complex<double>(0.0, 0.0));
    impulse[0] = std::complex<double>(1.0, 0.0);
    for (const auto& value : fft(impulse)) {
        CHECK(std::abs(value - std::complex<double>(1.0, 0.0)) < 1e-12);
    }
    const auto constant = fft(std::vector<std::complex<double>>(8, std::complex<double>(1.0, 0.0)));
    CHECK(std::abs(constant[0] - std::complex<double>(8.0, 0.0)) < 1e-12);
    for (std::size_t k = 1; k < constant.size(); ++k) {
        CHECK(std::abs(constant[k]) < 1e-12);
    }

    // Parseval: the energy in time and in frequency agree.
    std::vector<std::complex<double>> values;
    for (int n = 0; n < 64; ++n) {
        values.emplace_back(std::sin(0.7 * n) + 0.25 * std::cos(2.9 * n), 0.0);
    }
    double in_time = 0.0;
    for (const auto& value : values) {
        in_time += std::norm(value);
    }
    double in_frequency = 0.0;
    for (const auto& value : fft(values)) {
        in_frequency += std::norm(value);
    }
    CHECK(near(in_frequency / 64.0, in_time, 1e-9));
    return 0;
}

int test_hann_limits() {
    CHECK(hann(0).empty());
    const auto single = hann(1);
    CHECK(single.size() == 1 && single[0] == 0.0);
    const auto four = hann(4);
    CHECK(four.size() == 4);
    CHECK(near(four[0], 0.0, 1e-12) && near(four[1], 0.5, 1e-12) && near(four[2], 1.0, 1e-12) && near(four[3], 0.5, 1e-12));
    // The periodic window used for spectra adds up to half its length.
    double sum = 0.0;
    for (const double w : hann(4096)) {
        sum += w;
    }
    CHECK(near(sum, 2048.0, 1e-9));
    return 0;
}

int test_conversions() {
    CHECK(to_db(1.0) == 0.0);
    CHECK(near(to_db(100.0), 20.0, 1e-12));
    CHECK(near(to_db(0.1), -10.0, 1e-12));
    CHECK(db_to_ratio(0.0) == 1.0);
    CHECK(near(db_to_ratio(20.0), 10.0, 1e-12));
    CHECK(near(db_to_ratio(-20.0), 0.1, 1e-12));
    // An amplitude ratio squared is a power ratio: the two conversions agree.
    CHECK(near(to_db(db_to_ratio(-37.5) * db_to_ratio(-37.5)), -37.5, 1e-9));
    return 0;
}

int test_portable_noise_limits() {
    // Known answers of splitmix64: the generator the Python side repeats.
    PortableNoise zero(0);
    CHECK(zero.next_u64() == 0xE220A8397B1DCDAFULL);
    PortableNoise one(1);
    CHECK(one.next_u64() == 0x910A2DEC89025CC1ULL);
    CHECK(one.next_u64() == 0xBEEB8DA1658EEC67ULL);
    CHECK(one.next_u64() == 0xF893A2EEFB32555EULL);

    // Different seeds give different streams; the same seed gives the same one.
    PortableNoise a(5);
    PortableNoise b(5);
    PortableNoise c(6);
    for (int i = 0; i < 100; ++i) {
        const std::uint64_t x = a.next_u64();
        CHECK(x == b.next_u64());
        CHECK(x != c.next_u64());
    }

    // The uniform source stays strictly inside (0, 1) and is centred; the Gaussian has the sigma that was asked for.
    for (const std::uint64_t seed : {1ULL, 2ULL, 12345ULL}) {
        PortableNoise uniform_source(seed);
        double sum = 0.0;
        for (int i = 0; i < 20000; ++i) {
            const double u = uniform_source.uniform();
            CHECK(u > 0.0 && u < 1.0);
            sum += u;
        }
        CHECK(near(sum / 20000.0, 0.5, 0.02));

        PortableNoise gauss_source(seed);
        double total = 0.0;
        double squares = 0.0;
        for (int i = 0; i < 20000; ++i) {
            const double g = gauss_source.gauss(2.0);
            CHECK(std::isfinite(g));
            total += g;
            squares += g * g;
        }
        const double mean = total / 20000.0;
        const double deviation = std::sqrt(squares / 20000.0 - mean * mean);
        CHECK(near(mean, 0.0, 0.1));
        CHECK(near(deviation, 2.0, 0.1));
    }
    PortableNoise silent(3);
    CHECK(silent.gauss(0.0) == 0.0);
    return 0;
}

int test_synthesize_limits() {
    const Config config;

    // With no frequency and a quarter-turn phase every sample is the amplitude; full scale multiplies it.
    const auto flat = synthesize(config, 0.0, 0.0, {}, 0.0, kPi / 2.0);
    CHECK(flat.size() == static_cast<std::size_t>(config.block_size));
    for (const double sample : flat) {
        CHECK(near(sample, 1.0, 1e-12));
    }
    Config scaled;
    scaled.full_scale_amplitude = 2.0;
    for (const double sample : synthesize(scaled, 0.0, 0.0, {}, 0.0, kPi / 2.0)) {
        CHECK(near(sample, 2.0, 1e-12));
    }
    for (const double sample : synthesize(config, 0.0, -20.0, {}, 0.0, kPi / 2.0)) {
        CHECK(near(sample, 0.1, 1e-12));
    }

    // The length follows the configuration, down to nothing.
    Config small;
    small.block_size = 8;
    CHECK(synthesize(small, 1000.0, -6.0).size() == 8);
    small.block_size = 0;
    CHECK(synthesize(small, 1000.0, -6.0).empty());

    // Without noise the seed changes nothing; with noise it does, and noise changes the block.
    CHECK(synthesize(config, 1000.0, -6.0, {}, 0.0, 0.0, 1) == synthesize(config, 1000.0, -6.0, {}, 0.0, 0.0, 99));
    CHECK(synthesize(config, 1000.0, -6.0, {}, 1e-3, 0.0, 1) != synthesize(config, 1000.0, -6.0, {}, 1e-3, 0.0, 2));
    CHECK(synthesize(config, 1000.0, -6.0, {}, 1e-3, 0.0, 1) != synthesize(config, 1000.0, -6.0));

    // A harmonic list adds one tone per entry and nothing else.
    const auto plain = synthesize(config, 1000.0, -6.0);
    CHECK(synthesize(config, 1000.0, -6.0, std::vector<double>{}) == plain);
    CHECK(synthesize(config, 1000.0, -6.0, std::vector<double>{-40.0}) != plain);
    return 0;
}

int test_refused_blocks() {
    const Config config;
    const std::size_t good = static_cast<std::size_t>(config.block_size);

    // The wrong number of samples, in both directions.
    CHECK(refuses([&] { measure(std::vector<double>(good - 1, 0.5), config); }, "fixed number of samples"));
    CHECK(refuses([&] { measure(std::vector<double>(good + 1, 0.5), config); }, "fixed number of samples"));
    CHECK(refuses([&] { measure(std::vector<double>(), config); }, "fixed number of samples"));

    // Values that are not finite, wherever they are.
    for (const std::size_t at : {std::size_t{0}, good / 2, good - 1}) {
        for (const double bad : {std::nan(""), std::numeric_limits<double>::infinity(), -std::numeric_limits<double>::infinity()}) {
            auto block = synthesize(config, 1000.0, -6.0);
            block[at] = bad;
            CHECK(refuses([&] { measure(block, config); }, "not finite"));
        }
    }

    // A silent block has no tone.
    CHECK(refuses([&] { measure(std::vector<double>(good, 0.0), config); }, "no tone found"));

    // The block size of the configuration has to be a power of two of at least four, whatever the block holds.
    for (const int size : {-8, 0, 1, 2, 3, 6, 100, 4095}) {
        Config odd;
        odd.block_size = size;
        const std::size_t count = size > 0 ? static_cast<std::size_t>(size) : 0U;
        CHECK(refuses([&] { measure(std::vector<double>(count, 0.5), odd); }, "power of two"));
    }

    // A block too short to hold a main lobe and its neighbours has no tone either.
    for (const int size : {4, 8}) {
        Config tiny;
        tiny.block_size = size;
        std::vector<double> block(static_cast<std::size_t>(size), 0.0);
        block[1] = 1.0;
        block[3] = -1.0;
        CHECK(refuses([&] { measure(block, tiny); }, "no tone found"));
    }

    // A refusal is a std::runtime_error too.
    try {
        measure(std::vector<double>(3, 0.0), config);
        CHECK(false);
    } catch (const std::runtime_error&) {
    }
    return 0;
}

// Other sample rates, block sizes and full scale: the figures follow the configuration.
int test_other_configurations() {
    Config small;
    small.sample_rate_hz = 48000.0;
    small.block_size = 1024;
    const double small_bin = small.bin_hz();
    CHECK(near(small_bin, 46.875, 1e-12));
    const auto narrow = measure(synthesize(small, 100.3 * small_bin, -10.0), small);
    CHECK(near(narrow.level_dbfs, -10.0, 0.01));
    CHECK(near(narrow.frequency_hz, 100.3 * small_bin, 0.05 * small_bin));

    Config large;
    large.sample_rate_hz = 96000.0;
    large.block_size = 8192;
    const auto wide = measure(synthesize(large, 700.3 * large.bin_hz(), -20.0), large);
    CHECK(near(wide.level_dbfs, -20.0, 0.01));
    CHECK(near(wide.frequency_hz, 700.3 * large.bin_hz(), 0.05 * large.bin_hz()));

    Config loud;
    loud.full_scale_amplitude = 2.0;
    const auto scaled = measure(synthesize(loud, 12345.6, -6.0), loud);
    CHECK(near(scaled.level_dbfs, -6.0, 0.01));
    return 0;
}

// How many harmonics are looked for, and which ones are too close to the fundamental to be told apart from it.
int test_harmonic_selection() {
    Config config;
    config.harmonics_count = 0;
    auto result = measure(synthesize(config, 12345.6, -6.0, {-40.0}), config);
    CHECK(result.harmonics.empty() && result.harmonics_not_evaluated.empty() && !result.thd_db.has_value());

    config.harmonics_count = 1;
    result = measure(synthesize(config, 12345.6, -6.0, {-40.0}), config);
    CHECK(result.harmonics.size() == 1 && result.harmonics[0].order == 2);
    CHECK(result.harmonics_not_evaluated.empty());
    CHECK(result.thd_db.has_value() && near(*result.thd_db, -40.0, 0.05));

    // A fundamental at bin 5: the second harmonic lies within two main lobes of it and is not evaluated.
    const Config base;
    const auto low = measure(synthesize(base, 5.0 * base.bin_hz(), -6.0), base);
    CHECK((low.harmonics_not_evaluated == std::vector<int>{2}));
    CHECK(low.harmonics.size() == 4 && low.harmonics[0].order == 3);
    CHECK(near(low.frequency_hz, 5.0 * base.bin_hz(), 0.05 * base.bin_hz()));
    return 0;
}

// Without enough bins for the noise there is no noise figure and the declared uncertainty has only its fixed terms.
int test_no_noise_estimate() {
    Config config;
    config.noise_min_bins = 100000;
    const auto result = measure(synthesize(config, 12345.6, -6.0, {-40.0}, 1e-3, 0.0, 5), config);
    CHECK(!result.noise_density_dbfs_per_hz.has_value());
    CHECK(near(result.level_uncertainty_db, config.coverage_factor * config.level_systematic_db, 1e-9));
    const double systematic = config.frequency_systematic_bins * config.bin_hz();
    const double clock = result.frequency_hz * config.reference_clock_ppm * 1e-6;
    CHECK(near(result.frequency_uncertainty_hz, config.coverage_factor * std::sqrt(systematic * systematic + clock * clock), 1e-9));
    CHECK(!result.harmonics.empty() && result.harmonics[0].significant);
    CHECK(near(result.harmonics[0].uncertainty_db, config.coverage_factor * config.level_systematic_db, 1e-9));
    return 0;
}

// Properties that hold for any block.
int test_block_properties() {
    const Config config;
    const auto block = synthesize(config, 12345.6, -6.0, {-40.0, -50.0}, 1e-3, 0.0, 3);
    const auto reference = measure(block, config);
    CHECK(reference.noise_density_dbfs_per_hz.has_value());

    // Twice the amplitude is 6.02 dB more everywhere it is an absolute level, and changes nothing that is relative.
    std::vector<double> doubled = block;
    for (double& sample : doubled) {
        sample *= 2.0;
    }
    const double gain = 20.0 * std::log10(2.0);
    const auto louder = measure(doubled, config);
    CHECK(near(louder.level_dbfs - reference.level_dbfs, gain, 1e-6));
    CHECK(near(louder.total_power_dbfs - reference.total_power_dbfs, gain, 1e-6));
    CHECK(near(*louder.noise_density_dbfs_per_hz - *reference.noise_density_dbfs_per_hz, gain, 1e-6));
    CHECK(near(louder.frequency_hz, reference.frequency_hz, 1e-6));
    CHECK(near(louder.level_uncertainty_db, reference.level_uncertainty_db, 1e-6));
    CHECK(near(louder.frequency_uncertainty_hz, reference.frequency_uncertainty_hz, 1e-6));
    CHECK(louder.harmonics.size() == reference.harmonics.size());
    for (std::size_t i = 0; i < reference.harmonics.size(); ++i) {
        CHECK(near(louder.harmonics[i].level_dbc, reference.harmonics[i].level_dbc, 1e-6));
        CHECK(near(louder.harmonics[i].uncertainty_db, reference.harmonics[i].uncertainty_db, 1e-6));
    }

    // Inverting the polarity changes nothing.
    std::vector<double> inverted = block;
    for (double& sample : inverted) {
        sample = -sample;
    }
    const auto flipped = measure(inverted, config);
    CHECK(near(flipped.level_dbfs, reference.level_dbfs, 1e-9));
    CHECK(near(flipped.frequency_hz, reference.frequency_hz, 1e-9));
    CHECK(near(flipped.total_power_dbfs, reference.total_power_dbfs, 1e-9));
    CHECK(flipped.harmonics.size() == reference.harmonics.size());

    // The coverage factor multiplies every declared uncertainty and nothing else.
    Config one = config;
    one.coverage_factor = 1.0;
    Config three = config;
    three.coverage_factor = 3.0;
    const auto narrow = measure(block, one);
    const auto wide = measure(block, three);
    CHECK(wide.coverage_factor == 3.0 && narrow.coverage_factor == 1.0);
    CHECK(near(wide.level_uncertainty_db, 3.0 * narrow.level_uncertainty_db, 1e-9));
    CHECK(near(wide.frequency_uncertainty_hz, 3.0 * narrow.frequency_uncertainty_hz, 1e-9));
    CHECK(wide.harmonics.size() == narrow.harmonics.size());
    for (std::size_t i = 0; i < narrow.harmonics.size(); ++i) {
        CHECK(near(wide.harmonics[i].uncertainty_db, 3.0 * narrow.harmonics[i].uncertainty_db, 1e-9));
        CHECK(wide.harmonics[i].level_dbc == narrow.harmonics[i].level_dbc);
    }
    CHECK(wide.level_dbfs == narrow.level_dbfs && wide.frequency_hz == narrow.frequency_hz);

    // Measuring the same block twice gives the same figures.
    const auto again = measure(block, config);
    CHECK(again.level_dbfs == reference.level_dbfs && again.frequency_hz == reference.frequency_hz);
    CHECK(again.simulated && Measurement().simulated && !Measurement().thd_db.has_value());
    return 0;
}

}  // namespace

int main() {
    if (test_fft_limits() != 0 || test_hann_limits() != 0 || test_conversions() != 0 || test_portable_noise_limits() != 0 ||
        test_synthesize_limits() != 0 || test_refused_blocks() != 0 || test_other_configurations() != 0 ||
        test_harmonic_selection() != 0 || test_no_noise_estimate() != 0 || test_block_properties() != 0) {
        return 1;
    }
    return 0;
}
