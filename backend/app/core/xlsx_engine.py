"""Zero-dependency OpenXML (.xlsx) reader & writer using Python standard library only."""
from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
import math
import os
from pathlib import Path
import posixpath
import re
import tempfile
import unicodedata
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape, quoteattr
import zipfile

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_CELL_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_SHEET_BAD_CHARS_RE = re.compile(r"[:\\/?*\[\]]")
_FMT_STRIP_RE = re.compile(r'"[^"]*"|\\.|\[[^\]]*\]')
_EXCEL_EPOCH = datetime(1899, 12, 30)

_BUILTIN_DATE_FMT_IDS = {
    14, 15, 16, 17, 18, 19, 20, 21, 22,
    27, 28, 29, 30, 31, 32, 33, 34, 35, 36,
    45, 46, 47,
    50, 51, 52, 53, 54, 55, 56, 57, 58,
}


def _strip_illegal_xml(text: str) -> str:
    return _XML_ILLEGAL_RE.sub("", text)


def _sanitize_sheet_name(name: str, fallback: str = "Sheet1") -> str:
    cleaned = _SHEET_BAD_CHARS_RE.sub("_", str(name or "")).strip().strip("'")
    if not cleaned:
        return fallback
    return cleaned[:31]


def _col_to_index(col_letters: str) -> int:
    idx = 0
    for ch in col_letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _index_to_col(idx: int) -> str:
    n = idx + 1
    out: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def _resolve_zip_target(target: str) -> str:
    raw = str(target or "").replace("\\", "/").strip()
    if raw.startswith("/"):
        return posixpath.normpath(raw.lstrip("/"))
    if raw.startswith("xl/"):
        return posixpath.normpath(raw)
    return posixpath.normpath(posixpath.join("xl", raw))


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _is_date_format_code(code: str) -> bool:
    if not code:
        return False
    low = code.strip().lower()
    if low in ("general", "@"):
        return False
    cleaned = _FMT_STRIP_RE.sub("", low)
    return any(tok in cleaned for tok in ("yy", "yyyy", "dd", "hh", "ss", "m/d", "d/m", "m-d", "d-m", "h:m", "m:s")) or (
        "m" in cleaned and ("d" in cleaned or "y" in cleaned or "h" in cleaned or "s" in cleaned)
    )


