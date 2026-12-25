# =============================================================================
# SYNWAVE - python/synwave_analyzer/dab/fic.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""What the FIBs received say about the multiplex (EN 300 401 clauses 5.2, 6 and 8).

The names are those of the DAB telemetry of SYNWAVE-CORE; what a receiver cannot know from the FIC is null.
"""
from __future__ import annotations

from .eti import crc16
from .tables import CAPACITY_UNITS, UEP_TABLE, eep_bitrate_kbps

FIB_BYTES = 32
_CODECS = {0: "DAB_MP2", 63: "DAB_PLUS"}  # audio service component types of ETSI TS 101 756, table 2a


def _text(raw: bytes, charset: int) -> str:
    raw = raw.rstrip(b"\x00")
    if charset == 15:
        return raw.decode("utf-8", "replace").rstrip()
    # EBU Latin agrees with ASCII on the characters in common use; any other code is shown as a replacement mark.
    return "".join(chr(b) if 0x20 <= b <= 0x7E else "�" for b in raw).rstrip()


class Multiplex:
    def __init__(self, mode: int = 1) -> None:
        self.mode = mode
        self.fibs = 0
        self.crc_errors = 0
        self.eid: int | None = None
        self.ecc: int | None = None
        self.label: tuple[str, str] | None = None
        self.subchannels: dict[int, dict] = {}
        self.services: dict[int, dict] = {}

    def feed(self, fib: bytes) -> None:
        self.fibs += 1
        if len(fib) != FIB_BYTES or crc16(fib[:30]) != int.from_bytes(fib[30:], "big"):
            self.crc_errors += 1
            return
        at = 0
        while at < 30 and fib[at] != 0xFF:
            kind, length = fib[at] >> 5, fib[at] & 0x1F
            if length == 0 or at + 1 + length > 30:
                return
            data = fib[at + 1:at + 1 + length]
            at += 1 + length
            try:
                if kind == 0 and not data[0] & 0x40:  # FIGs about other ensembles are left aside
                    self._information(data[0] & 0x1F, bool(data[0] & 0x20), data[1:])
                elif kind == 1:
                    self._label(data[0] & 0x07, data[0] >> 4, data[1:])
            except IndexError:
                pass  # a FIG cut short says nothing

    def _service(self, sid: int) -> dict:
        return self.services.setdefault(sid, {})

    def _information(self, extension: int, long_sid: bool, body: bytes) -> None:
        sid_size = 4 if long_sid else 2
        at = 0
        if extension == 0:
            self.eid = body[0] << 8 | body[1]
        elif extension == 1:
            while at < len(body):
                ident, start = body[at] >> 2, (body[at] & 0x03) << 8 | body[at + 1]
                first = body[at + 2]
                if first & 0x80:
                    option, level = (first >> 4) & 0x07, ((first >> 2) & 0x03) + 1
                    size = (first & 0x03) << 8 | body[at + 3]
                    self.subchannels[ident] = {
                        "id": ident, "start_cu": start, "size_cu": size,
                        "bitrate_kbps": eep_bitrate_kbps(size, option, level),
                        "protection": {"profile": {0: "EEP_A", 1: "EEP_B"}.get(option), "level": level}}
                    at += 4
                else:  # short form, unequal error protection; with the table switch set the index is of a table not defined
                    bitrate, level, size = (None, None, None) if first & 0x40 else UEP_TABLE[first & 0x3F]
                    self.subchannels[ident] = {
                        "id": ident, "start_cu": start, "size_cu": size, "bitrate_kbps": bitrate,
                        "protection": {"profile": "UEP", "level": level}}
                    at += 3
        elif extension == 2:
            while at < len(body):
                sid = int.from_bytes(body[at:at + sid_size], "big")
                count = body[at + sid_size] & 0x0F
                at += sid_size + 1
                kind, codec, used = "DATA", None, []
                for _ in range(count):
                    first, second = body[at], body[at + 1]
                    at += 2
                    transport = first >> 6
                    if transport in (0, 1):
                        used.append(second >> 2)
                        if transport == 0 and (kind == "DATA" or second & 0x02):
                            kind, codec = "AUDIO", _CODECS.get(first & 0x3F)
                self._service(sid).update(kind=kind, codec=codec, subchannel_ids=used)
        elif extension == 5:
            while at < len(body):
                if body[at] & 0x80:
                    at += 3
                    continue
                for service in self.services.values():
                    if body[at] & 0x3F in service.get("subchannel_ids", ()):
                        service["language"] = body[at + 1]
                at += 2
        elif extension == 9:
            self.ecc = body[1]
        elif extension == 17:
            while at < len(body):
                self._service(body[at] << 8 | body[at + 1])["programme_type"] = body[at + 3] & 0x1F
                at += 4

    def _label(self, extension: int, charset: int, body: bytes) -> None:
        size = {0: 2, 1: 2, 5: 4}.get(extension)
        if size is None or len(body) != size + 18:
            return
        label = _text(body[size:size + 16], charset)
        flags = body[size + 16] << 8 | body[size + 17]
        short = "".join(c for i, c in enumerate(label.ljust(16)) if flags & (0x8000 >> i)).rstrip()
        ident = int.from_bytes(body[:size], "big")
        if extension == 0:
            self.label = (label, short)
        else:
            self._service(ident).update(label=label, short_label=short)

    def document(self) -> dict:
        channels = [self.subchannels[i] for i in sorted(self.subchannels)]
        used = None
        if channels and all(c["size_cu"] is not None for c in channels):
            used = sum(c["size_cu"] for c in channels)
        services = [{
            "sid": f"{sid:04X}",
            "label": s.get("label"),
            "short_label": s.get("short_label"),
            "kind": s.get("kind"),
            "codec": s.get("codec"),
            "subchannel_ids": s.get("subchannel_ids", []),
            "programme_type": s.get("programme_type"),
            "language": s.get("language"),
            "audio": None,
            "dls": None,
            "slideshow": None,
        } for sid, s in sorted(self.services.items())]
        ensemble = None
        if self.eid is not None:
            ensemble = {
                "eid": f"{self.eid:04X}",
                "ecc": None if self.ecc is None else f"{self.ecc:02X}",
                "label": None if self.label is None else self.label[0],
                "short_label": None if self.label is None else self.label[1],
                "mode": self.mode,
            }
        return {
            "ensemble": ensemble,
            "capacity": {"total_cu": CAPACITY_UNITS, "used_cu": used},
            "subchannels": channels,
            "services": services,
            "fic": {"fibs": self.fibs, "crc_errors": self.crc_errors},
        }
