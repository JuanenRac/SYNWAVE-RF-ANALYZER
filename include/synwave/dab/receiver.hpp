// =============================================================================
// SYNWAVE - include/synwave/dab/receiver.hpp
// Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
// GPL-3.0-or-later - see LICENSE
// =============================================================================
// From complex samples at 2.048 MS/s to ETI(NI), transmission modes I to IV: acquisition and tracking, FIC, time de-interleaving
// (EN 300 401 clause 12) and the sub-channels the FIC describes (clause 6.2). Samples are pushed as they come.
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <vector>

#include "synwave/dab/eti.hpp"
#include "synwave/dab/ofdm.hpp"
#include "synwave/dab/tables.hpp"
#include "synwave/dab/viterbi.hpp"

namespace synwave::dab {

struct SubChannel {
    int ident = 0, start_cu = 0, size_cu = 0, bytes = 0, tpl = 0;
    Profile profile;
    std::vector<std::uint32_t> kept;
    long long seen = 0;  // CIF of the last FIG that described it
    std::uint32_t entry = 0;  // the bytes of that description
};

// A sub-channel of the long form (equal protection). option 0 is set A, 1 is set B; level 0..3; n as in eep_profile.
inline bool equal_protection(int ident, int start, int option, int level, int n, SubChannel& out) {
    static constexpr int units[2][4] = {{12, 8, 6, 4}, {27, 21, 18, 15}};
    Profile profile;
    if (!eep_profile(option, level, n, profile)) return false;
    out = SubChannel{ident, start, n * units[option][level], profile.input_bits() / 8, 0x20 | (option << 2) | level,
                     profile, profile.kept(), 0};
    return ident >= 0 && ident < 64 && start >= 0 && start + out.size_cu <= kCapacityUnits;
}

// A sub-channel of the short form (unequal protection), by the table index of FIG 0/1.
inline bool unequal_protection(int ident, int start, int index, SubChannel& out) {
    if (index < 0 || index >= 64) return false;
    const UepEntry& e = kUep[index];
    const Profile profile{e.blocks, e.index};
    out = SubChannel{ident, start, e.size, profile.input_bits() / 8, 0x10 | (e.level - 1), profile, profile.kept(), 0};
    return ident >= 0 && ident < 64 && start >= 0 && start + out.size_cu <= kCapacityUnits;
}

// What the receiver needs of the FIC: where each sub-channel is (FIG 0/1) and the CIF count (FIG 0/0).
class Layout {
public:
    std::map<int, SubChannel> sub_channels;

    // `cif` numbers the CIF that carried these FIBs, counted from the start of the reception.
    void feed(const std::uint8_t* fib, long long cif) {
        int at = 0;
        while (at < 30 && fib[at] != 0xFF) {
            const int type = fib[at] >> 5, length = fib[at] & 0x1F;
            if (length == 0 || at + 1 + length > 30) return;
            const std::uint8_t* data = fib + at + 1;
            at += 1 + length;
            // Type 0 of this ensemble and of the current configuration only.
            if (type != 0 || (data[0] & 0xC0) != 0) continue;
            if ((data[0] & 0x1F) == 0 && length >= 5) {
                count_offset = ((data[3] & 0x1F) * 250 + data[4] - cif % 5000 + 5000) % 5000;
                have_count = true;
            }
            if ((data[0] & 0x1F) == 1) organisation(data + 1, length - 1, cif);
        }
    }

    // Sub-channels not described for this many CIFs have left the multiplex.
    void forget(long long cif) {
        std::erase_if(sub_channels, [cif](const auto& item) { return cif - item.second.seen > 250; });
    }

