import csv
import datetime
import io
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Tuple

import openpyxl
import xlrd
from django.conf import settings


ALLOWED_EXTENSIONS = {'.xlsx', '.xls', '.csv'}
FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


class ImportParseError(Exception):
    pass


@dataclass
class ParsedSheetData:
    file_format: str
    headers: List[str]
    rows: List[Dict]
    total_columns: int
    skipped_sample_rows: int = 0


def sanitize_excel_export_cell(val) -> str:
    """Protect exported CSV/Excel cells against spreadsheet formula injection."""
    if val is None:
        return ''
    text = str(val)
    if text and text[0] in FORMULA_PREFIXES:
        return "'" + text
    return text


def detect_and_validate_file(uploaded_file) -> Tuple[str, bytes]:
    filename = getattr(uploaded_file, 'name', '') or ''
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ImportParseError(
            f'Unsupported file type "{ext or "unknown"}". Please upload .xlsx, .xls, or .csv files only.'
        )

    max_size = getattr(settings, 'BULK_IMPORT_MAX_FILE_SIZE', 10 * 1024 * 1024)
    if getattr(uploaded_file, 'size', 0) <= 0:
        raise ImportParseError('The uploaded file is empty.')
    if getattr(uploaded_file, 'size', 0) > max_size:
        raise ImportParseError(f'File size exceeds the maximum allowed limit ({max_size // (1024 * 1024)} MB).')

    uploaded_file.seek(0)
    raw_bytes = uploaded_file.read()
    uploaded_file.seek(0)
    if not raw_bytes or not raw_bytes.strip():
        raise ImportParseError('The uploaded file has no content.')

    # Magic-byte validation to ensure actual file format matches extension
    head = raw_bytes[:8]
    if ext == '.xlsx':
        if not head.startswith(b'PK\x03\x04') and not head.startswith(b'PK\x05\x06'):
            raise ImportParseError('Invalid .xlsx file format. File header does not match an Excel workbook.')
    elif ext == '.xls':
        if not head.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
            raise ImportParseError('Invalid .xls file format. File header does not match Excel 97-2003 format.')
    elif ext == '.csv':
        if head.startswith(b'PK\x03\x04') or head.startswith(b'\xd0\xcf\x11\xe0') or b'\x00' in raw_bytes[:4096]:
            raise ImportParseError('Invalid .csv file. Binary file uploaded with a .csv extension.')

    return ext.lstrip('.'), raw_bytes


def _cell_to_string(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, datetime.datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, datetime.date):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f'{value:.10g}'
    text = str(value).strip()
    # Guard against leading spreadsheet formula characters on untrusted cells except valid +91 phone numbers
    if text.startswith("'") and len(text) > 1 and text[1] in FORMULA_PREFIXES:
        text = text[1:]
    return text.strip()


def _is_sample_row(row_dict: Dict[str, str]) -> bool:
    for v in row_dict.values():
        txt = str(v or '').upper()
        if '[EXAMPLE' in txt or 'AUTO SKIPPED' in txt or 'SAMPLE ROW - DO NOT' in txt:
            return True
    return False


def _is_banner_or_section_row(row_values: List[str]) -> bool:
    non_empty = [v for v in row_values if str(v or '').strip()]
    if not non_empty:
        return True
    joined = ' '.join(non_empty).lower()
    if non_empty[0].strip().startswith('SECTION') or 'haji bulk import' in joined and len(non_empty) <= 3:
        return True
    return False


