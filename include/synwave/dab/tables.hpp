// =============================================================================
// SYNWAVE - include/synwave/dab/tables.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// Constants, tables and protection profiles of DAB transmission modes I to IV, from ETSI EN 300 401 (the clause is named at
// each one). Modes II, III and IV are those of version 1.4.1; later versions keep mode I only.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace synwave::dab {

constexpr int kSampleRate = 2'048'000;
// Clauses 5.1 and 13.
constexpr int kCuBits = 64;
constexpr int kCapacityUnits = 864;
constexpr int kCifBits = kCapacityUnits * kCuBits;

// Clause 14.2, table 38: durations in samples of 1/2048000 s; clause 5.1: how FIC and CIFs fill a transmission frame.
struct Mode {
    int id;          // 1 to 4
    int carriers;    // K
    int useful;      // TU
    int guard;       // TS - TU
    int null;        // TNULL
    int symbols;     // L, without the null symbol
    int cifs;        // CIFs of a transmission frame
    int fic_bits;    // coded FIC bits that go with one CIF
    int fic_bytes;   // FIB bytes that go with one CIF
    int symbol() const { return useful + guard; }
    int frame() const { return null + symbols * symbol(); }
    int symbol_bits() const { return 2 * carriers; }
    //: Samples the Fourier window starts before the end of the guard interval.
    int early() const { return guard * 40 / 504; }
};

inline constexpr Mode kModes[4] = {{1, 1536, 2048, 504, 2656, 76, 4, 2304, 96},
                                   {2, 384, 512, 126, 664, 76, 1, 2304, 96},
                                   {3, 192, 256, 63, 345, 153, 1, 3072, 128},
                                   {4, 768, 1024, 252, 1328, 76, 2, 2304, 96}};

// Any number that is not 1 to 4 gives mode I.
inline const Mode& mode_of(int id) { return kModes[id >= 1 && id <= 4 ? id - 1 : 0]; }

// The CRC of the FIBs and of ETI: x^16 + x^12 + x^5 + 1, preset to ones, inverted.
inline std::uint16_t crc16(const std::uint8_t* data, std::size_t size) {
    std::uint16_t value = 0xFFFF;
    for (std::size_t i = 0; i < size; ++i) {
        value = static_cast<std::uint16_t>(value ^ (data[i] << 8));
        for (int b = 0; b < 8; ++b) value = static_cast<std::uint16_t>((value & 0x8000) != 0 ? (value << 1) ^ 0x1021 : value << 1);
    }
    return static_cast<std::uint16_t>(value ^ 0xFFFF);
}

// Clause 10.1: x^9 + x^5 + 1, all stages one at the start.
inline std::vector<std::uint8_t> dispersal(std::size_t length) {
    std::vector<std::uint8_t> out(length);
    unsigned stages = 0x1FF;
    for (std::size_t i = 0; i < length; ++i) {
        const unsigned bit = ((stages >> 8) ^ (stages >> 4)) & 1U;
        stages = ((stages << 1) | bit) & 0x1FFU;
        out[i] = static_cast<std::uint8_t>(bit);
    }
    return out;
}

// A protection profile (clause 11): runs of 128-bit blocks of the mother codeword, each with its puncturing index.
struct Profile {
    std::array<int, 4> blocks{};
    std::array<int, 4> index{};
    int input_bits() const { return (blocks[0] + blocks[1] + blocks[2] + blocks[3]) * 32; }
    int coded_bits() const {
        int n = 12;  // the tail
        for (std::size_t i = 0; i < 4; ++i) n += blocks[i] * 4 * (8 + index[i]);
        return n;
    }
    // Positions of the mother codeword (four bits for each input bit, six tail bits included) that are sent.
    std::vector<std::uint32_t> kept() const {
        static constexpr unsigned order[8] = {0, 4, 2, 6, 1, 5, 3, 7};  // table 13 written as a rule
        std::vector<std::uint32_t> out;
        out.reserve(static_cast<std::size_t>(coded_bits()));
        std::uint32_t at = 0;
        for (std::size_t run = 0; run < 4; ++run) {
            unsigned count[8] = {1, 1, 1, 1, 1, 1, 1, 1};
            for (int s = 0; s < index[run]; ++s) ++count[order[s % 8]];
            for (int block = 0; block < blocks[run] * 4; ++block)
                for (unsigned group = 0; group < 8; ++group)
                    for (unsigned position = 0; position < 4; ++position, ++at)
                        if (position < count[group]) out.push_back(at);
        }
        for (int i = 0; i < 24; ++i, ++at)
            if (i % 4 < 2) out.push_back(at);
        return out;
    }
};