    bool have_count = false;
    long long count_offset = 0;  // CIF count of the multiplex minus the CIF number of the receiver, modulo 5000

private:
    void organisation(const std::uint8_t* data, int size, long long cif) {
        int at = 0;
        while (at + 3 <= size) {
            const int ident = data[at] >> 2, start = (data[at] & 0x03) << 8 | data[at + 1];
            SubChannel found;
            bool ok = false;
            // The same description comes again several times a second: it is built once.
            const int size_of_entry = (data[at + 2] & 0x80) == 0 ? 3 : 4;
            if (at + size_of_entry > size) return;
            const std::uint32_t entry = static_cast<std::uint32_t>(data[at] << 16 | data[at + 1] << 8 | data[at + 2]) << 8 |
                                        (size_of_entry == 4 ? data[at + 3] : 0U);
            const auto known = sub_channels.find(ident);
            if (known != sub_channels.end() && known->second.entry == entry) {
                known->second.seen = cif;
                at += size_of_entry;
                continue;
            }
            if ((data[at + 2] & 0x80) == 0) {
                if ((data[at + 2] & 0x40) == 0) ok = unequal_protection(ident, start, data[at + 2] & 0x3F, found);
                at += 3;
            } else {
                const int option = (data[at + 2] >> 4) & 0x07, level = (data[at + 2] >> 2) & 0x03;
                const int units = (data[at + 2] & 0x03) << 8 | data[at + 3];
                static constexpr int step[2][4] = {{12, 8, 6, 4}, {27, 21, 18, 15}};
                if (option < 2 && units % step[option][level] == 0)
                    ok = equal_protection(ident, start, option, level, units / step[option][level], found);
                at += 4;
            }
            if (!ok) continue;
            found.seen = cif;
            found.entry = entry;
            sub_channels[ident] = std::move(found);
        }
    }
};

struct Report {
    bool locked = false;
    long long frames = 0;         // transmission frames demodulated
    long long eti_frames = 0;     // ETI frames written
    long long lost = 0;           // transmission frames where the phase reference was not found
    long long acquisitions = 0;
    long long fibs = 0, fib_errors = 0;
    double frequency_offset_hz = 0.0, clock_offset_ppm = 0.0, mer_db = 0.0;
};

class Receiver {
public:
    using Sink = std::function<void(const std::vector<std::uint8_t>&)>;

    //: Largest frequency error looked for when acquiring, in hertz.
    double search_hz = 200000.0;
    //: Sub-channels given by hand, for a signal whose FIC does not describe them; when empty the FIC is followed.
    std::vector<SubChannel> fixed_layout;

    explicit Receiver(Sink sink, int mode = 1)
        : mode_(mode_of(mode)),
          sink_(std::move(sink)),
          fft_(static_cast<std::size_t>(mode_.useful)),
          reference_(mode_),
          demodulator_(mode_),
          buffer_(static_cast<std::size_t>(mode_.symbol())),
          fic_kept_(fic_profile(mode_).kept()) {
        for (auto& fic : fics_) fic.resize(static_cast<std::size_t>(mode_.fic_bytes));
    }

    void set_memory(double memory) { demodulator_.memory = memory; }

    void push(const Sample* samples, std::size_t count) {
        buffer_.insert(buffer_.end(), samples, samples + count);
        process(false);
    }

    // At the end of the input: what is left is worked through.
    void finish() {
        buffer_.insert(buffer_.end(), static_cast<std::size_t>(mode_.symbol()), Sample{});
        process(true);
    }

    Report report() const {
        Report out = report_;
        out.locked = locked_;
        out.frequency_offset_hz = offset_ * kSampleRate / mode_.useful;
        out.clock_offset_ppm = drift_ / mode_.frame() * 1e6;
        out.mer_db = report_.frames > 0 ? mer_sum_ / static_cast<double>(report_.frames) : 0.0;
        return out;
    }

private:
    void drop(std::size_t count) {
        count = std::min(count, buffer_.size());
        buffer_.erase(buffer_.begin(), buffer_.begin() + static_cast<std::ptrdiff_t>(count));
        absolute_ += static_cast<long long>(count);
    }

    std::size_t frame_size() const { return static_cast<std::size_t>(mode_.frame()); }
    std::size_t symbol_size() const { return static_cast<std::size_t>(mode_.symbol()); }

    void process(bool ending) {
        // Acquisition looks at more than one frame; tracking needs the frame and a margin around it.
        for (;;) {
            if (!locked_) {
                const std::size_t wanted = 2 * frame_size() + 2 * symbol_size();
                if (buffer_.size() < wanted && !(ending && buffer_.size() >= frame_size() + symbol_size())) return;
                if (!acquire()) drop(frame_size());
                continue;
            }
            if (buffer_.size() < start_ + frame_size() + symbol_size()) return;
            track();
        }
    }

