# =============================================================================
# SYNWAVE - python/synwave_analyzer/reports.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""CSV and PDF of a campaign run and of the comparison of two, with the standard library only.

The CSV has fixed English column names; the PDF is in one of eight languages (report_texts.json). Japanese and Chinese use
the standard CID fonts of the PDF readers, which are not embedded.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from .logbook import _cell

LANGUAGES = ("en", "es", "de", "fr", "it", "ja", "zh", "pt")
RUN_COLUMNS = ("frequency_hz", "label", "power_dbfs", "power_dbm", "snr_db", "occupied_bandwidth_hz", "peak_deviation_hz",
               "pilot_deviation_hz", "mpx_power_dbr", "rds_pi", "rds_ps", "mer_db", "fm_mask_passed", "overload", "blocks", "error")
_CID = {"ja": ("HeiseiKakuGo-W5", "UniJIS-UCS2-H", "Japan1"), "zh": ("STSong-Light", "UniGB-UCS2-H", "GB1")}
#: A4 landscape, in points.
_WIDTH, _HEIGHT, _MARGIN, _LINE = 842, 595, 30, 13
_ROWS_PER_PAGE = 34


def texts(language: str) -> dict:
    every = json.loads(Path(__file__).with_name("report_texts.json").read_text(encoding="utf-8"))
    return every[language if language in LANGUAGES else "en"]


def _csv(header: list[str], rows: list[list]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows([[_cell(v) for v in row] for row in rows])
    return out.getvalue()


def run_csv(run: dict) -> str:
    head = ["run", "started_utc", "origin", "simulated", "calibration_profile", *RUN_COLUMNS]
    common = [run.get(k) for k in ("id", "started_utc", "origin", "simulated", "calibration_profile")]
    return _csv(head, [[*common, *(point.get(k) for k in RUN_COLUMNS)] for point in run["points"]])


def compare_csv(document: dict) -> str:
    keys = [k for k in next(iter(document["points"]), {"delta": {}})["delta"]]
    head = ["frequency_hz", "label", "state", "simulated_before", "simulated_after"]
    for key in keys:
        head += [f"{key}_before", f"{key}_after", f"{key}_delta"]
    rows = []
    for point in document["points"]:
        row = [point["frequency_hz"], point["label"], point["state"], document["before"]["simulated"], document["after"]["simulated"]]
        for key in keys:
            row += [(point["before"] or {}).get(key), (point["after"] or {}).get(key), point["delta"][key]]
        rows.append(row)
    return _csv(head, rows)


def _show(value: object, digits: int = 1, scale: float = 1.0) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value * scale:.{digits}f}"
    return str(value)


class _Pdf:
    """Pages of text cells at fixed places: enough for a table."""

    def __init__(self, language: str) -> None:
        self.cid = _CID.get(language)
        self.pages: list[list[str]] = []

    def page(self) -> None:
        self.pages.append([])

    def text(self, x: float, y: float, value: str, size: float = 9) -> None:
        if self.cid:
            encoded = "<" + "".join(c if ord(c) <= 0xFFFF else "?" for c in value).encode("utf-16-be", "replace").hex() + ">"
        else:
            raw = value.encode("cp1252", "replace").decode("latin-1")
            raw = raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            encoded = "(" + "".join(c if " " <= c else " " for c in raw) + ")"
        self.pages[-1].append(f"BT /F1 {size:g} Tf {x:g} {y:g} Td {encoded} Tj ET")

    def rule(self, y: float) -> None:
        self.pages[-1].append(f"0.5 w {_MARGIN} {y:g} m {_WIDTH - _MARGIN} {y:g} l S")

    def bytes(self) -> bytes:
        count = len(self.pages)
        if self.cid:
            name, encoding, ordering = self.cid
            fonts = [
                f"<< /Type /Font /Subtype /Type0 /BaseFont /{name} /Encoding /{encoding} /DescendantFonts [4 0 R] >>",
                f"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /{name} /CIDSystemInfo << /Registry (Adobe) "
                f"/Ordering ({ordering}) /Supplement 2 >> /DW 1000 /W [1 95 500] /FontDescriptor 5 0 R >>",
                f"<< /Type /FontDescriptor /FontName /{name} /Flags 6 /FontBBox [-100 -200 1000 900] /ItalicAngle 0 "
                "/Ascent 880 /Descent -120 /CapHeight 700 /StemV 90 >>",
            ]
        else:
            fonts = ["<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>", "null", "null"]
        kids = " ".join(f"{6 + 2 * i} 0 R" for i in range(count))
        objects = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {count} >>", *fonts]
        for i, commands in enumerate(self.pages):
            stream = "\n".join(commands).encode("latin-1")
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_WIDTH} {_HEIGHT}] /Resources << /Font << /F1 3 0 R >> >> "
                           f"/Contents {7 + 2 * i} 0 R >>")
            objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        out = bytearray(b"%PDF-1.5\n")
        places = []
        for number, body in enumerate(objects, 1):
            places.append(len(out))
            out += b"%d 0 obj\n" % number + (body if isinstance(body, bytes) else body.encode("latin-1")) + b"\nendobj\n"
        start = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
        out += b"".join(b"%010d 00000 n \n" % place for place in places)
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
        return bytes(out)