// Clause 11.2: 3 FIBs for each CIF in modes I, II and IV, 4 in mode III.
inline Profile fic_profile(const Mode& mode = mode_of(1)) {
    return Profile{{mode.id == 3 ? 29 : 21, 3, 0, 0}, {16, 15, 0, 0}};
}

// Clause 11.3.2, equal protection: option 0 is set A (n = kbit/s / 8), option 1 is set B (n = kbit/s / 32); level 0..3.
inline bool eep_profile(int option, int level, int n, Profile& out) {
    if (level < 0 || level > 3 || n < 1) return false;
    if (option == 0 && n <= 216) {
        if (level == 0) out = Profile{{6 * n - 3, 3, 0, 0}, {24, 23, 0, 0}};
        if (level == 1) out = n == 1 ? Profile{{5, 1, 0, 0}, {13, 12, 0, 0}} : Profile{{2 * n - 3, 4 * n + 3, 0, 0}, {14, 13, 0, 0}};
        if (level == 2) out = Profile{{6 * n - 3, 3, 0, 0}, {8, 7, 0, 0}};
        if (level == 3) out = Profile{{4 * n - 3, 2 * n + 3, 0, 0}, {3, 2, 0, 0}};
        return true;
    }
    if (option == 1 && n <= 57) {
        static constexpr int first[4] = {10, 6, 4, 2};
        out = Profile{{24 * n - 3, 3, 0, 0}, {first[level], first[level] - 1, 0, 0}};
        return true;
    }
    return false;
}

// Clause 11.3.1, unequal protection (table 8 for the size, table 15 for the profile), by the index of FIG 0/1.
struct UepEntry {
    int bitrate, level, size;
    std::array<int, 4> blocks, index;
};