def _format_excel_serial(serial: float) -> str | int | float:
    if not math.isfinite(serial) or serial < 0:
        return serial
    dt = _EXCEL_EPOCH + timedelta(days=serial)
    # Round floating-point microsecond drift gently so 23:59:59.999999 becomes next day 00:00:00.
    if dt.microsecond >= 500_000:
        dt = dt.replace(microsecond=0) + timedelta(seconds=1)
    else:
        dt = dt.replace(microsecond=0)
    if serial < 1.0:
        return dt.strftime("%H:%M:%S")
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _parse_workbook_sheets(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    rels_map: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in zf.namelist():
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        for el in rels_root:
            if _local_tag(el.tag) == "Relationship":
                rid = el.attrib.get("Id", "")
                target = el.attrib.get("Target", "")
                if rid and target:
                    rels_map[rid] = _resolve_zip_target(target)

    wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
    sheets: list[tuple[str, str]] = []
    for el in wb_root.iter():
        if _local_tag(el.tag) == "sheet":
            name = el.attrib.get("name", "")
            rid = el.attrib.get(f"{{{_REL_NS}}}id") or el.attrib.get("r:id") or ""
            target = rels_map.get(rid)
            if not target:
                sheet_id = el.attrib.get("sheetId", str(len(sheets) + 1))
                target = f"xl/worksheets/sheet{sheet_id}.xml"
            sheets.append((name, target))
    return sheets


def _parse_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    names = zf.namelist()
    sst_path = "xl/sharedStrings.xml"
    if sst_path not in names:
        return []
    root = ET.fromstring(zf.read(sst_path))
    out: list[str] = []
    for si in root:
        if _local_tag(si.tag) != "si":
            continue
        parts: list[str] = []
        for child in si:
            ctag = _local_tag(child.tag)
            if ctag == "t":
                parts.append(child.text or "")
            elif ctag == "r":
                for sub in child:
                    if _local_tag(sub.tag) == "t":
                        parts.append(sub.text or "")
        out.append("".join(parts))
    return out


def _parse_date_style_indices(zf: zipfile.ZipFile) -> set[int]:
    if "xl/styles.xml" not in zf.namelist():
        return set()
    root = ET.fromstring(zf.read("xl/styles.xml"))
    custom_fmts: dict[int, str] = {}
    date_xfs: set[int] = set()

    for el in root:
        tag = _local_tag(el.tag)
        if tag == "numFmts":
            for nf in el:
                if _local_tag(nf.tag) == "numFmt":
                    try:
                        fid = int(nf.attrib.get("numFmtId", "-1"))
                    except ValueError:
                        continue
                    custom_fmts[fid] = nf.attrib.get("formatCode", "")
        elif tag == "cellXfs":
            xf_idx = 0
            for xf in el:
                if _local_tag(xf.tag) != "xf":
                    continue
                try:
                    fid = int(xf.attrib.get("numFmtId", "0"))
                except ValueError:
                    fid = 0
                if fid in _BUILTIN_DATE_FMT_IDS or _is_date_format_code(custom_fmts.get(fid, "")):
                    date_xfs.add(xf_idx)
                xf_idx += 1
    return date_xfs


def _parse_cell_value(cell: ET.Element, shared_strings: list[str], date_styles: set[int]) -> Any:
    ctype = cell.attrib.get("t", "")
    style_raw = cell.attrib.get("s", "")
    style_idx = int(style_raw) if style_raw.isdigit() else -1

    if ctype == "inlineStr":
        parts: list[str] = []
        for child in cell:
            if _local_tag(child.tag) == "is":
                for sub in child.iter():
                    if _local_tag(sub.tag) == "t":
                        parts.append(sub.text or "")
        return "".join(parts)

    v_text: str | None = None
    for child in cell:
        if _local_tag(child.tag) == "v":
            v_text = child.text or ""
            break
    if v_text is None:
        return None

    if ctype == "s":
        try:
            sidx = int(v_text)
            return shared_strings[sidx] if 0 <= sidx < len(shared_strings) else ""
        except ValueError:
            return v_text
    if ctype in ("str", "e"):
        return v_text
    if ctype == "b":
        return v_text.strip() in ("1", "true", "TRUE")

    raw = v_text.strip()
    if raw == "":
        return None
    try:
        num = float(raw)
    except ValueError:
        return raw
    if not math.isfinite(num):
        return raw
    if style_idx in date_styles:
        return _format_excel_serial(num)
    if num.is_integer() and "." not in raw and "e" not in raw.lower():
        return int(num)
    if num.is_integer() and abs(num) < 1e15:
        return int(num)
    return num


def _read_sheet_rows(
    zf: zipfile.ZipFile,
    sheet_path: str,
    shared_strings: list[str],
    date_styles: set[int],
) -> list[list[Any]]:
    if sheet_path not in zf.namelist():
        raise FileNotFoundError(f"工作表 XML 不存在: {sheet_path}")
    root = ET.fromstring(zf.read(sheet_path))
    rows_by_idx: dict[int, dict[int, Any]] = {}
    max_col = -1
    max_row = -1
    next_row = 0

    for el in root.iter():
        if _local_tag(el.tag) != "row":
            continue
        r_attr = el.attrib.get("r", "")
        row_idx = (int(r_attr) - 1) if r_attr.isdigit() else next_row
        next_row = row_idx + 1
        row_cells = rows_by_idx.setdefault(row_idx, {})
        next_col = 0
        for c in el:
            if _local_tag(c.tag) != "c":
                continue
            ref = c.attrib.get("r", "")
            m = _CELL_REF_RE.match(ref)
            if m:
                col_idx = _col_to_index(m.group(1))
            else:
                col_idx = next_col
            next_col = col_idx + 1
            val = _parse_cell_value(c, shared_strings, date_styles)
            if val is not None:
                row_cells[col_idx] = val
                if col_idx > max_col:
                    max_col = col_idx
                if row_idx > max_row:
                    max_row = row_idx

    if max_row < 0 or max_col < 0:
        return []
    width = max_col + 1
    out: list[list[Any]] = []
    for r_idx in range(max_row + 1):
        cells = rows_by_idx.get(r_idx)
        if not cells:
            out.append([None] * width)
        else:
            out.append([cells.get(c_idx) for c_idx in range(width)])
    return out


def _read_all_sheets_raw(path: str) -> list[tuple[str, list[list[Any]]]]:
    with zipfile.ZipFile(path, "r") as zf:
        sheets = _parse_workbook_sheets(zf)
        sst = _parse_shared_strings(zf)
        date_styles = _parse_date_style_indices(zf)
        return [(name, _read_sheet_rows(zf, spath, sst, date_styles)) for name, spath in sheets]


def list_xlsx_sheets(path: str) -> list[str]:
    """Return ordered worksheet names from an `.xlsx` workbook."""
    abs_p = os.path.abspath(path)
    if not os.path.isfile(abs_p):
        raise FileNotFoundError(f"文件不存在: {abs_p}")
    with zipfile.ZipFile(abs_p, "r") as zf:
        return [name for name, _ in _parse_workbook_sheets(zf)]


def _row_is_empty(row: list[Any]) -> bool:
    return all(v is None or (isinstance(v, str) and v == "") for v in row)


def _dedup_headers(raw_header: list[Any]) -> list[str]:
    counts: dict[str, int] = {}
    headers: list[str] = []
    for i, val in enumerate(raw_header):
        base = str(val).strip() if val is not None else ""
        if not base:
            base = f"col_{i + 1}"
        if base in counts:
            counts[base] += 1
            headers.append(f"{base}_{counts[base]}")
        else:
            counts[base] = 1
            headers.append(base)
    return headers


def read_xlsx(
    path: str,
    *,
    sheet: str | int = 0,
    header_row: bool = True,
) -> list[dict[str, Any]] | list[list[Any]]:
    """Read an `.xlsx` worksheet into a list of dicts (header_row=True) or list of row lists."""
    abs_p = os.path.abspath(path)
    if not os.path.isfile(abs_p):
        raise FileNotFoundError(f"文件不存在: {abs_p}")
    with zipfile.ZipFile(abs_p, "r") as zf:
        sheets = _parse_workbook_sheets(zf)
        if not sheets:
            return []
        target_path: str | None = None
        if isinstance(sheet, int):
            if 0 <= sheet < len(sheets):
                target_path = sheets[sheet][1]
            else:
                raise ValueError(f"工作表索引超出范围: {sheet}（共 {len(sheets)} 张）")
        else:
            key = str(sheet or "").strip()
            if not key:
                target_path = sheets[0][1]
            else:
                for nm, sp in sheets:
                    if nm == key:
                        target_path = sp
                        break
                if target_path is None and key.isdigit():
                    idx = int(key)
                    if 0 <= idx < len(sheets):
                        target_path = sheets[idx][1]
            if target_path is None:
                avail = ", ".join(nm for nm, _ in sheets)
                raise ValueError(f"未找到工作表「{key}」，可用工作表: {avail}")

        sst = _parse_shared_strings(zf)
        date_styles = _parse_date_style_indices(zf)
        rows = _read_sheet_rows(zf, target_path, sst, date_styles)

    if not rows:
        return []
    if not header_row:
        return [r for r in rows if not _row_is_empty(r)]

    header_idx = -1
    for i, r in enumerate(rows):
        if not _row_is_empty(r):
            header_idx = i
            break
    if header_idx < 0:
        return []
    headers = _dedup_headers(rows[header_idx])
    records: list[dict[str, Any]] = []
    for r in rows[header_idx + 1:]:
        if _row_is_empty(r):
            continue
        padded = r + [None] * max(0, len(headers) - len(r))
        records.append({headers[i]: padded[i] for i in range(len(headers))})
    return records


def _normalize_write_data(data: Any) -> tuple[bool, list[str], list[list[Any]]]:
    """Return (is_dict_rows, dict_keys, raw_rows)."""
    if data is None:
        return False, [], []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, (list, tuple)):
        return False, [], [[data]]
    items = list(data)
    if not items:
        return False, [], []
    if all(isinstance(it, dict) for it in items):
        keys: list[str] = []
        for it in items:
            for k in it.keys():
                sk = str(k)
                if sk not in keys:
                    keys.append(sk)
        rows = [[it.get(k) for k in keys] for it in items]
        return True, keys, rows
    rows = [list(it) if isinstance(it, (list, tuple)) else [it] for it in items]
    return False, [], rows