def _table(pdf: _Pdf, head: list[str], columns: list[tuple[str, float]], rows: list[list[str]], foot: str) -> None:
    pages = [rows[i : i + _ROWS_PER_PAGE] for i in range(0, len(rows), _ROWS_PER_PAGE)] or [[]]
    for number, part in enumerate(pages, 1):
        pdf.page()
        y = _HEIGHT - _MARGIN - 8
        for index, line in enumerate(head):
            pdf.text(_MARGIN, y, line, 14 if index == 0 else 9)
            y -= 18 if index == 0 else _LINE
        y -= 4
        x = _MARGIN
        for title, width in columns:
            pdf.text(x, y, title, 8)
            x += width
        pdf.rule(y - 3)
        y -= _LINE
        for row in part:
            x = _MARGIN
            for value, (_, width) in zip(row, columns, strict=True):
                pdf.text(x, y, value[: max(3, int(width / 4.6))], 8)
                x += width
            y -= _LINE - 1
        pdf.text(_MARGIN, 18, f"{foot}   {number}/{len(pages)}", 8)


def _verdict(value: object, words: dict) -> str:
    return "-" if value is None else words["pass"] if value else words["fail"]


def run_pdf(run: dict, language: str = "en") -> bytes:
    words = texts(language)
    unit = words["calibrated"].format(profile=run["calibration_profile"]) if run.get("calibrated") else words["relative"]
    head = [words["title"], f"{words['campaign']}: {run['campaign']}    {words['date']}: {run.get('started_utc')}    "
            f"{words['origin']}: {run.get('origin') or '-'}", unit, words["receive_only"]]
    if run.get("simulated"):
        head.insert(1, words["simulated"])
    columns = [("MHz", 54), (words["label"], 110), ("dBFS", 46), ("dBm", 46), ("S/N dB", 44), ("BW kHz", 48),
               (words["deviation"], 62), ("MPX dBr", 52), ("RDS", 62), ("MER dB", 46), (words["mask"], 62), (words["note"], 150)]
    rows = [[_show(p["frequency_hz"], 3, 1e-6), p.get("label") or "-", _show(p.get("power_dbfs")), _show(p.get("power_dbm")),
             _show(p.get("snr_db")), _show(p.get("occupied_bandwidth_hz"), 0, 1e-3), _show(p.get("peak_deviation_hz"), 1, 1e-3),
             _show(p.get("mpx_power_dbr")), _show(p.get("rds_ps")), _show(p.get("mer_db")), _verdict(p.get("fm_mask_passed"), words),
             p.get("error") or (words["overload"] if p.get("overload") else "-")] for p in run["points"]]
    pdf = _Pdf(language)
    _table(pdf, head, columns, rows, run["id"])
    return pdf.bytes()


def compare_pdf(document: dict, language: str = "en") -> bytes:
    words = texts(language)
    before, after = document["before"], document["after"]
    head = [words["comparison"], f"A: {before['id']}    {before['started_utc']}", f"B: {after['id']}    {after['started_utc']}"]
    if before.get("simulated") or after.get("simulated"):
        head.insert(1, words["simulated"])
    if not document["levels_comparable"]:
        head.append(words["not_comparable"].format(reasons=", ".join(document["differences"])))
    columns = [("MHz", 54), (words["label"], 120), (words["state"], 90), ("dBFS A", 50), ("dBFS B", 50), ("B-A dB", 50),
               ("B-A dBm", 52), ("B-A S/N", 52), (words["deviation"] + " B-A", 80), ("B-A MPX", 52), ("RDS A/B", 120)]
    rows = []
    for p in document["points"]:
        a, b, delta = p["before"] or {}, p["after"] or {}, p["delta"]
        rows.append([_show(p["frequency_hz"], 3, 1e-6), p["label"] or "-", words["state_" + p["state"]], _show(a.get("power_dbfs")),
                     _show(b.get("power_dbfs")), _show(delta.get("power_dbfs")), _show(delta.get("power_dbm")),
                     _show(delta.get("snr_db")), _show(delta.get("peak_deviation_hz"), 1, 1e-3), _show(delta.get("mpx_power_dbr")),
                     f"{a.get('rds_ps') or '-'} / {b.get('rds_ps') or '-'}"])
    pdf = _Pdf(language)
    _table(pdf, head, columns, rows, f"{before['id']} / {after['id']}")
    return pdf.bytes()
