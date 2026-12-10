"""Reusable Excel (openpyxl) and PDF (ReportLab) export builders for Payment Register & Reports."""
import io
from decimal import Decimal
from django.http import HttpResponse
from django.utils import timezone
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.models import CompanySettings
from audit.utils import log_audit_event


def build_excel_response(filename_prefix, sheet_title, headers, rows, summary_row=None, request=None):
    """Create a styled .xlsx download response."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]

    company = CompanySettings.get_solo()
    primary_hex = (company.primary_color or '#0F3D7A').lstrip('#')
    if len(primary_hex) != 6:
        primary_hex = '0F3D7A'
    header_fill = PatternFill(start_color=primary_hex, end_color=primary_hex, fill_type='solid')
    summary_fill = PatternFill(start_color='E2E8F0', end_color='E2E8F0', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='CBD5E1'),
        right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'),
        bottom=Side(style='thin', color='CBD5E1'),
    )

    # Company Title Banner
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(1, len(headers)))
    ws.cell(row=1, column=1, value=f'{company.company_name} — {sheet_title}').font = Font(
        bold=True, size=13, color=primary_hex
    )
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max(1, len(headers)))
    ws.cell(
        row=2,
        column=1,
        value=f'Generated on {timezone.localtime().strftime("%d-%b-%Y %I:%M %p")}',
    ).font = Font(size=9, color='475569')

    # Column Headers
    header_row_idx = 4
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=header_row_idx, column=col_idx, value=h)
        cell.font = Font(bold=True, color='FFFFFF', size=10)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = thin_border
    ws.row_dimensions[header_row_idx].height = 24

    # Data Rows
    for row_offset, r in enumerate(rows, start=1):
        row_idx = header_row_idx + row_offset
        for col_idx, val in enumerate(r, start=1):
            out_val = float(val) if isinstance(val, Decimal) else val
            cell = ws.cell(row=row_idx, column=col_idx, value=out_val)
            cell.border = thin_border
            cell.font = Font(size=10)
            if isinstance(val, Decimal):
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal='right', vertical='center')
            else:
                cell.alignment = Alignment(horizontal='left', vertical='center')

    if summary_row:
        sum_idx = header_row_idx + len(rows) + 1
        for col_idx, val in enumerate(summary_row, start=1):
            out_val = float(val) if isinstance(val, Decimal) else val
            cell = ws.cell(row=sum_idx, column=col_idx, value=out_val)
            cell.font = Font(bold=True, size=10, color='0F172A')
            cell.fill = summary_fill
            cell.border = thin_border
            if isinstance(val, Decimal):
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal='right', vertical='center')

    # Auto-fit column widths safely
    for col_idx in range(1, len(headers) + 1):
        max_len = len(str(headers[col_idx - 1]))
        for row_idx in range(header_row_idx + 1, header_row_idx + len(rows) + 2):
            v = ws.cell(row=row_idx, column=col_idx).value
            if v is not None:
                max_len = max(max_len, len(str(v)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 38)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    stamp = timezone.localtime().strftime('%Y%m%d_%H%M')
    filename = f'{filename_prefix}_{stamp}.xlsx'

    log_audit_event(
        action='EXPORT',
        model_name='ExcelReport',
        object_repr=filename,
        notes=f'Exported {len(rows)} rows for {sheet_title}.',
        request=request,
    )

    resp = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


def build_pdf_response(filename_prefix, title, headers, rows, summary_row=None, col_widths=None, request=None):
    """Create a clean landscape A4 PDF report using ReportLab."""
    company = CompanySettings.get_solo()
    brand_hex = company.primary_color if (company.primary_color and company.primary_color.startswith('#')) else '#0F3D7A'
    buf = io.BytesIO()
    from reports.pdf_documents import _draw_footer_and_page_number, _resolve_fonts, _build_header_block

    font_reg, font_bold, has_unicode = _resolve_fonts()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('PDFTitle', parent=styles['Normal'], fontName=font_bold, fontSize=13, textColor=colors.HexColor(brand_hex))
    sub_style = ParagraphStyle('PDFSub', parent=styles['Normal'], fontName=font_reg, fontSize=8, textColor=colors.HexColor('#475569'))
    sec_style = ParagraphStyle('PDFSec', parent=styles['Normal'], fontName=font_bold, fontSize=9.5, textColor=colors.HexColor(brand_hex), spaceBefore=4, spaceAfter=4)
    cell_style = ParagraphStyle('PDFCell', parent=styles['Normal'], fontName=font_reg, fontSize=8, leading=10)
    head_style = ParagraphStyle('PDFHead', parent=styles['Normal'], fontName=font_bold, fontSize=8, leading=10, textColor=colors.white)

    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=30 * mm,
    )

    elements = [
        Paragraph(f'<b>{company.company_name}</b> — {title}', title_style),
        Paragraph(
            f'{company.tagline or ""} | {company.office_address or ""} | Tel: {company.contact_phone or "—"} | {company.website or ""} | Records: {len(rows)}',
            sub_style,
        ),
        Spacer(1, 5),
    ]

    table_data = [[Paragraph(str(h), head_style) for h in headers]]
    for r in rows:
        formatted_row = []
        for val in r:
            if isinstance(val, Decimal):
                txt = f'{val:,.2f}'
            else:
                txt = '' if val is None else str(val)
                if not has_unicode:
                    txt = txt.replace('₹', 'Rs. ')
            formatted_row.append(Paragraph(txt.replace('&', '&amp;'), cell_style))
        table_data.append(formatted_row)

    if summary_row:
        sum_formatted = []
        for val in summary_row:
            txt = f'{val:,.2f}' if isinstance(val, Decimal) else ('' if val is None else str(val))
            if not has_unicode:
                txt = txt.replace('₹', 'Rs. ')
            sum_formatted.append(Paragraph(f'<b>{txt}</b>', cell_style))
        table_data.append(sum_formatted)

    avail_width = 273 * mm
    if not col_widths:
        w = avail_width / max(1, len(headers))
        col_widths = [w] * len(headers)

    tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    style_cmds = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(brand_hex)),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]
    if summary_row:
        style_cmds.append(('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#E2E8F0')))
    tbl.setStyle(TableStyle(style_cmds))
    elements.append(tbl)

    footer_cb = lambda c, d: _draw_footer_and_page_number(c, d, company, font_reg, font_bold, f'{company.company_name} — Official CRM Financial/Operations Report')
    doc.build(elements, onFirstPage=footer_cb, onLaterPages=footer_cb)
    buf.seek(0)
    stamp = timezone.localtime().strftime('%Y%m%d_%H%M')
    filename = f'{filename_prefix}_{stamp}.pdf'

    log_audit_event(
        action='EXPORT',
        model_name='PDFReport',
        object_repr=filename,
        notes=f'Exported {len(rows)} rows for {title}.',
        request=request,
    )

    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp
