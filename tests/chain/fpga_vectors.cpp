// =============================================================================
// SYNWAVE - tests/chain/fpga_vectors.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// Puts the FIC and the sub-channels of an ETI(NI) file through the host model of the DAB chain of SYNWAVE-FPGA
// (tb/model/dab_chain_model.hpp of a checkout of that repository) and writes the samples as complex floats. SIMULATION.
//
//   fpga_vectors INPUT.eti OUTPUT.cf32        equal protection only, as the model

#include <array>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <vector>

#include "dab_chain_model.hpp"

int main(int argc, char** argv) {
    namespace fpga = synwave::fpga::dab;
    if (argc != 3) return 2;
    std::ifstream in(argv[1], std::ios::binary);
    const std::vector<std::uint8_t> eti((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    std::ofstream out(argv[2], std::ios::binary);
    fpga::Interleaver interleaver;
    const fpga::Ofdm ofdm;
    std::array<fpga::Cif, fpga::kCifsPerFrame> cifs;
    std::size_t filled = 0, written = 0;
    for (std::size_t at = 0; at + 6144 <= eti.size(); at += 6144) {
        const std::uint8_t* frame = &eti[at];
        const std::size_t streams = frame[5] & 0x7FU;
        if (filled == 0 && (frame[6] >> 5) % 4 != 0) continue;  // a transmission frame starts where the phase is 0 or 4
        std::size_t data = 8 + 4 * streams + 4;
        fpga::Cif& cif = cifs[filled];
        cif.fic.assign(frame + data, frame + data + 96);
        cif.streams.clear();
        data += 96;
        for (std::size_t s = 0; s < streams; ++s) {
            const std::uint8_t* word = frame + 8 + 4 * s;
            const unsigned sad = (word[0] & 0x03U) << 8 | word[1], tpl = word[2] >> 2;
            const std::size_t bytes = ((word[2] & 0x03U) << 8 | word[3]) * 8U;
            if ((tpl & 0x20U) == 0) {
                std::fputs("fpga_vectors: the model has no unequal protection\n", stderr);
                return 1;
            }
            const unsigned kind = (tpl & 0x1CU) == 0 ? fpga::kEepA : fpga::kEepB;
            const unsigned n = static_cast<unsigned>(bytes / 3 / (kind == fpga::kEepA ? 8 : 32));
            cif.streams.push_back(fpga::SubChannel{kind, tpl & 0x03U, n, sad, fpga::Bytes(frame + data, frame + data + bytes)});
            data += bytes;
        }
        if (++filled < fpga::kCifsPerFrame) continue;
        filled = 0;
        for (const fpga::Iq& sample : ofdm.modulate(fpga::frame_bits(cifs, interleaver))) {
            const float pair[2] = {static_cast<float>(sample.i) / 32768.0F, static_cast<float>(sample.q) / 32768.0F};
            out.write(reinterpret_cast<const char*>(pair), sizeof pair);
        }
        ++written;
    }
    return written > 0 && out ? 0 : 1;
}
