// =============================================================================
// SYNWAVE - include/synwave/measure.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// The measurement model of python/synwave_analyzer/measure.py, step for step: Hann window, FFT, level against
// full scale, frequency by interpolation, harmonics in dBc, noise density and the uncertainty declared for each
// figure. The synthetic generator uses a small portable noise source (splitmix64 and Box-Muller) that the Python
// side repeats, so the same seed gives the same block in both languages. Nothing here reads hardware.
#pragma once

#include <algorithm>
#include <cmath>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <optional>
#include <stdexcept>
#include <vector>

namespace synwave::analyzer {

inline constexpr double kPi = 3.141592653589793238462643383279502884;

// The block cannot be measured.
struct MeasureError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

// Same keys and defaults as python/synwave_analyzer/analyzer.json (a test compares them).
struct Config {
    double sample_rate_hz = 192000.0;
    int block_size = 4096;
    double full_scale_amplitude = 1.0;
    int main_lobe_half_width_bins = 3;
    int harmonics_count = 5;
    int harmonic_search_bins = 2;
    int harmonic_edge_margin_bins = 4;
    int noise_exclusion_bins = 6;
    int noise_min_bins = 16;
    double level_systematic_db = 0.05;
    double frequency_systematic_bins = 0.02;
    double reference_clock_ppm = 1.0;
    double coverage_factor = 2.0;

    double bin_hz() const { return sample_rate_hz / static_cast<double>(block_size); }
};

struct Harmonic {
    int order;
    double frequency_hz;
    double level_dbc;
    double uncertainty_db;
    // False when the band holds little more than noise: the level is then an upper bound.
    bool significant;
};

struct Measurement {
    double frequency_hz = 0.0;
    double frequency_uncertainty_hz = 0.0;
    double level_dbfs = 0.0;
    double level_uncertainty_db = 0.0;
    double total_power_dbfs = 0.0;
    std::vector<Harmonic> harmonics;
    // Orders that fall too close to, or beyond, the top of the spectrum.
    std::vector<int> harmonics_not_evaluated;
    std::optional<double> thd_db;
    std::optional<double> noise_density_dbfs_per_hz;
    double coverage_factor = 2.0;
    // Always true here: the samples are synthetic and nothing was measured on hardware.
    bool simulated = true;
};

inline double to_db(double power_ratio) { return 10.0 * std::log10(power_ratio); }

// Radix-2 FFT; the length has to be a power of two.
inline std::vector<std::complex<double>> fft(const std::vector<std::complex<double>>& values) {
    const std::size_t n = values.size();
    if (n == 0 || (n & (n - 1)) != 0) {
        throw MeasureError("the length has to be a power of two");
    }
    if (n == 1) {
        return {values[0]};
    }
    std::vector<std::complex<double>> even;
    std::vector<std::complex<double>> odd;
    even.reserve(n / 2);
    odd.reserve(n / 2);
    for (std::size_t i = 0; i < n; i += 2) {
        even.push_back(values[i]);
        odd.push_back(values[i + 1]);
    }
    const auto even_fft = fft(even);
    const auto odd_fft = fft(odd);
    std::vector<std::complex<double>> out(n);
    for (std::size_t k = 0; k < n / 2; ++k) {
        const double angle = (-2.0 * kPi * static_cast<double>(k)) / static_cast<double>(n);
        const std::complex<double> twiddle = std::exp(std::complex<double>(0.0, angle)) * odd_fft[k];
        out[k] = even_fft[k] + twiddle;
        out[k + n / 2] = even_fft[k] - twiddle;
    }
    return out;
}

inline std::vector<double> hann(std::size_t n) {
    std::vector<double> window(n);
    for (std::size_t i = 0; i < n; ++i) {
        window[i] = 0.5 - 0.5 * std::cos(2.0 * kPi * static_cast<double>(i) / static_cast<double>(n));
    }
    return window;
}

// The portable noise source: splitmix64 for the bits, Box-Muller for the Gaussian.
class PortableNoise {
public:
    explicit PortableNoise(std::uint64_t seed) : state_(seed) {}

    std::uint64_t next_u64() {
        state_ += 0x9E3779B97F4A7C15ULL;
        std::uint64_t z = state_;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }

    // In (0, 1): never exactly zero, so the logarithm is always finite.
    double uniform() { return (static_cast<double>(next_u64() >> 11) + 0.5) / 9007199254740992.0; }