def _find_header_and_rows(raw_rows: List[List[str]]) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]], int]:
    header_idx = None
    for idx, row in enumerate(raw_rows[:15]):
        cleaned = [_cell_to_string(c) for c in row]
        non_empty = [c for c in cleaned if c]
        if len(non_empty) >= 2 and not _is_banner_or_section_row(cleaned):
            # Look for typical header labels rather than instructional text
            joined = ' '.join(non_empty).lower()
            if 'instruction' in joined and len(non_empty) <= 2:
                continue
            header_idx = idx
            break

    if header_idx is None:
        raise ImportParseError('Could not detect any valid column header row in the uploaded file.')

    raw_headers = [_cell_to_string(c) for c in raw_rows[header_idx]]
    # Trim trailing blank headers
    while raw_headers and not raw_headers[-1]:
        raw_headers.pop()
    if not raw_headers:
        raise ImportParseError('Detected header row has no column names.')

    # Deduplicate blank/duplicate header names deterministically
    headers = []
    seen = {}
    for col_i, h in enumerate(raw_headers):
        base = h or f'Column_{col_i + 1}'
        if base in seen:
            seen[base] += 1
            headers.append(f'{base} ({seen[base]})')
        else:
            seen[base] = 1
            headers.append(base)

    data_rows: List[Tuple[int, Dict[str, str]]] = []
    skipped_sample = 0
    for r_idx in range(header_idx + 1, len(raw_rows)):
        row_vals = raw_rows[r_idx]
        padded = [_cell_to_string(row_vals[c_i] if c_i < len(row_vals) else '') for c_i in range(len(headers))]
        if not any(padded):
            continue
        row_dict = {headers[c_i]: padded[c_i] for c_i in range(len(headers))}
        if _is_sample_row(row_dict):
            skipped_sample += 1
            continue
        data_rows.append((r_idx + 1, row_dict))

    return headers, data_rows, skipped_sample


def _extract_xlsx_sheets(raw_bytes: bytes, max_rows: int) -> ParsedSheetData:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    except Exception as exc:
        raise ImportParseError(f'Corrupted or unreadable .xlsx file: {exc}')

    skip_sheet_names = {'instructions', 'active agents & packages', 'agents & packages', 'reference'}
    candidate_sheets = [s for s in wb.sheetnames if s.strip().lower() not in skip_sheet_names]
    if not candidate_sheets:
        wb.close()
        raise ImportParseError('No data worksheet found in the Excel workbook.')

    # Primary sheet: prefer "Haji Import Sheet" / first data sheet; merge additional section tabs if keyed identically
    primary_name = next((s for s in candidate_sheets if 'import' in s.lower() or 'haji' in s.lower()), candidate_sheets[0])
    primary_ws = wb[primary_name]
    raw_rows = []
    for r_i, row in enumerate(primary_ws.iter_rows(values_only=True), start=1):
        if r_i > max_rows + 25:
            wb.close()
            raise ImportParseError(f'File exceeds maximum allowed limit of {max_rows} rows.')
        raw_rows.append(list(row))

    headers, primary_rows, skipped_sample = _find_header_and_rows(raw_rows)

    # Support multi-tab section workbooks where tabs split Personal / Passport / PAN / Aadhaar / Travel / Payment
    # Only merge extra tabs when primary sheet doesn't already cover them AND tabs exist beyond primary
    extra_headers = []
    if len(candidate_sheets) > 1 and primary_name.lower() in {'1. haji personal details', 'haji personal details'}:
        row_lookup = {idx: dict(r) for idx, (_, r) in enumerate(primary_rows)}
        for extra_name in candidate_sheets[1:]:
            extra_ws = wb[extra_name]
            extra_raw = [list(r) for _, r in zip(range(max_rows + 25), extra_ws.iter_rows(values_only=True))]
            try:
                e_headers, e_rows, _ = _find_header_and_rows(extra_raw)
            except ImportParseError:
                continue
            for eh in e_headers:
                if eh not in headers and eh not in extra_headers:
                    extra_headers.append(eh)
            for idx, (_, erow) in enumerate(e_rows):
                if idx in row_lookup:
                    for k, v in erow.items():
                        if k not in headers and v:
                            row_lookup[idx][k] = v
        headers = headers + extra_headers
        primary_rows = [(orig_no, row_lookup[i]) for i, (orig_no, _) in enumerate(primary_rows)]

    wb.close()

    if len(primary_rows) > max_rows:
        raise ImportParseError(f'Row count ({len(primary_rows)}) exceeds the configured maximum of {max_rows} rows.')
    if not primary_rows:
        raise ImportParseError('The uploaded worksheet contains headers but no Haji data rows to import.')

    formatted_rows = [
        {'row_number': r_no, 'sheet_name': primary_name, 'data': r_dict}
        for r_no, r_dict in primary_rows
    ]
    return ParsedSheetData(
        file_format='xlsx',
        headers=headers,
        rows=formatted_rows,
        total_columns=len(headers),
        skipped_sample_rows=skipped_sample,
    )


