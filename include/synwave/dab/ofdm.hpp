// =============================================================================
// SYNWAVE - include/synwave/dab/ofdm.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// The OFDM side of a mode I receiver (EN 300 401 clause 14): Fourier transform, synchronisation in time and frequency and
// differential demodulation of one transmission frame into soft bits.
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <utility>
#include <vector>

#include "synwave/dab/tables.hpp"

namespace synwave::dab {

using Sample = std::complex<float>;

constexpr double kPi = 3.14159265358979323846;
//: Samples the Fourier window starts before the end of the guard interval.
constexpr int kEarly = 40;

// std::complex multiplication carries checks for infinities that stop vectorisation; these values are always finite.
inline Sample times(Sample a, Sample b) {
    return {a.real() * b.real() - a.imag() * b.imag(), a.real() * b.imag() + a.imag() * b.real()};
}

inline Sample times_conj(Sample a, Sample b) {
    return {a.real() * b.real() + a.imag() * b.imag(), a.imag() * b.real() - a.real() * b.imag()};
}

// Forward transform of kUseful points, in place.
class Fft {
public:
    Fft() {
        for (std::size_t m = 0; m < kUseful; ++m) {
            std::size_t r = 0;
            for (unsigned b = 0; b < 11; ++b) r |= ((m >> b) & 1U) << (10 - b);
            reversed_[m] = r;
        }
        // The twiddles of the stage with `half` butterflies start at index half - 1.
        std::size_t at = 0;
        for (std::size_t half = 1; half < kUseful; half *= 2)
            for (std::size_t j = 0; j < half; ++j, ++at)
                roots_[at] = Sample(std::polar(1.0, -kPi * static_cast<double>(j) / static_cast<double>(half)));
    }

    void forward(Sample* v) const {
        for (std::size_t m = 0; m < kUseful; ++m)
            if (m < reversed_[m]) std::swap(v[m], v[reversed_[m]]);
        for (std::size_t half = 1; half < kUseful; half *= 2) {
            const Sample* root = &roots_[half - 1];
            for (std::size_t start = 0; start < kUseful; start += 2 * half) {
                Sample* low = v + start;
                Sample* high = low + half;
                for (std::size_t j = 0; j < half; ++j) {
                    const Sample t = times(high[j], root[j]);
                    high[j] = low[j] - t;
                    low[j] += t;
                }
            }
        }
    }

private:
    std::array<std::size_t, kUseful> reversed_{};
    std::array<Sample, kUseful - 1> roots_{};
};

// Removes a frequency error of `carriers` carrier spacings from `count` samples; `first` is the absolute index of in[0].
inline void derotate(const Sample* in, std::size_t count, double carriers, long long first, Sample* out) {
    const double step = -2.0 * kPi * carriers / kUseful;
    const Sample turn(std::polar(1.0, step));
    for (std::size_t at = 0; at < count; at += 256) {
        // The oscillator restarts from an exact value every 256 samples, so the rounding does not build up.
        const double phase = std::fmod(step * static_cast<double>(first + static_cast<long long>(at)), 2.0 * kPi);
        Sample spin(std::polar(1.0, phase));
        const std::size_t end = std::min(count, at + 256);
        for (std::size_t i = at; i < end; ++i) {
            out[i] = times(in[i], spin);
            spin = times(spin, turn);
        }
    }
}

// Frequency error in carriers, within half a carrier, from the repetition of the guard intervals of the frame whose null
// symbol begins at frame[0].
inline double fine_offset(const Sample* frame) {
    double re = 0.0, im = 0.0;
    for (int symbol = 0; symbol < kSymbols; ++symbol) {
        const Sample* head = frame + kNull + symbol * kSymbol + 64;
        Sample sum{};
        for (int i = 0; i < kGuard - 96; ++i) sum += times_conj(head[kUseful + i], head[i]);
        re += sum.real();
        im += sum.imag();
    }
    return std::atan2(im, re) / (2.0 * kPi);
}

struct Timing {
    int offset = 0;       // add to the assumed frame start
    double peak_db = 0.0;  // how far the phase reference stands out of the rest of its correlation
};

class PhaseReference {
public:
    PhaseReference() {
        const auto quarters = phase_reference();
        static const Sample points[4] = {{1.F, 0.F}, {0.F, 1.F}, {-1.F, 0.F}, {0.F, -1.F}};
        for (int k = -kCarriers / 2; k <= kCarriers / 2; ++k)
            if (k != 0) value_[static_cast<std::size_t>(k + kCarriers / 2)] = points[quarters[static_cast<std::size_t>(k + 768)]];
    }

    Sample at(int k) const { return value_[static_cast<std::size_t>(k + kCarriers / 2)]; }