    bool acquire() {
        // The end of a null symbol: the place where a stretch of its length is weakest against the stretch after it. A
        // lead of noise or silence before the first frame is weak too, but not against what follows it.
        const std::size_t length = frame_size(), lead = symbol_size(), silent = static_cast<std::size_t>(mode_.null);
        const std::size_t last = std::min<std::size_t>(buffer_.size() - length, length + lead);
        std::vector<double> sum(last + 2 * silent + 1, 0.0);
        for (std::size_t i = 0; i + 1 < sum.size(); ++i) sum[i + 1] = sum[i] + std::norm(buffer_[i]);
        const double floor = 0.01 * sum.back() / static_cast<double>(sum.size());
        if (!(floor > 0.0)) return false;
        const auto rise = [&](std::size_t first) {
            const double inside = sum[first + silent] - sum[first], after = sum[first + 2 * silent] - sum[first + silent];
            return after / (inside + floor * static_cast<double>(silent));
        };
        double best = 0.0;
        std::size_t where = 0;
        for (std::size_t first = lead; first <= last; ++first)
            if (rise(first) > best) best = rise(first), where = first;
        // The search can hold two null symbols, a frame apart: the earlier one is taken when it is about as good.
        if (where >= length) {
            const std::size_t middle = where - length;
            std::size_t earlier = 0;
            double found = 0.0;
            for (std::size_t first = std::max<std::size_t>(lead, middle > 64 ? middle - 64 : 0); first <= middle + 64; ++first)
                if (rise(first) > found) found = rise(first), earlier = first;
            if (found > 0.7 * best) where = earlier;
        }
        if (best < 1.25) return false;

        std::vector<Sample> work(static_cast<std::size_t>(mode_.useful));
        const double fine = fine_offset(&buffer_[where], mode_);
        const auto window = [&](long long start) {
            const std::size_t at = static_cast<std::size_t>(start) + first_window();
            derotate(&buffer_[at], work.size(), fine, mode_.useful, absolute_ + static_cast<long long>(at), work.data());
            fft_.forward(work.data());
        };
        long long start = static_cast<long long>(where);
        window(start);
        // The search stays where the carriers of the reference do not wrap around the transform.
        const int largest = static_cast<int>(std::lround(search_hz * mode_.useful / kSampleRate));
        const int whole = reference_.whole_offset(work.data(), std::clamp(largest, 0, (mode_.useful - mode_.carriers) / 2 - 1));
        // The place found is measured again until it stays: a window that only half covered the phase reference gives an
        // answer that the next one does not confirm.
        bool settled = false;
        for (int attempt = 0; attempt < 4 && !settled; ++attempt) {
            const Timing timing = reference_.timing(work.data(), whole, fft_);
            if (timing.peak_db < kPresent) return false;
            settled = std::abs(timing.offset) <= 4;
            start += timing.offset;
            if (start < 0 || static_cast<std::size_t>(start) + length > buffer_.size()) return false;
            window(start);
        }
        if (!settled) return false;
        offset_ = whole + fine;
        drift_ = 0.0;
        misses_ = 0;
        locked_ = true;
        ++report_.acquisitions;
        start_ = static_cast<std::size_t>(start);
        filled_ = 0;
        return true;
    }

    // Where the Fourier window of the phase reference symbol begins, from the start of a frame.
    std::size_t first_window() const { return static_cast<std::size_t>(mode_.null + mode_.guard - mode_.early()); }

    void track() {
        // What is left of the frequency error, then where the frame begins.
        std::vector<Sample> frame(static_cast<std::size_t>(mode_.frame() + mode_.guard));
        const auto corrected = [&] {
            derotate(&buffer_[start_], frame_size(), offset_, mode_.useful, absolute_ + static_cast<long long>(start_),
                     frame.data());
        };
        corrected();
        const double residual = fine_offset(frame.data(), mode_);
        offset_ += residual;
        corrected();
        std::vector<Sample> work(frame.begin() + static_cast<std::ptrdiff_t>(first_window()),
                                 frame.begin() + static_cast<std::ptrdiff_t>(first_window()) + mode_.useful);
        fft_.forward(work.data());
        const Timing timing = reference_.timing(work.data(), 0, fft_);
        const bool found = timing.peak_db >= kPresent && std::abs(timing.offset) < mode_.guard;
        int moved = 0;
        if (found) {
            misses_ = 0;
            moved = timing.offset;
            if (static_cast<long long>(start_) + moved < 0) moved = 0;
            drift_ += moved * (report_.frames > 1 ? 0.25 : 1.0);
            if (moved != 0) {
                start_ = static_cast<std::size_t>(static_cast<long long>(start_) + moved);
                corrected();
            }
        } else {
            offset_ -= residual;
            ++report_.lost;
            if (++misses_ > 5) {
                locked_ = false;
                drop(start_ > symbol_size() ? start_ - symbol_size() : 0);
                return;
            }
        }
        std::vector<std::int16_t> soft;
        const double mer = demodulator_.demodulate(frame.data(), fft_, soft);
        if (found) mer_sum_ += mer, ++report_.frames;
        else std::fill(soft.begin(), soft.end(), std::int16_t{0});
        decode(soft);
        // Keep a symbol before the next frame, in case it begins earlier than expected.
        const long long next = static_cast<long long>(start_) + mode_.frame() + static_cast<long long>(std::lround(drift_));
        const std::size_t keep = static_cast<std::size_t>(std::max<long long>(next - mode_.symbol(), 0));
        drop(keep);
        start_ = static_cast<std::size_t>(next) - keep;
    }

