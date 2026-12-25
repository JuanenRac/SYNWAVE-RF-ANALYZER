// =============================================================================
// SYNWAVE - tests/test_iq2eti.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// The parts of the demodulator against facts of EN 300 401 and of ETS 300 799. The whole chain is in test_iq2eti.py.

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <vector>

#include "synwave/dab/receiver.hpp"

namespace dab = synwave::dab;

#define CHECK(condition)                                                        \
    do {                                                                        \
        if (!(condition)) {                                                     \
            std::fprintf(stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #condition); \
            std::exit(1);                                                       \
        }                                                                       \
    } while (false)

namespace {

void crc_and_dispersal() {
    const char* text = "123456789";
    CHECK(dab::crc16(reinterpret_cast<const std::uint8_t*>(text), std::strlen(text)) == 0xD64E);
    const std::vector<std::uint8_t> first = dab::dispersal(16);
    const std::vector<std::uint8_t> expected = {0, 0, 0, 0, 0, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 0};
    CHECK(first == expected);
}

void protection_tables() {
    CHECK(dab::fic_profile().coded_bits() == dab::mode_of(1).fic_bits);
    CHECK(dab::fic_profile().input_bits() == 768);
    for (int option = 0; option < 2; ++option)
        for (int level = 0; level < 4; ++level)
            for (int n = 1; n <= (option == 0 ? 12 : 6); ++n) {
                dab::SubChannel s;
                CHECK(dab::equal_protection(1, 0, option, level, n, s));
                CHECK(s.profile.coded_bits() == s.size_cu * dab::kCuBits);
                CHECK(static_cast<int>(s.kept.size()) == s.profile.coded_bits());
            }
    // Table 15 against the sizes of table 8: what is not sent is the padding, none, four or eight bits.
    for (int index = 0; index < 64; ++index) {
        dab::SubChannel s;
        CHECK(dab::unequal_protection(1, 0, index, s));
        CHECK(s.bytes == 3 * dab::kUep[index].bitrate);
        const int padding = s.size_cu * dab::kCuBits - s.profile.coded_bits();
        CHECK(padding == 0 || padding == 4 || padding == 8);
        CHECK(static_cast<int>(s.kept.size()) == s.profile.coded_bits());
    }
}

void modes() {
    for (const dab::Mode& mode : dab::kModes) {
        // Table 38: the frame lasts 96, 24, 24 and 48 ms; clause 5.1: its bits are the FIC and the CIFs.
        CHECK(mode.frame() == 49152 * mode.cifs);
        CHECK((mode.symbols - 1) * mode.symbol_bits() == mode.cifs * (mode.fic_bits + dab::kCifBits));
        CHECK(dab::fic_profile(mode).coded_bits() == mode.fic_bits);
        CHECK(dab::fic_profile(mode).input_bits() == 8 * mode.fic_bytes);
        const auto table = dab::frequency_interleaver(mode);
        CHECK(static_cast<int>(table.size()) == mode.carriers);
        CHECK(std::set<int>(table.begin(), table.end()).size() == table.size());
        for (int k : table) CHECK(k != 0 && 2 * std::abs(k) <= mode.carriers);
        CHECK(static_cast<int>(dab::phase_reference(mode).size()) == mode.carriers + 1);
    }
    // Tables 45 to 47: the first carriers.
    CHECK(dab::frequency_interleaver(dab::mode_of(2))[0] == -129 && dab::frequency_interleaver(dab::mode_of(2))[1] == -14);
    CHECK(dab::frequency_interleaver(dab::mode_of(3))[0] == -65 && dab::frequency_interleaver(dab::mode_of(3))[1] == -14);
    CHECK(dab::frequency_interleaver(dab::mode_of(4))[0] == -257 && dab::frequency_interleaver(dab::mode_of(4))[1] == -14);
    std::vector<std::uint8_t> frame;
    const std::vector<std::uint8_t> fic(128, 0xAA);
    CHECK(dab::write_eti(9, fic.data(), {}, frame, dab::mode_of(3)));
    CHECK(((frame[6] >> 3) & 3) == 3 && (((frame[6] & 7) << 8) | frame[7]) == 1 + 32);
    CHECK(dab::write_eti(9, fic.data(), {}, frame, dab::mode_of(4)));
    CHECK(((frame[6] >> 3) & 3) == 0 && (((frame[6] & 7) << 8) | frame[7]) == 1 + 24);
}

void interleaver_and_reference() {
    const auto table = dab::frequency_interleaver();
    CHECK(table[0] == -513 && table[1] == -14 && table[2] == 329 && table[3] == 692);  // table 25
    CHECK(table[1534] == 606 && table[1535] == 197);
    CHECK(std::set<int>(table.begin(), table.end()).size() == table.size());
}

void viterbi_corrects_errors() {
    // The mother code of clause 11.1, written here a second time and on its own.
    const dab::Profile profile = dab::fic_profile();
    const std::vector<std::uint32_t> kept = profile.kept();
    std::vector<std::uint8_t> data(96), mother;
    for (std::size_t i = 0; i < data.size(); ++i) data[i] = static_cast<std::uint8_t>(i * 37 + 11);
    const std::vector<std::uint8_t> scramble = dab::dispersal(768);
    unsigned reg = 0;
    for (std::size_t i = 0; i < 768 + 6; ++i) {
        const unsigned bit = i < 768 ? (((data[i / 8] >> (7 - i % 8)) & 1U) ^ scramble[i]) : 0U;
        reg = (reg >> 1) | (bit << 6);
        for (unsigned generator : {0133U, 0171U, 0145U, 0133U}) {
            unsigned v = reg & generator, parity = 0;
            for (; v != 0; v >>= 1) parity ^= v & 1U;
            mother.push_back(static_cast<std::uint8_t>(parity));
        }
    }
    std::vector<std::int16_t> soft(kept.size());
    for (std::size_t i = 0; i < kept.size(); ++i) soft[i] = mother[kept[i]] != 0 ? -40 : 40;
    for (std::size_t i = 7; i < soft.size(); i += 23) soft[i] = static_cast<std::int16_t>(-soft[i]);
    for (std::size_t i = 100; i < 108; ++i) soft[i] = 0;
    std::vector<std::uint8_t> out(96);
    dab::Viterbi viterbi;
    viterbi.decode(soft.data(), profile, kept, out.data());
    CHECK(out == data);
}

void eti_frame() {
    const std::vector<std::uint8_t> fic(96, 0xAA);
    std::vector<dab::EtiStream> streams = {{3, 12, 0x22, std::vector<std::uint8_t>(192, 0x11)}};
    std::vector<std::uint8_t> frame;
    CHECK(dab::write_eti(5 * 250 + 3, fic.data(), streams, frame));
    CHECK(frame.size() == dab::kEtiBytes);
    CHECK(frame[4] == 3 && frame[5] == 0x81 && (frame[6] >> 5) == (5 * 250 + 3) % 8);
    CHECK((((frame[6] & 7) << 8) | frame[7]) == 1 + 1 + (96 + 192) / 4);
    CHECK(dab::crc16(&frame[4], 4 + 4 + 2) == static_cast<std::uint16_t>(frame[14] << 8 | frame[15]));
    CHECK(dab::crc16(&frame[16], 288) == static_cast<std::uint16_t>(frame[304] << 8 | frame[305]));
    CHECK(frame.back() == 0x55);
    streams[0].data.assign(6040, 0);
    CHECK(!dab::write_eti(0, fic.data(), streams, frame));
}

void nothing_is_written_without_a_signal() {
    for (const dab::Mode& mode : dab::kModes) {
    int frames = 0;
    dab::Receiver receiver([&](const std::vector<std::uint8_t>&) { ++frames; }, mode.id);
    std::vector<dab::Sample> samples(static_cast<std::size_t>(3 * dab::mode_of(1).frame()));
    receiver.push(samples.data(), samples.size());  // silence
    unsigned state = 12345;
    for (dab::Sample& s : samples) {
        state = state * 1103515245U + 12345U;
        const float re = static_cast<float>((state >> 16) & 0xFF) - 127.5F;
        state = state * 1103515245U + 12345U;
        s = dab::Sample(re / 128.F, (static_cast<float>((state >> 16) & 0xFF) - 127.5F) / 128.F);
    }
    receiver.push(samples.data(), samples.size());  // noise
    receiver.finish();
    CHECK(frames == 0 && receiver.report().frames == 0);
    }
}

}  // namespace

int main() {
    crc_and_dispersal();
    protection_tables();
    modes();
    interleaver_and_reference();
    viterbi_corrects_errors();
    eti_frame();
    nothing_is_written_without_a_signal();
    std::puts("test_iq2eti: PASS");
    return 0;
}
