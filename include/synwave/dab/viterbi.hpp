// =============================================================================
// SYNWAVE - include/synwave/dab/viterbi.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// Soft-decision Viterbi decoder of the convolutional code of EN 300 401 clause 11.1 (constraint length 7, rate 1/4,
// octal 133, 171, 145, 133), depuncturing and removal of the energy dispersal. The inner loops are plain 16-bit
// arithmetic on arrays, so that the compiler turns them into vector instructions.
#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "synwave/dab/tables.hpp"

namespace synwave::dab {

class Viterbi {
public:
    // `soft` holds one value for each sent bit, positive when a 0 is more likely, within -127..127. `out` receives the
    // data bytes of the codeword, first bit first, with the dispersal removed.
    void decode(const std::int16_t* soft, const Profile& profile, const std::vector<std::uint32_t>& kept, std::uint8_t* out) {
        const std::size_t data = static_cast<std::size_t>(profile.input_bits());
        const std::size_t steps = data + 6;
        mother_.assign(4 * steps, 0);
        for (std::size_t i = 0; i < kept.size(); ++i) mother_[kept[i]] = soft[i];
        decisions_.resize(64 * steps);

        std::array<std::int16_t, 64> metric{}, next{};
        metric.fill(-10000);
        metric[0] = 0;  // the coder starts in state zero
        std::array<std::int16_t, 32> even{}, odd{}, branch{};
        std::array<std::int16_t, 64> chosen{};
        for (std::size_t t = 0; t < steps; ++t) {
            const std::int16_t a = static_cast<std::int16_t>(mother_[4 * t] + mother_[4 * t + 3]);
            const std::int16_t b = mother_[4 * t + 1];
            const std::int16_t c = mother_[4 * t + 2];
            // Three plain loops in place of one, so that the compiler can use vector instructions for each.
            const std::int16_t first = metric[0];
            for (std::size_t i = 0; i < 32; ++i) {
                even[i] = static_cast<std::int16_t>(metric[2 * i] - first);
                odd[i] = static_cast<std::int16_t>(metric[2 * i + 1] - first);
                branch[i] = static_cast<std::int16_t>(signs_.a[i] * a + signs_.b[i] * b + signs_.c[i] * c);
            }
            for (std::size_t i = 0; i < 32; ++i) {
                const std::int16_t p = static_cast<std::int16_t>(even[i] + branch[i]), q = static_cast<std::int16_t>(odd[i] - branch[i]);
                const std::int16_t r = static_cast<std::int16_t>(even[i] - branch[i]), s = static_cast<std::int16_t>(odd[i] + branch[i]);
                next[i] = std::max(p, q);
                next[i + 32] = std::max(r, s);
                chosen[i] = static_cast<std::int16_t>(q > p);
                chosen[i + 32] = static_cast<std::int16_t>(s > r);
            }
            std::uint8_t* kept_choice = &decisions_[64 * t];
            for (std::size_t i = 0; i < 64; ++i) kept_choice[i] = static_cast<std::uint8_t>(chosen[i]);
            metric = next;
        }

        bits_.resize(steps);
        unsigned state = 0;  // and it ends there
        for (std::size_t t = steps; t-- > 0;) {
            bits_[t] = static_cast<std::uint8_t>(state >> 5);
            state = ((state & 31U) << 1) | decisions_[64 * t + state];
        }
        if (dispersal_.size() < data) dispersal_ = dispersal(std::max<std::size_t>(data, kCifBits));
        for (std::size_t byte = 0; byte < data / 8; ++byte) {
            unsigned value = 0;
            for (std::size_t k = 0; k < 8; ++k) value = (value << 1) | (bits_[8 * byte + k] ^ dispersal_[8 * byte + k]);
            out[byte] = static_cast<std::uint8_t>(value);
        }
    }

private:
    // Branch metric of the move from the even old state 2i with input 0: +1 for a sent 0, -1 for a sent 1. Flipping the
    // input or the oldest state bit flips all four output bits, so one value serves the whole butterfly.
    struct Signs {
        std::array<std::int16_t, 32> a{}, b{}, c{};
        Signs() {
            for (unsigned i = 0; i < 32; ++i) {
                const unsigned reg = 2 * i;
                const auto sign = [reg](unsigned generator) {
                    unsigned v = reg & generator, parity = 0;
                    for (; v != 0; v >>= 1) parity ^= v & 1U;
                    return static_cast<std::int16_t>(parity != 0 ? -1 : 1);
                };
                a[i] = sign(0133);
                b[i] = sign(0171);
                c[i] = sign(0145);
            }
        }
    };

    Signs signs_;
    std::vector<std::int16_t> mother_;
    std::vector<std::uint8_t> decisions_, bits_, dispersal_;
};

}  // namespace synwave::dab