    // Whole carriers of frequency error: neighbouring carriers are compared with each other, so the answer does not depend
    // on the exact start of the window.
    int whole_offset(const Sample* spectrum, int largest) const {
        double best = -1.0;
        int found = 0;
        for (int shift = -largest; shift <= largest; ++shift) {
            Sample sum{};
            for (int k = -kCarriers / 2 + 1; k <= kCarriers / 2; ++k) {
                if (k == 0 || k == 1) continue;
                const Sample pair = times_conj(spectrum[bin(k + shift)], spectrum[bin(k - 1 + shift)]);
                sum += times_conj(pair, times_conj(at(k), at(k - 1)));
            }
            const double size = std::norm(sum);
            if (size > best) best = size, found = shift;
        }
        return found;
    }

    // The impulse response of the channel seen by a window taken kEarly samples before the useful part; `shift` is the
    // whole-carrier error not yet removed. The first path that reaches a tenth of the power of the strongest one is taken,
    // so that a weaker early path is not left outside the guard interval.
    Timing timing(const Sample* spectrum, int shift, const Fft& fft) const {
        std::vector<Sample> work(kUseful);
        for (int k = -kCarriers / 2; k <= kCarriers / 2; ++k)
            if (k != 0) work[static_cast<std::size_t>(bin(k))] = std::conj(times_conj(spectrum[bin(k + shift)], at(k)));
        fft.forward(work.data());  // |inverse transform|
        double peak = 0.0, total = 0.0;
        int where = 0;
        for (int i = 0; i < kUseful; ++i) {
            const double power = std::norm(work[static_cast<std::size_t>(i)]);
            total += power;
            if (power > peak) peak = power, where = i;
        }
        int first = where;
        for (int back = kGuard; back > 0; --back) {
            const int i = (where - back + kUseful) % kUseful;
            if (std::norm(work[static_cast<std::size_t>(i)]) > 0.1 * peak) {
                first = i;
                break;
            }
        }
        Timing out;
        out.offset = (first < kUseful / 2 ? first : first - kUseful) - kEarly;
        out.peak_db = total > 0.0 ? 10.0 * std::log10(peak * kUseful / total) : 0.0;
        return out;
    }

    static int bin(int k) { return (k + kUseful) % kUseful; }

private:
    std::array<Sample, kCarriers + 1> value_{};
};

// Differential demodulation (clause 14.7) of the 76 symbols of a frame into soft bits, one for each transmitted bit.
class Demodulator {
public:
    //: How much of the reference of each carrier is taken from the earlier symbols, turned by what was decided for them:
    //: 0 is plain differential detection, towards 1 it approaches coherent detection and follows changes more slowly.
    double memory = 0.25;

    Demodulator() {
        const auto table = frequency_interleaver();
        for (std::size_t n = 0; n < kCarriers; ++n) {
            const int k = table[n];
            order_[n] = static_cast<std::size_t>(k < 0 ? k + kCarriers / 2 : k + kCarriers / 2 - 1);
        }
    }

    // `frame` begins at the null symbol and is already free of the frequency error. `soft` receives 75 * 3072 values,
    // positive for a 0. Returns the modulation error ratio of the decisions in dB.
    double demodulate(const Sample* frame, const Fft& fft, std::vector<std::int16_t>& soft) {
        std::vector<Sample> work(kUseful), reference(kCarriers), values(static_cast<std::size_t>(kSymbols - 1) * kCarriers);
        std::array<Sample, kCarriers> now{}, raw{};
        const float keep = static_cast<float>(memory);
        for (int symbol = 0; symbol < kSymbols; ++symbol) {
            const Sample* first = frame + kNull + symbol * kSymbol + kGuard - kEarly;
            std::copy(first, first + kUseful, work.begin());
            fft.forward(work.data());
            for (std::size_t c = 0; c < kCarriers; ++c) now[c] = work[static_cast<std::size_t>(PhaseReference::bin(carrier(c)))];
            if (symbol == 0) {
                std::copy(now.begin(), now.end(), reference.begin());
                continue;
            }
            for (std::size_t c = 0; c < kCarriers; ++c) raw[c] = times_conj(now[c], reference[c]);
            // The fourth power takes the four points to -1: what is left is the turn common to all carriers (frequency
            // error) and its change from carrier to carrier (sampling clock error), one value for each half.
            double half[2] = {0.0, 0.0};
            for (std::size_t h = 0; h < 2; ++h) {
                double re = 0.0, im = 0.0;
                for (std::size_t c = h * kCarriers / 2; c < (h + 1) * kCarriers / 2; ++c) {
                    const Sample z = raw[c];
                    const float size = std::norm(z);
                    if (size <= 0.F) continue;
                    const Sample square = times(z, z);
                    const Sample fourth = times(square, square) * (1.F / (size * std::sqrt(size)));
                    re += fourth.real();
                    im += fourth.imag();
                }
                half[h] = std::atan2(-im, -re) / 4.0;
            }
            const double turn = (half[0] + half[1]) / 2.0, slope = (half[1] - half[0]) / (kCarriers / 2);
            Sample* out = &values[static_cast<std::size_t>(symbol - 1) * kCarriers];
            Sample spin(std::polar(1.0, turn + slope * carrier(0)));
            const Sample step(std::polar(1.0, slope));
            constexpr float kHalfRoot = 0.70710678F;
            for (std::size_t c = 0; c < kCarriers; ++c) {
                if (c == kCarriers / 2) spin = times(spin, step);  // carrier 0 is not used
                out[c] = times_conj(raw[c], spin);
                const Sample sent(out[c].real() < 0.F ? -kHalfRoot : kHalfRoot, out[c].imag() < 0.F ? -kHalfRoot : kHalfRoot);
                reference[c] = now[c] * (1.F - keep) + times(times(reference[c], sent), spin) * keep;
                spin = times(spin, step);
            }
        }
        return weigh(values, soft);
    }

private:
    static int carrier(std::size_t c) {
        const int i = static_cast<int>(c);
        return i < kCarriers / 2 ? i - kCarriers / 2 : i - kCarriers / 2 + 1;
    }