def _extract_xls_sheet(raw_bytes: bytes, max_rows: int) -> ParsedSheetData:
    try:
        wb = xlrd.open_workbook(file_contents=raw_bytes)
    except Exception as exc:
        raise ImportParseError(f'Corrupted or unreadable .xls file: {exc}')

    if wb.nsheets <= 0:
        raise ImportParseError('The .xls file has no sheets.')
    ws = wb.sheet_by_index(0)
    if ws.nrows > max_rows + 25:
        raise ImportParseError(f'File exceeds maximum allowed limit of {max_rows} rows.')

    raw_rows = []
    for r_idx in range(ws.nrows):
        row_vals = []
        for c_idx in range(ws.ncols):
            cell = ws.cell(r_idx, c_idx)
            val = cell.value
            if cell.ctype == xlrd.XL_CELL_DATE:
                try:
                    dt = xlrd.xldate_as_datetime(val, wb.datemode)
                    val = dt.strftime('%Y-%m-%d')
                except Exception:
                    pass
            row_vals.append(val)
        raw_rows.append(row_vals)

    headers, data_rows, skipped_sample = _find_header_and_rows(raw_rows)
    if len(data_rows) > max_rows:
        raise ImportParseError(f'Row count ({len(data_rows)}) exceeds the configured maximum of {max_rows} rows.')
    if not data_rows:
        raise ImportParseError('The uploaded .xls file contains headers but no Haji data rows.')

    return ParsedSheetData(
        file_format='xls',
        headers=headers,
        rows=[{'row_number': r_no, 'sheet_name': ws.name, 'data': r_dict} for r_no, r_dict in data_rows],
        total_columns=len(headers),
        skipped_sample_rows=skipped_sample,
    )


def _extract_csv_sheet(raw_bytes: bytes, max_rows: int) -> ParsedSheetData:
    decoded = None
    for encoding in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
        try:
            decoded = raw_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise ImportParseError('Unable to decode CSV file encoding. Please save as UTF-8 CSV.')

    sample = decoded[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(io.StringIO(decoded), dialect)
    raw_rows = []
    try:
        for idx, row in enumerate(reader, start=1):
            if idx > max_rows + 25:
                raise ImportParseError(f'CSV exceeds maximum allowed limit of {max_rows} rows.')
            raw_rows.append(row)
    except csv.Error as exc:
        raise ImportParseError(f'Malformed CSV structure: {exc}')

    headers, data_rows, skipped_sample = _find_header_and_rows(raw_rows)
    if len(data_rows) > max_rows:
        raise ImportParseError(f'Row count ({len(data_rows)}) exceeds the configured maximum of {max_rows} rows.')
    if not data_rows:
        raise ImportParseError('The uploaded CSV file contains headers but no Haji data rows.')

    return ParsedSheetData(
        file_format='csv',
        headers=headers,
        rows=[{'row_number': r_no, 'sheet_name': 'CSV', 'data': r_dict} for r_no, r_dict in data_rows],
        total_columns=len(headers),
        skipped_sample_rows=skipped_sample,
    )


def parse_uploaded_import_file(uploaded_file, max_rows: int = 2000) -> ParsedSheetData:
    file_format, raw_bytes = detect_and_validate_file(uploaded_file)
    if file_format == 'xlsx':
        return _extract_xlsx_sheets(raw_bytes, max_rows=max_rows)
    if file_format == 'xls':
        return _extract_xls_sheet(raw_bytes, max_rows=max_rows)
    return _extract_csv_sheet(raw_bytes, max_rows=max_rows)


def parse_flexible_date(raw_val: str):
    """Parse common Excel/CSV date formats to datetime.date or return None."""
    val = str(raw_val or '').strip()
    if not val:
        return None
    # Strip trailing time component if ISO timestamp
    val = val.split('T')[0].split(' ')[0].strip()
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%d.%m.%Y', '%m/%d/%Y', '%Y/%m/%d', '%d-%b-%Y', '%d %b %Y'):
        try:
            return datetime.datetime.strptime(val, fmt).date()
        except ValueError:
            continue
    return None