def _build_sheet_xml(rows: list[list[Any]], intern_str: Any, *, table: bool = False) -> bytes:
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<worksheet xmlns="{_MAIN_NS}">',
    ]
    if table and rows:
        parts.append('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
                     'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>')
        for index, column in enumerate(zip(*rows[:200]), 1):
            width = max(sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(v)[:48])
                        for v in column)
            parts.append(f'<col min="{index}" max="{index}" width="{max(12, min(48, width + 5))}" customWidth="1"/>')
        parts.append("</cols>")
    parts.append("<sheetData>")
    for r_idx, row in enumerate(rows):
        r_num = r_idx + 1
        cell_xml: list[str] = []
        for c_idx, val in enumerate(row):
            if val is None:
                continue
            ref = f"{_index_to_col(c_idx)}{r_num}"
            if isinstance(val, bool):
                bval = "1" if val else "0"
                cell_xml.append(f'<c r="{ref}" t="b"><v>{bval}</v></c>')
            elif isinstance(val, (int, float)) and math.isfinite(val):
                cell_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                sval = _strip_illegal_xml(str(val))
                sid = intern_str(sval)
                style = ' s="1"' if table and r_idx == 0 else ''
                cell_xml.append(f'<c r="{ref}" t="s"{style}><v>{sid}</v></c>')
        if cell_xml:
            parts.append(f'<row r="{r_num}">{"".join(cell_xml)}</row>')
    parts.append("</sheetData>")
    if table and rows and rows[0]:
        parts.append(f'<autoFilter ref="A1:{_index_to_col(len(rows[0]) - 1)}{len(rows)}"/>')
    parts.append("</worksheet>")
    return "".join(parts).encode("utf-8")


