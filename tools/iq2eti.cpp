// =============================================================================
// SYNWAVE - tools/iq2eti.cpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// synwave-iq2eti: DAB demodulator of transmission modes I to IV, from a file of complex samples at 2.048 MS/s to ETI(NI). It only reads.

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#include "synwave/dab/receiver.hpp"

namespace {

using synwave::dab::Sample;

constexpr const char* kUsage =
    "usage: synwave-iq2eti INPUT OUTPUT [options]\n"
    "  INPUT   complex samples at 2048000 S/s: .cu8, .cs8, .cs16 or .cf32 (.raw and .iq are read as cu8), - for stdin\n"
    "  OUTPUT  ETI(NI) file, frames of 6144 bytes, - for stdout\n"
    "  --format cu8|cs8|cs16|cf32   when the name of the input does not say it\n"
    "  --mode 1|2|3|4               transmission mode (default 1)\n"
    "  --search KHZ                 largest frequency error looked for (default 200, at most 250)\n"
    "  --report-every N             also write the report every N transmission frames, for a live input\n"
    "  --memory X                   0 plain differential detection .. 0.9 long reference (default 0.25)\n"
    "  --subchannel ID:START:A|B:LEVEL:KBPS\n"
    "                               equal protection sub-channel given by hand, repeatable; the FIC is then not followed\n"
    "A report in JSON is written to stderr. Exit code 0 with frames written, 1 without, 2 on a wrong call.\n";

enum class Format { kCu8, kCs8, kCs16, kCf32 };

bool parse_format(const std::string& name, Format& out) {
    if (name == "cu8" || name == "raw" || name == "iq") out = Format::kCu8;
    else if (name == "cs8") out = Format::kCs8;
    else if (name == "cs16") out = Format::kCs16;
    else if (name == "cf32") out = Format::kCf32;
    else return false;
    return true;
}

// Little-endian values, as the recorders write them on the machines this runs on.
void convert(const std::uint8_t* raw, std::size_t count, Format format, std::vector<Sample>& out) {
    out.resize(count);
    for (std::size_t i = 0; i < count; ++i) {
        float re = 0.F, im = 0.F;
        if (format == Format::kCu8) {
            re = (static_cast<float>(raw[2 * i]) - 127.5F) / 128.F;
            im = (static_cast<float>(raw[2 * i + 1]) - 127.5F) / 128.F;
        } else if (format == Format::kCs8) {
            re = static_cast<float>(static_cast<std::int8_t>(raw[2 * i])) / 128.F;
            im = static_cast<float>(static_cast<std::int8_t>(raw[2 * i + 1])) / 128.F;
        } else if (format == Format::kCs16) {
            std::int16_t v[2];
            std::memcpy(v, raw + 4 * i, 4);
            re = static_cast<float>(v[0]) / 32768.F;
            im = static_cast<float>(v[1]) / 32768.F;
        } else {
            float v[2];
            std::memcpy(v, raw + 8 * i, 8);
            re = std::isfinite(v[0]) ? v[0] : 0.F;
            im = std::isfinite(v[1]) ? v[1] : 0.F;
        }
        out[i] = Sample(re, im);
    }
}

struct Closer {
    void operator()(std::FILE* f) const {
        if (f != nullptr && f != stdin && f != stdout) std::fclose(f);
    }
};
using File = std::unique_ptr<std::FILE, Closer>;

File open_file(const std::string& name, bool writing) {
    if (name == "-") {
        std::FILE* standard = writing ? stdout : stdin;
#ifdef _WIN32
        _setmode(_fileno(standard), _O_BINARY);
#endif
        return File(standard);
    }
#ifdef _WIN32
    std::FILE* f = nullptr;
    return File(fopen_s(&f, name.c_str(), writing ? "wb" : "rb") == 0 ? f : nullptr);
#else
    return File(std::fopen(name.c_str(), writing ? "wb" : "rb"));
#endif
}

bool parse_number(const std::string& text, double low, double high, double& out) {
    char* end = nullptr;
    out = std::strtod(text.c_str(), &end);
    return end != text.c_str() && *end == '\0' && out >= low && out <= high;
}

bool parse_subchannel(const std::string& text, synwave::dab::SubChannel& out) {
    std::vector<std::string> parts(1);
    for (char c : text) {
        if (c == ':') parts.emplace_back();
        else parts.back() += c;
    }
    double ident = 0, start = 0, level = 0, kbps = 0;
    if (parts.size() != 5 || (parts[2] != "A" && parts[2] != "B") || !parse_number(parts[0], 0, 63, ident) ||
        !parse_number(parts[1], 0, 863, start) || !parse_number(parts[3], 1, 4, level) || !parse_number(parts[4], 8, 1824, kbps))
        return false;
    const int option = parts[2] == "A" ? 0 : 1, step = option == 0 ? 8 : 32, rate = static_cast<int>(kbps);
    return rate % step == 0 && synwave::dab::equal_protection(static_cast<int>(ident), static_cast<int>(start), option,
                                                               static_cast<int>(level) - 1, rate / step, out);
}

}  // namespace