inline constexpr UepEntry kUep[64] = {
    {32, 5, 16, {3, 4, 17, 0}, {5, 3, 2, 0}},
    {32, 4, 21, {3, 3, 18, 0}, {11, 6, 5, 0}},
    {32, 3, 24, {3, 4, 14, 3}, {15, 9, 6, 8}},
    {32, 2, 29, {3, 4, 14, 3}, {22, 13, 8, 13}},
    {32, 1, 35, {3, 5, 13, 3}, {24, 17, 12, 17}},
    {48, 5, 24, {4, 3, 26, 3}, {5, 4, 2, 3}},
    {48, 4, 29, {3, 4, 26, 3}, {9, 6, 4, 6}},
    {48, 3, 35, {3, 4, 26, 3}, {15, 10, 6, 9}},
    {48, 2, 42, {3, 4, 26, 3}, {24, 14, 8, 15}},
    {48, 1, 52, {3, 5, 25, 3}, {24, 18, 13, 18}},
    {56, 5, 29, {6, 10, 23, 3}, {5, 4, 2, 3}},
    {56, 4, 35, {6, 10, 23, 3}, {9, 6, 4, 5}},
    {56, 3, 42, {6, 12, 21, 3}, {16, 7, 6, 9}},
    {56, 2, 52, {6, 10, 23, 3}, {23, 13, 8, 13}},
    {64, 5, 32, {6, 9, 31, 2}, {5, 3, 2, 3}},
    {64, 4, 42, {6, 9, 33, 0}, {11, 6, 5, 0}},
    {64, 3, 48, {6, 12, 27, 3}, {16, 8, 6, 9}},
    {64, 2, 58, {6, 10, 29, 3}, {23, 13, 8, 13}},
    {64, 1, 70, {6, 11, 28, 3}, {24, 18, 12, 18}},
    {80, 5, 40, {6, 10, 41, 3}, {6, 3, 2, 3}},
    {80, 4, 52, {6, 10, 41, 3}, {11, 6, 5, 6}},
    {80, 3, 58, {6, 11, 40, 3}, {16, 8, 6, 7}},
    {80, 2, 70, {6, 10, 41, 3}, {23, 13, 8, 13}},
    {80, 1, 84, {6, 10, 41, 3}, {24, 17, 12, 18}},
    {96, 5, 48, {7, 9, 53, 3}, {5, 4, 2, 4}},
    {96, 4, 58, {7, 10, 52, 3}, {9, 6, 4, 6}},
    {96, 3, 70, {6, 12, 51, 3}, {16, 9, 6, 10}},
    {96, 2, 84, {6, 10, 53, 3}, {22, 12, 9, 12}},
    {96, 1, 104, {6, 13, 50, 3}, {24, 18, 13, 19}},
    {112, 5, 58, {14, 17, 50, 3}, {5, 4, 2, 5}},
    {112, 4, 70, {11, 21, 49, 3}, {9, 6, 4, 8}},
    {112, 3, 84, {11, 23, 47, 3}, {16, 8, 6, 9}},
    {112, 2, 104, {11, 21, 49, 3}, {23, 12, 9, 14}},
    {128, 5, 64, {12, 19, 62, 3}, {5, 3, 2, 4}},
    {128, 4, 84, {11, 21, 61, 3}, {11, 6, 5, 7}},
    {128, 3, 96, {11, 22, 60, 3}, {16, 9, 6, 10}},
    {128, 2, 116, {11, 21, 61, 3}, {22, 12, 9, 14}},
    {128, 1, 140, {11, 20, 62, 3}, {24, 17, 13, 19}},
    {160, 5, 80, {11, 19, 87, 3}, {5, 4, 2, 4}},
    {160, 4, 104, {11, 23, 83, 3}, {11, 6, 5, 9}},
    {160, 3, 116, {11, 24, 82, 3}, {16, 8, 6, 11}},
    {160, 2, 140, {11, 21, 85, 3}, {22, 11, 9, 13}},
    {160, 1, 168, {11, 22, 84, 3}, {24, 18, 12, 19}},
    {192, 5, 96, {11, 20, 110, 3}, {6, 4, 2, 5}},
    {192, 4, 116, {11, 22, 108, 3}, {10, 6, 4, 9}},
    {192, 3, 140, {11, 24, 106, 3}, {16, 10, 6, 11}},
    {192, 2, 168, {11, 20, 110, 3}, {22, 13, 9, 13}},
    {192, 1, 208, {11, 21, 109, 3}, {24, 20, 13, 24}},
    {224, 5, 116, {12, 22, 131, 3}, {8, 6, 2, 6}},
    {224, 4, 140, {12, 26, 127, 3}, {12, 8, 4, 11}},
    {224, 3, 168, {11, 20, 134, 3}, {16, 10, 7, 9}},
    {224, 2, 208, {11, 22, 132, 3}, {24, 16, 10, 15}},
    {224, 1, 232, {11, 24, 130, 3}, {24, 20, 12, 20}},
    {256, 5, 128, {11, 24, 154, 3}, {6, 5, 2, 5}},
    {256, 4, 168, {11, 24, 154, 3}, {12, 9, 5, 10}},
    {256, 3, 192, {11, 27, 151, 3}, {16, 10, 7, 10}},
    {256, 2, 232, {11, 22, 156, 3}, {24, 14, 10, 13}},
    {256, 1, 280, {11, 26, 152, 3}, {24, 19, 14, 18}},
    {320, 5, 160, {11, 26, 200, 3}, {8, 5, 2, 6}},
    {320, 4, 208, {11, 25, 201, 3}, {13, 9, 5, 10}},
    {320, 2, 280, {11, 26, 200, 3}, {24, 17, 9, 17}},
    {384, 5, 192, {11, 27, 247, 3}, {8, 6, 2, 7}},
    {384, 3, 280, {11, 24, 250, 3}, {16, 9, 7, 10}},
    {384, 1, 416, {12, 28, 245, 3}, {24, 20, 14, 23}},
};