    void decode(const std::vector<std::int16_t>& soft) {
        const std::size_t fic_bits = static_cast<std::size_t>(mode_.fic_bits);
        const Profile fic = fic_profile(mode_);
        for (int c = 0; c < mode_.cifs; ++c) {
            const long long number = cif_++;
            const std::size_t slot = static_cast<std::size_t>(number % 16);
            std::vector<std::uint8_t>& bytes = fics_[slot];
            viterbi_.decode(&soft[static_cast<std::size_t>(c) * fic_bits], fic, fic_kept_, bytes.data());
            for (int fib = 0; fib < mode_.fic_bytes / 32; ++fib) {
                const std::uint8_t* data = &bytes[static_cast<std::size_t>(32 * fib)];
                ++report_.fibs;
                if (crc16(data, 30) != static_cast<std::uint16_t>(data[30] << 8 | data[31])) ++report_.fib_errors;
                else layout_.feed(data, number);
            }
            const std::int16_t* cif = &soft[static_cast<std::size_t>(mode_.cifs) * fic_bits + static_cast<std::size_t>(c) * kCifBits];
            history_[slot].assign(cif, cif + kCifBits);
            if (++filled_ >= 16) emit(number - 15);
        }
        layout_.forget(cif_);
    }

    //: Table 21: how many CIFs later than the first each bit of a codeword is sent, by its position modulo 16.
    static constexpr int kDelay[16] = {0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15};

    // The logical frame that began with CIF `number` is complete once the fifteen that follow are in.
    void emit(long long number) {
        std::vector<const SubChannel*> wanted;
        if (fixed_layout.empty())
            for (const auto& item : layout_.sub_channels) wanted.push_back(&item.second);
        else
            for (const SubChannel& s : fixed_layout) wanted.push_back(&s);
        std::sort(wanted.begin(), wanted.end(), [](const auto* a, const auto* b) { return a->start_cu < b->start_cu; });

        std::vector<EtiStream> streams;
        std::vector<std::int16_t> coded;
        for (const SubChannel* s : wanted) {
            coded.resize(s->kept.size());
            const std::size_t base = static_cast<std::size_t>(s->start_cu) * kCuBits;
            for (std::size_t i = 0; i < coded.size(); ++i)
                coded[i] = history_[static_cast<std::size_t>((number + kDelay[i % 16]) % 16)][base + i];
            EtiStream stream{s->ident, s->start_cu, s->tpl, std::vector<std::uint8_t>(static_cast<std::size_t>(s->bytes))};
            viterbi_.decode(coded.data(), s->profile, s->kept, stream.data.data());
            streams.push_back(std::move(stream));
        }
        const long long offset = layout_.have_count ? layout_.count_offset : 0;
        std::vector<std::uint8_t> out;
        if (write_eti(static_cast<unsigned>((number + offset) % 5000), fics_[static_cast<std::size_t>(number % 16)].data(),
                      streams, out, mode_)) {
            ++report_.eti_frames;
            sink_(out);
        }
    }

    //: Least height of the phase reference over its correlation for a frame to be there.
    static constexpr double kPresent = 13.0;

    Mode mode_;
    Sink sink_;
    Fft fft_;
    PhaseReference reference_;
    Demodulator demodulator_;
    Viterbi viterbi_;
    Layout layout_;
    Report report_;
    std::vector<Sample> buffer_;  // begins with a symbol of silence, so that a frame at the very start can be placed
    long long absolute_ = 0;
    std::size_t start_ = 0;
    bool locked_ = false;
    int misses_ = 0;
    double offset_ = 0.0, drift_ = 0.0, mer_sum_ = 0.0;
    long long cif_ = 0;
    int filled_ = 0;  // CIFs since the last acquisition
    std::array<std::vector<std::uint8_t>, 16> fics_{};
    std::array<std::vector<std::int16_t>, 16> history_{};
    const std::vector<std::uint32_t> fic_kept_;
};

}  // namespace synwave::dab