int main(int argc, char** argv) {
    std::vector<std::string> names;
    std::vector<synwave::dab::SubChannel> layout;
    std::string format_name;
    double search = 200, memory = 0.25, mode = 1, every = 0;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        const bool more = i + 1 < argc;
        if (arg == "--help" || arg == "-h") {
            std::fputs(kUsage, stdout);
            return 0;
        }
        bool ok = true;
        if (arg == "--format" && more) format_name = argv[++i];
        else if (arg == "--mode" && more) {
            ok = parse_number(argv[++i], 1, 4, mode) && mode == std::floor(mode);
        } else if (arg == "--report-every" && more) ok = parse_number(argv[++i], 1, 100000, every) && every == std::floor(every);
        else if (arg == "--search" && more) ok = parse_number(argv[++i], 0, 250, search);
        else if (arg == "--memory" && more) ok = parse_number(argv[++i], 0, 0.9, memory);
        else if (arg == "--subchannel" && more) {
            synwave::dab::SubChannel s;
            ok = parse_subchannel(argv[++i], s);
            if (ok) layout.push_back(std::move(s));
        } else if (arg.size() > 1 && arg[0] == '-') ok = false;
        else names.push_back(arg);
        if (!ok) {
            std::fprintf(stderr, "IQ2ETI=ERROR cannot use %s\n%s", arg.c_str(), kUsage);
            return 2;
        }
    }
    if (names.size() != 2) {
        std::fputs(kUsage, stderr);
        return 2;
    }
    if (format_name.empty()) {
        const std::size_t dot = names[0].rfind('.');
        if (dot != std::string::npos) format_name = names[0].substr(dot + 1);
    }
    Format format{};
    if (!parse_format(format_name, format)) {
        std::fputs("IQ2ETI=ERROR say the sample format with --format\n", stderr);
        return 2;
    }
    const File input = open_file(names[0], false);
    if (!input) {
        std::fputs("IQ2ETI=ERROR cannot open the input\n", stderr);
        return 2;
    }
    const File output = open_file(names[1], true);
    if (!output) {
        std::fputs("IQ2ETI=ERROR cannot open the output\n", stderr);
        return 2;
    }

    const auto print_report = [](const synwave::dab::Report& r) {
        std::fprintf(stderr,
                     "{\"eti_frames\": %lld, \"transmission_frames\": %lld, \"frames_lost\": %lld, \"acquisitions\": %lld, "
                     "\"fibs\": %lld, \"fib_crc_errors\": %lld, \"frequency_offset_hz\": %.1f, \"clock_offset_ppm\": %.1f, "
                     "\"mer_db\": %.2f}\n",
                     r.eti_frames, r.frames, r.lost, r.acquisitions, r.fibs, r.fib_errors, r.frequency_offset_hz,
                     r.clock_offset_ppm, r.mer_db);
        std::fflush(stderr);
    };
    // A pipe is flushed as it goes, so that the frames of a live input arrive without waiting.
    const bool live = names[1] == "-";
    bool write_failed = false;
    synwave::dab::Receiver receiver([&](const std::vector<std::uint8_t>& frame) {
        write_failed = write_failed || std::fwrite(frame.data(), 1, frame.size(), output.get()) != frame.size() ||
                       (live && std::fflush(output.get()) != 0);
    }, static_cast<int>(mode));
    receiver.search_hz = search * 1000.0;
    receiver.set_memory(memory);
    receiver.fixed_layout = std::move(layout);

    const std::size_t width = format == Format::kCf32 ? 8 : format == Format::kCs16 ? 4 : 2;
    std::vector<std::uint8_t> raw(65536 * width);
    std::vector<Sample> samples;
    std::size_t held = 0;
    long long reported = 0;
    for (;;) {
        const std::size_t got = std::fread(raw.data() + held, 1, raw.size() - held, input.get());
        held += got;
        const std::size_t whole = held / width;
        convert(raw.data(), whole, format, samples);
        receiver.push(samples.data(), samples.size());
        std::memmove(raw.data(), raw.data() + whole * width, held - whole * width);
        held -= whole * width;
        if (every > 0 && receiver.report().frames - reported >= static_cast<long long>(every)) {
            reported = receiver.report().frames;
            print_report(receiver.report());
        }
        if (got == 0 || write_failed) break;
    }
    receiver.finish();
    if (write_failed || std::fflush(output.get()) != 0) {
        std::fputs("IQ2ETI=ERROR cannot write the output\n", stderr);
        return 2;
    }

    const synwave::dab::Report r = receiver.report();
    print_report(r);
    return r.eti_frames > 0 ? 0 : 1;
}