    // A differential value already carries the square of the level of its carrier, which is its reliability under even
    // noise. What is added here is the noise itself, seen around each carrier over the whole frame, so that the carriers
    // under an interferer count for little in the decoder.
    double weigh(const std::vector<Sample>& values, std::vector<std::int16_t>& soft) const {
        constexpr std::size_t rows = kSymbols - 1;
        constexpr std::size_t around = 8;
        // Symbol by symbol, the order the values lie in.
        std::vector<float> level(kCarriers, 0.F), spread(kCarriers, 0.F), noise_of(kCarriers, 0.F);
        for (std::size_t r = 0; r < rows; ++r) {
            const Sample* row = &values[r * kCarriers];
            for (std::size_t c = 0; c < kCarriers; ++c) level[c] += std::fabs(row[c].real()) + std::fabs(row[c].imag());
        }
        for (float& v : level) v /= 2.F * rows;
        for (std::size_t r = 0; r < rows; ++r) {
            const Sample* row = &values[r * kCarriers];
            for (std::size_t c = 0; c < kCarriers; ++c) {
                const float a = std::fabs(row[c].real()) - level[c], b = std::fabs(row[c].imag()) - level[c];
                spread[c] += a * a + b * b;
            }
        }
        double signal = 0.0, noise = 0.0;
        for (std::size_t c = 0; c < kCarriers; ++c) {
            const float variance = spread[c] / (2.F * rows);
            noise_of[c] = level[c] > 0.F ? variance / level[c] : 0.F;
            signal += static_cast<double>(level[c]) * level[c];
            noise += variance;
        }
        std::vector<float> sorted(noise_of);
        std::nth_element(sorted.begin(), sorted.begin() + kCarriers / 2, sorted.end());
        const float usual = sorted[kCarriers / 2];
        std::array<float, kCarriers> weight{};
        for (std::size_t c = 0; c < kCarriers; ++c) {
            const std::size_t low = c < around ? 0 : c - around, high = std::min<std::size_t>(kCarriers, c + around + 1);
            float local = 0.F;
            for (std::size_t i = low; i < high; ++i) local += noise_of[i];
            local /= static_cast<float>(high - low);
            weight[c] = local + usual > 0.F ? 1.F / std::max(local, usual) : 1.F;
        }
        double total = 0.0;
        for (std::size_t c = 0; c < kCarriers; ++c) total += 2.0 * rows * weight[c] * level[c];
        const float scale = total > 0.0 ? static_cast<float>(32.0 * 2.0 * rows * kCarriers / total) : 0.F;
        soft.resize(rows * kSymbolBits);
        const auto quantise = [](float x) { return static_cast<std::int16_t>(std::clamp(x, -127.F, 127.F)); };
        for (std::size_t r = 0; r < rows; ++r)
            for (std::size_t n = 0; n < kCarriers; ++n) {
                const std::size_t c = order_[n];
                const Sample v = values[r * kCarriers + c] * (weight[c] * scale);
                soft[r * kSymbolBits + n] = quantise(v.real());
                soft[r * kSymbolBits + kCarriers + n] = quantise(v.imag());
            }
        return noise > 0.0 && signal > 0.0 ? 10.0 * std::log10(signal / noise) : 99.0;
    }

    std::array<std::size_t, kCarriers> order_{};
};

}  // namespace synwave::dab
