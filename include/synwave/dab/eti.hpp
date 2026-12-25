// =============================================================================
// SYNWAVE - include/synwave/dab/eti.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// Writes one ETI(NI) frame of 6144 bytes (ETSI ETS 300 799) for transmission modes I to IV.
#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

#include "synwave/dab/tables.hpp"

namespace synwave::dab {

constexpr std::size_t kEtiBytes = 6144;

struct EtiStream {
    int ident = 0, start_cu = 0;
    int tpl = 0;                      // protection field of the stream characterisation
    std::vector<std::uint8_t> data;   // one logical frame, a multiple of 8 bytes
};

// `cif` is the count of the common interleaved frame (0..4999) and `fic` holds mode.fic_bytes bytes. What is not broadcast
// is left empty: no signalling channel (MNSC) and no time stamp.
// Returns false when the streams do not fit in a frame.
inline bool write_eti(unsigned cif, const std::uint8_t* fic, const std::vector<EtiStream>& streams,
                      std::vector<std::uint8_t>& out, const Mode& mode = mode_of(1)) {
    const std::size_t fic_bytes = static_cast<std::size_t>(mode.fic_bytes);
    std::size_t length = fic_bytes;
    for (const EtiStream& s : streams) length += s.data.size();
    const std::size_t words = streams.size() + 1 + length / 4;
    if (streams.size() > 64 || 8 + 4 * streams.size() + 4 + length + 8 > kEtiBytes || words > 0x7FF) return false;
    const unsigned count = cif % 250;
    out.clear();
    const auto put = [&out](std::uint32_t value, int bytes) {
        for (int b = bytes - 1; b >= 0; --b) out.push_back(static_cast<std::uint8_t>(value >> (8 * b)));
    };
    const auto check = [&out, &put](std::size_t from) { put(crc16(out.data() + from, out.size() - from), 2); };
    put(0xFF, 1);                                        // ERR: no error
    put((cif & 1U) != 0 ? 0x073AB6 : 0xF8C549, 3);       // FSYNC alternates
    put(count, 1);                                       // FCT
    put(0x80U | static_cast<unsigned>(streams.size()), 1);  // FICF, NST
    put(((cif % 8) << 13) | (static_cast<unsigned>(mode.id % 4) << 11) | static_cast<unsigned>(words), 2);  // FP, MID, FL
    for (const EtiStream& s : streams)                   // STC: SCID, SAD, TPL, STL
        put((static_cast<std::uint32_t>(s.ident) << 26) | (static_cast<std::uint32_t>(s.start_cu) << 16) |
                (static_cast<std::uint32_t>(s.tpl) << 10) | static_cast<std::uint32_t>(s.data.size() / 8),
            4);
    put(0x0000, 2);                                      // MNSC: empty
    check(4);                                            // EOH CRC
    const std::size_t stream_start = out.size();
    out.insert(out.end(), fic, fic + fic_bytes);
    for (const EtiStream& s : streams) out.insert(out.end(), s.data.begin(), s.data.end());
    check(stream_start);                                 // EOF CRC
    put(0xFFFF, 2);                                      // RFU
    put(0xFFFFFFFF, 4);                                  // TIST: none
    out.resize(kEtiBytes, 0x55);
    return true;
}

}  // namespace synwave::dab