    double gauss(double sigma) {
        const double u1 = uniform();
        const double u2 = uniform();
        return sigma * (std::sqrt(-2.0 * std::log(u1)) * std::cos(2.0 * kPi * u2));
    }

private:
    std::uint64_t state_;
};

inline double db_to_ratio(double db) { return std::pow(10.0, db / 20.0); }

// A block of samples: level_dbfs is the peak amplitude of the fundamental against full scale; harmonics_dbc[0] is the
// second harmonic, in dB below (negative) the fundamental; noise_rms is white Gaussian noise in units of full scale.
inline std::vector<double> synthesize(const Config& config, double frequency_hz, double level_dbfs,
                                      const std::vector<double>& harmonics_dbc = {}, double noise_rms = 0.0,
                                      double phase = 0.0, std::uint64_t seed = 1) {
    const double amplitude = config.full_scale_amplitude * db_to_ratio(level_dbfs);
    const double rate = config.sample_rate_hz;
    struct Tone {
        double frequency;
        double amplitude;
        double phase;
    };
    std::vector<Tone> tones{{frequency_hz, amplitude, phase}};
    int order = 2;
    for (const double dbc : harmonics_dbc) {
        tones.push_back({frequency_hz * order, amplitude * db_to_ratio(dbc), phase * order});
        ++order;
    }
    PortableNoise noise(seed);
    const double sigma = noise_rms * config.full_scale_amplitude;
    std::vector<double> samples;
    samples.reserve(static_cast<std::size_t>(config.block_size));
    for (int n = 0; n < config.block_size; ++n) {
        double value = 0.0;
        for (const Tone& tone : tones) {
            value += tone.amplitude * std::sin(2.0 * kPi * tone.frequency * static_cast<double>(n) / rate + tone.phase);
        }
        if (sigma != 0.0) {
            value += noise.gauss(sigma);
        }
        samples.push_back(value);
    }
    return samples;
}

inline Measurement measure(const std::vector<double>& samples, const Config& config) {
    constexpr double kDbPerNeper = 20.0 / 2.302585092994045684;  // 8.686 dB per unit of relative amplitude error
    constexpr double kStatCapDb = 20.0;
    const int n = config.block_size;
    if (n < 4 || (n & (n - 1)) != 0) {
        throw MeasureError("the block size has to be a power of two");
    }
    if (samples.size() != static_cast<std::size_t>(n)) {
        throw MeasureError("a block has a fixed number of samples");
    }
    for (const double s : samples) {
        if (!std::isfinite(s)) {
            throw MeasureError("the block holds a value that is not finite");
        }
    }
    const double full_scale = config.full_scale_amplitude;
    const int half_width = config.main_lobe_half_width_bins;
    const auto window = hann(static_cast<std::size_t>(n));
    double sum_w2 = 0.0;
    for (const double w : window) {
        sum_w2 += w * w;
    }
    std::vector<std::complex<double>> weighted(static_cast<std::size_t>(n));
    for (std::size_t i = 0; i < weighted.size(); ++i) {
        weighted[i] = std::complex<double>(samples[i] * window[i], 0.0);
    }
    const auto spectrum = fft(weighted);
    const int top = n / 2;
    // Mean square per bin, one side: the bins of a tone add up to its mean square, amplitude squared over two.
    std::vector<double> power(static_cast<std::size_t>(top));
    for (int k = 0; k < top; ++k) {
        const double magnitude = std::abs(spectrum[static_cast<std::size_t>(k)]);
        power[static_cast<std::size_t>(k)] = 2.0 * (magnitude * magnitude) / (static_cast<double>(n) * sum_w2);
    }
    power[0] = 0.0;
    const auto at = [&power](int k) { return power[static_cast<std::size_t>(k)]; };
    const auto band = [&](int centre) {
        double sum = 0.0;
        for (int k = std::max(1, centre - half_width); k < std::min(top, centre + half_width + 1); ++k) {
            sum += at(k);
        }
        return sum;
    };

    int peak = 0;
    for (int k = half_width + 1; k < top - half_width; ++k) {
        if (peak == 0 || at(k) > at(peak)) {
            peak = k;
        }
    }
    if (peak == 0 || at(peak) <= 0.0) {
        throw MeasureError("no tone found");
    }
    double magnitude[3];
    for (int i = 0; i < 3; ++i) {
        magnitude[i] = std::log(std::abs(spectrum[static_cast<std::size_t>(peak - 1 + i)]) + 1e-300);
    }
    const double denominator = magnitude[0] - 2.0 * magnitude[1] + magnitude[2];
    const double offset = denominator == 0.0 ? 0.0 : 0.5 * (magnitude[0] - magnitude[2]) / denominator;
    const double centre_bin = static_cast<double>(peak) + std::max(-0.5, std::min(0.5, offset));

    const double tone_power = band(peak);
    const double amplitude = std::sqrt(2.0 * tone_power);
    const double level_dbfs = to_db(amplitude * amplitude / (full_scale * full_scale));
    double sum_squares = 0.0;
    for (const double s : samples) {
        sum_squares += s * s;
    }
    const double total_power_dbfs = to_db(sum_squares / static_cast<double>(n) / (full_scale * full_scale / 2.0));

    std::vector<char> taken(static_cast<std::size_t>(top), 0);
    const auto take = [&](int from, int to) {  // inclusive
        for (int k = std::max(0, from); k <= std::min(top - 1, to); ++k) {
            taken[static_cast<std::size_t>(k)] = 1;
        }
    };
    take(peak - config.noise_exclusion_bins, peak + config.noise_exclusion_bins);

    struct Found {
        int order;
        double band_power;
    };
    std::vector<Found> found;
    std::vector<int> skipped;
    for (int order = 2; order < config.harmonics_count + 2; ++order) {
        const double expected = order * centre_bin;
        const int rounded = static_cast<int>(std::nearbyint(expected));  // ties to even, as Python's round
        if (expected > static_cast<double>(top - 1 - config.harmonic_edge_margin_bins) ||
            std::abs(rounded - peak) <= 2 * half_width) {
            skipped.push_back(order);
            continue;
        }
        int best = -1;
        for (int k = rounded - config.harmonic_search_bins; k <= rounded + config.harmonic_search_bins; ++k) {
            if (k < 0 || k >= top) {
                continue;
            }
            if (best < 0 || at(k) > at(best)) {
                best = k;
            }
        }
        if (best < 0) {
            skipped.push_back(order);
            continue;
        }
        found.push_back({order, band(best)});
        take(best - config.noise_exclusion_bins, best + config.noise_exclusion_bins);
    }

    std::vector<double> noise_values;
    for (int k = config.noise_exclusion_bins + 1; k < top; ++k) {
        if (!taken[static_cast<std::size_t>(k)]) {
            noise_values.push_back(at(k));
        }
    }
    // The power of a noise bin is exponential: its median is ln 2 times its mean, and the median does not follow the
    // leakage of a strong tone or the odd spur, which a plain mean would.
    std::optional<double> noise_mean;
    if (static_cast<int>(noise_values.size()) >= config.noise_min_bins) {
        std::sort(noise_values.begin(), noise_values.end());
        const std::size_t count = noise_values.size();
        const double median = count % 2 == 1 ? noise_values[count / 2]
                                             : (noise_values[count / 2 - 1] + noise_values[count / 2]) / 2.0;
        noise_mean = median / std::log(2.0);
    }
    std::optional<double> noise_density;
    if (noise_mean && *noise_mean > 0.0) {
        noise_density = to_db(*noise_mean / config.bin_hz() / (full_scale * full_scale / 2.0));
    }
    const double band_noise = noise_mean.value_or(0.0) * static_cast<double>(2 * half_width + 1);

    const double k = config.coverage_factor;
    const double relative_noise = std::sqrt(band_noise / tone_power);
    Measurement result;
    result.level_uncertainty_db =
        k * std::hypot(config.level_systematic_db, std::min(kStatCapDb, kDbPerNeper * relative_noise));
    const double frequency = centre_bin * config.bin_hz();
    const double systematic = config.frequency_systematic_bins * config.bin_hz();
    const double noise_term = relative_noise * config.bin_hz();
    const double clock = frequency * config.reference_clock_ppm * 1e-6;
    result.frequency_uncertainty_hz = k * std::sqrt(systematic * systematic + noise_term * noise_term + clock * clock);

    double found_power = 0.0;
    for (const Found& item : found) {
        const double stat =
            item.band_power > 0.0 ? std::min(kStatCapDb, kDbPerNeper * std::sqrt(band_noise / item.band_power)) : kStatCapDb;
        const double noise_db = kDbPerNeper * relative_noise;
        Harmonic harmonic;
        harmonic.order = item.order;
        harmonic.frequency_hz = item.order * frequency;
        harmonic.level_dbc = to_db(std::max(item.band_power, 1e-300) / tone_power);
        harmonic.uncertainty_db =
            k * std::sqrt(config.level_systematic_db * config.level_systematic_db + stat * stat + noise_db * noise_db);
        harmonic.significant = item.band_power > 4.0 * band_noise;
        result.harmonics.push_back(harmonic);
        found_power += item.band_power;
    }
    if (!found.empty()) {
        result.thd_db = to_db(found_power / tone_power);
    }
    result.frequency_hz = frequency;
    result.level_dbfs = level_dbfs;
    result.total_power_dbfs = total_power_dbfs;
    result.harmonics_not_evaluated = skipped;
    result.noise_density_dbfs_per_hz = noise_density;
    result.coverage_factor = k;
    return result;
}

}  // namespace synwave::analyzer