// Clause 14.6: QPSK symbol n -> carrier k (-K/2..K/2 without 0).
inline std::vector<int> frequency_interleaver(const Mode& mode = mode_of(1)) {
    const int size = mode.useful;
    std::vector<int> out;
    out.reserve(static_cast<std::size_t>(mode.carriers));
    int value = 0;
    for (int i = 0; i < size; ++i) {
        if (value >= size / 8 && value <= size - size / 8 && value != size / 2) out.push_back(value - size / 2);
        value = (13 * value + size / 4 - 1) % size;
    }
    return out;
}

// Clause 14.3.2: phase of the phase reference symbol in quarters of a turn, for carrier k at index k + K/2 (k = 0 unused).
inline std::vector<int> phase_reference(const Mode& mode = mode_of(1)) {
    static constexpr int h[4][16] = {{0, 2, 0, 0, 0, 0, 1, 1, 2, 0, 0, 0, 2, 2, 1, 1},
                                     {0, 3, 2, 3, 0, 1, 3, 0, 2, 1, 2, 3, 2, 3, 3, 0},
                                     {0, 0, 0, 2, 0, 2, 1, 3, 2, 2, 0, 2, 2, 0, 1, 3},
                                     {0, 1, 2, 1, 0, 3, 3, 2, 2, 3, 2, 1, 2, 1, 3, 2}};
    // Tables 39 to 42: the row i and the number n of each group of 32 carriers, in rising k.
    static constexpr int i1[48] = {0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3,
                                   0, 3, 2, 1, 0, 3, 2, 1, 0, 3, 2, 1, 0, 3, 2, 1, 0, 3, 2, 1, 0, 3, 2, 1};
    static constexpr int n1[48] = {1, 2, 0, 1, 3, 2, 2, 3, 2, 1, 2, 3, 1, 2, 3, 3, 2, 2, 2, 1, 1, 3, 1, 2,
                                   3, 1, 1, 1, 2, 2, 1, 0, 2, 2, 3, 3, 0, 2, 1, 3, 3, 3, 3, 0, 3, 0, 1, 1};
    static constexpr int i2[12] = {0, 1, 2, 3, 0, 1, 2, 1, 0, 3, 2, 1};
    static constexpr int n2[12] = {2, 3, 2, 2, 1, 2, 0, 2, 2, 1, 0, 3};
    static constexpr int i3[6] = {0, 1, 2, 3, 2, 1};
    static constexpr int n3[6] = {2, 3, 0, 2, 2, 2};
    static constexpr int i4[24] = {0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3, 0, 3, 2, 1, 0, 3, 2, 1, 0, 3, 2, 1};
    static constexpr int n4[24] = {0, 1, 1, 2, 2, 2, 0, 3, 3, 1, 3, 2, 0, 1, 0, 2, 0, 1, 2, 2, 2, 1, 3, 0};
    const int* rows = mode.id == 2 ? i2 : mode.id == 3 ? i3 : mode.id == 4 ? i4 : i1;
    const int* numbers = mode.id == 2 ? n2 : mode.id == 3 ? n3 : mode.id == 4 ? n4 : n1;
    const int half = mode.carriers / 2, blocks = mode.carriers / 32;
    std::vector<int> out(static_cast<std::size_t>(mode.carriers + 1), 0);
    for (int block = 0; block < blocks; ++block) {
        const int first = block < blocks / 2 ? -half + 32 * block : 1 + 32 * (block - blocks / 2);
        for (int j = 0; j < 32; ++j)
            out[static_cast<std::size_t>(first + j + half)] = (h[rows[block]][j % 16] + numbers[block]) % 4;
    }
    return out;
}

}  // namespace synwave::dab