def write_xlsx(
    path: str,
    data: Any,
    *,
    sheet_name: str = "Sheet1",
    append: bool = False,
) -> str:
    """Write rows (`list[dict]`, `list[list]`, or `dict`) to a native `.xlsx` workbook."""
    abs_p = os.path.abspath(path)
    Path(abs_p).parent.mkdir(parents=True, exist_ok=True)
    target_sheet = _sanitize_sheet_name(sheet_name, "Sheet1")
    is_dict, dict_keys, new_rows = _normalize_write_data(data)

    sheets: list[tuple[str, list[list[Any]]]]
    if append and os.path.isfile(abs_p):
        sheets = _read_all_sheets_raw(abs_p)
        matched_idx = next((i for i, (nm, _) in enumerate(sheets) if nm == target_sheet), -1)
        if matched_idx >= 0:
            existing_name, existing_rows = sheets[matched_idx]
            if is_dict and existing_rows:
                # Align incoming dicts to existing header row; append new columns on the right.
                header_idx = next((i for i, r in enumerate(existing_rows) if not _row_is_empty(r)), -1)
                if header_idx >= 0:
                    existing_headers = [str(v).strip() if v is not None else f"col_{i + 1}" for i, v in enumerate(existing_rows[header_idx])]
                    merged_headers = list(existing_headers)
                    for k in dict_keys:
                        if k not in merged_headers:
                            merged_headers.append(k)
                    extra = len(merged_headers) - len(existing_headers)
                    if extra > 0:
                        existing_rows[header_idx] = list(merged_headers)
                        for ri in range(len(existing_rows)):
                            if ri != header_idx and len(existing_rows[ri]) < len(merged_headers):
                                existing_rows[ri] = existing_rows[ri] + [None] * (len(merged_headers) - len(existing_rows[ri]))
                    key_pos = {k: i for i, k in enumerate(dict_keys)}
                    for r in new_rows:
                        aligned = [None] * len(merged_headers)
                        for col_i, hname in enumerate(merged_headers):
                            if hname in key_pos:
                                aligned[col_i] = r[key_pos[hname]]
                        existing_rows.append(aligned)
                    sheets[matched_idx] = (existing_name, existing_rows)
                else:
                    sheets[matched_idx] = (existing_name, [list(dict_keys)] + new_rows)
            elif is_dict:
                sheets[matched_idx] = (existing_name, [list(dict_keys)] + new_rows if dict_keys else [])
            else:
                sheets[matched_idx] = (existing_name, existing_rows + new_rows)
        else:
            combined = ([list(dict_keys)] + new_rows) if (is_dict and dict_keys) else new_rows
            sheets.append((target_sheet, combined))
    else:
        combined = ([list(dict_keys)] + new_rows) if (is_dict and dict_keys) else new_rows
        sheets = [(target_sheet, combined)]

    if not sheets:
        sheets = [(target_sheet, [])]

    fd, tmp_path = tempfile.mkstemp(prefix=".runfold-xlsx-", suffix=".xlsx", dir=str(Path(abs_p).parent))
    os.close(fd)
    try:
        _write_package(tmp_path, sheets)
        os.replace(tmp_path, abs_p)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return abs_p


def table_xlsx_bytes(sheet_name: str, rows: list[list[Any]]) -> bytes:
    """Build a downloadable workbook with a frozen header and filters."""
    output = BytesIO()
    _write_package(output, [(_sanitize_sheet_name(sheet_name), rows)], table=True)
    return output.getvalue()


def _write_package(output: str | BytesIO, sheets: list[tuple[str, list[list[Any]]]], *, table: bool = False) -> None:
    sst_list: list[str] = []
    sst_index: dict[str, int] = {}

    def _intern(s: str) -> int:
        idx = sst_index.get(s)
        if idx is None:
            idx = len(sst_list)
            sst_index[s] = idx
            sst_list.append(s)
        return idx

    sheet_xmls: list[bytes] = [_build_sheet_xml(rows, _intern, table=table) for _, rows in sheets]

    # Build OpenXML package parts
    ct_overrides = [
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
    ]
    wb_sheets_xml: list[str] = []
    wb_rels_xml: list[str] = []
    for i, (nm, _) in enumerate(sheets, start=1):
        ct_overrides.append(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        wb_sheets_xml.append(
            f'<sheet name={quoteattr(_strip_illegal_xml(nm))} sheetId="{i}" r:id="rId{i}"/>'
        )
        wb_rels_xml.append(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
        )
    styles_rid = len(sheets) + 1
    sst_rid = len(sheets) + 2
    wb_rels_xml.append(
        f'<Relationship Id="rId{styles_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    wb_rels_xml.append(
        f'<Relationship Id="rId{sst_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(ct_overrides)
        + "</Types>"
    ).encode("utf-8")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    ).encode("utf-8")

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}"><sheets>'
        + "".join(wb_sheets_xml)
        + "</sheets></workbook>"
    ).encode("utf-8")

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        + "".join(wb_rels_xml)
        + "</Relationships>"
    ).encode("utf-8")

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<styleSheet xmlns="{_MAIN_NS}">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF1E4292"/><name val="Calibri"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE9F1FF"/><bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>'
        "</styleSheet>"
    ).encode("utf-8")

    si_xml: list[str] = []
    for s in sst_list:
        esc = xml_escape(s)
        if s != s.strip() or "\n" in s or "\r" in s or "\t" in s:
            si_xml.append(f'<si><t xml:space="preserve">{esc}</t></si>')
        else:
            si_xml.append(f"<si><t>{esc}</t></si>")
    shared_strings_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="{_MAIN_NS}" count="{len(sst_list)}" uniqueCount="{len(sst_list)}">'
        + "".join(si_xml)
        + "</sst>"
    ).encode("utf-8")

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/sharedStrings.xml", shared_strings_xml)
        for i, sxml in enumerate(sheet_xmls, start=1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", sxml)
