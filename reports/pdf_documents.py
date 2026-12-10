"""Shared professional ReportLab PDF design system for all Haji, Booking, Receipt, Statement, and Agreement PDFs."""
from decimal import Decimal
import io
import os
from html import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from accounts.models import CompanySettings
from hajis.templatetags.crm_filters import format_indian_currency
from payments.services import amount_to_indian_words


_UNICODE_FONT_READY = None


def _resolve_fonts():
    """Register a clean Unicode TTF font if available so INR symbol renders cleanly; fallback to Helvetica + Rs."""
    global _UNICODE_FONT_READY
    if _UNICODE_FONT_READY is not None:
        return _UNICODE_FONT_READY

    candidates = [
        ('C:/Windows/Fonts/arial.ttf', 'C:/Windows/Fonts/arialbd.ttf'),
        ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
        ('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'),
    ]
    for reg_path, bold_path in candidates:
        if os.path.exists(reg_path) and os.path.exists(bold_path):
            try:
                pdfmetrics.registerFont(TTFont('CRMFont', reg_path))
                pdfmetrics.registerFont(TTFont('CRMFontBold', bold_path))
                _UNICODE_FONT_READY = ('CRMFont', 'CRMFontBold', True)
                return _UNICODE_FONT_READY
            except Exception:
                pass
    _UNICODE_FONT_READY = ('Helvetica', 'Helvetica-Bold', False)
    return _UNICODE_FONT_READY


def fmt_currency(val) -> str:
    _, _, has_unicode = _resolve_fonts()
    formatted = format_indian_currency(val or Decimal('0.00'))
    return formatted if has_unicode else formatted.replace('₹', 'Rs. ')


def _safe_text(val) -> str:
    return escape(str(val if val not in (None, '') else '—'))


def _brand_colors(company: CompanySettings):
    raw_primary = (company.primary_color or '').strip()
    primary = raw_primary if (raw_primary.startswith('#') and len(raw_primary) in (4, 7)) else '#0F3D7A'
    return {
        'primary': colors.HexColor(primary),
        'primary_light': colors.HexColor('#EFF6FF'),
        'slate_bg': colors.HexColor('#F8FAFC'),
        'header_sub': colors.HexColor('#475569'),
        'border': colors.HexColor('#CBD5E1'),
        'text': colors.HexColor('#0F172A'),
    }


def _find_company_logo_path(company: CompanySettings):
    for field in (company.invoice_logo, company.receipt_logo, company.logo):
        try:
            if field and field.path and os.path.exists(field.path):
                return field.path
        except Exception:
            continue
    return None


def _draw_footer_and_page_number(canvas, doc, company: CompanySettings, font_reg: str, font_bold: str, terms_text: str):
    canvas.saveState()
    page_w, _ = doc.pagesize
    margin = doc.leftMargin

    y_top_footer = 22 * mm
    canvas.setStrokeColor(colors.HexColor('#CBD5E1'))
    canvas.setLineWidth(0.6)
    canvas.line(margin, y_top_footer + 11 * mm, page_w - margin, y_top_footer + 11 * mm)

    # Signature & Stamp line labels
    canvas.setFont(font_bold, 7.5)
    canvas.setFillColor(colors.HexColor('#1E293B'))
    canvas.drawString(margin, y_top_footer + 5 * mm, 'Authorized Signatory: _______________________')
    canvas.drawRightString(page_w - margin, y_top_footer + 5 * mm, '[ Company Official Stamp ]')

    # Terms + contact + timestamp + page number
    canvas.setFont(font_reg, 7)
    canvas.setFillColor(colors.HexColor('#64748B'))
    if terms_text:
        canvas.drawString(margin, 15 * mm, terms_text[:115])
    contact_line = f'{company.company_name} | {company.contact_phone or ""} | {company.official_email or ""} | {company.website or ""}'.strip(' |')
    canvas.drawString(margin, 10.5 * mm, contact_line[:110])

    stamp = timezone.localtime().strftime('%d-%b-%Y %I:%M %p')
    canvas.drawRightString(page_w - margin, 10.5 * mm, f'Generated: {stamp}  |  Page {doc.page}')
    canvas.restoreState()


def _build_pdf_document(company: CompanySettings, build_story_fn, terms_text: str = ''):
    font_reg, font_bold, _ = _resolve_fonts()
    pal = _brand_colors(company)

    styles = getSampleStyleSheet()
    st_title = ParagraphStyle('CRMTitle', parent=styles['Normal'], fontName=font_bold, fontSize=14, leading=17, textColor=pal['primary'])
    st_doc_badge = ParagraphStyle('CRMDocBadge', parent=styles['Normal'], fontName=font_bold, fontSize=11, leading=14, textColor=pal['primary'], alignment=2)
    st_sub = ParagraphStyle('CRMSub', parent=styles['Normal'], fontName=font_reg, fontSize=8.2, leading=11, textColor=pal['header_sub'])
    st_sec = ParagraphStyle('CRMSec', parent=styles['Normal'], fontName=font_bold, fontSize=10, leading=13, textColor=pal['primary'], spaceBefore=7, spaceAfter=3)
    st_cell = ParagraphStyle('CRMCell', parent=styles['Normal'], fontName=font_reg, fontSize=8.3, leading=11, textColor=pal['text'])
    st_cell_bold = ParagraphStyle('CRMCellBold', parent=styles['Normal'], fontName=font_bold, fontSize=8.3, leading=11, textColor=pal['text'])
    st_cell_right = ParagraphStyle('CRMCellRight', parent=styles['Normal'], fontName=font_reg, fontSize=8.3, leading=11, textColor=pal['text'], alignment=2)
    st_head = ParagraphStyle('CRMHead', parent=styles['Normal'], fontName=font_bold, fontSize=8.2, leading=10.5, textColor=colors.white)
    st_head_right = ParagraphStyle('CRMHeadRight', parent=styles['Normal'], fontName=font_bold, fontSize=8.2, leading=10.5, textColor=colors.white, alignment=2)

    ctx = {
        'pal': pal,
        'font_reg': font_reg,
        'font_bold': font_bold,
        'st_title': st_title,
        'st_doc_badge': st_doc_badge,
        'st_sub': st_sub,
        'st_sec': st_sec,
        'st_cell': st_cell,
        'st_cell_bold': st_cell_bold,
        'st_cell_right': st_cell_right,
        'st_head': st_head,
        'st_head_right': st_head_right,
    }

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=36 * mm,
    )
    story = build_story_fn(ctx)
    footer_cb = lambda c, d: _draw_footer_and_page_number(c, d, company, font_reg, font_bold, terms_text)
    doc.build(story, onFirstPage=footer_cb, onLaterPages=footer_cb)
    buf.seek(0)
    return buf.getvalue()


def _build_header_block(company: CompanySettings, doc_title: str, doc_number: str, issue_date: str, ctx: dict):
    logo_path = _find_company_logo_path(company)
    logo_cell = ''
    if logo_path:
        try:
            ir = ImageReader(logo_path)
            iw, ih = ir.getSize()
            max_h = 18 * mm
            ratio = min(max_h / max(1, ih), (32 * mm) / max(1, iw))
            logo_cell = RLImage(logo_path, width=iw * ratio, height=ih * ratio)
        except Exception:
            logo_cell = ''

    comp_lines = [
        Paragraph(_safe_text(company.company_name), ctx['st_title']),
        Paragraph(_safe_text(company.tagline or 'Official Hajj & Umrah Operations'), ctx['st_sub']),
    ]
    addr_line = ', '.join(x for x in [company.office_address, company.city, company.state] if x)
    contact_line = ' | '.join(
        x for x in [
            f'Tel: {company.contact_phone}' if company.contact_phone else '',
            company.official_email or '',
            company.website or '',
        ] if x
    )
    if addr_line:
        comp_lines.append(Paragraph(_safe_text(addr_line), ctx['st_sub']))
    if contact_line:
        comp_lines.append(Paragraph(_safe_text(contact_line), ctx['st_sub']))

    right_lines = [
        Paragraph(_safe_text(doc_title.upper()), ctx['st_doc_badge']),
        Paragraph(f'<b>Doc No:</b> {_safe_text(doc_number)}', ParagraphStyle('R2', parent=ctx['st_sub'], alignment=2)),
        Paragraph(f'<b>Issue Date:</b> {_safe_text(issue_date)}', ParagraphStyle('R3', parent=ctx['st_sub'], alignment=2)),
    ]

    if logo_cell:
        hdr_tbl = Table([[logo_cell, comp_lines, right_lines]], colWidths=[30 * mm, 96 * mm, 56 * mm])
    else:
        hdr_tbl = Table([[comp_lines, right_lines]], colWidths=[122 * mm, 60 * mm])

    hdr_tbl.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (-1, -1), ctx['pal']['slate_bg']),
        ('BOX', (0, 0), (-1, -1), 0.7, ctx['pal']['border']),
        ('LINEBELOW', (0, 0), (-1, -1), 2.0, ctx['pal']['primary']),
        ('TOPPADDING', (0, 0), (-1, -1), 7),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ('LEFTPADDING', (0, 0), (-1, -1), 7),
        ('RIGHTPADDING', (0, 0), (-1, -1), 7),
    ]))
    return hdr_tbl


def _kv_table(rows, ctx, col_widths=(36 * mm, 55 * mm, 36 * mm, 55 * mm)):
    formatted = []
    for row in rows:
        formatted.append([
            Paragraph(f'<b>{_safe_text(row[0])}</b>', ctx['st_cell_bold']),
            Paragraph(_safe_text(row[1]), ctx['st_cell']),
            Paragraph(f'<b>{_safe_text(row[2])}</b>', ctx['st_cell_bold']),
            Paragraph(_safe_text(row[3]), ctx['st_cell']),
        ])
    tbl = Table(formatted, colWidths=list(col_widths))
    tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), ctx['pal']['slate_bg']),
        ('BACKGROUND', (2, 0), (2, -1), ctx['pal']['slate_bg']),
        ('GRID', (0, 0), (-1, -1), 0.45, ctx['pal']['border']),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4.5),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    return tbl


def _grid_table(headers, rows, col_widths, ctx, right_cols=()):
    hdr_row = [
        Paragraph(_safe_text(h), ctx['st_head_right'] if idx in right_cols else ctx['st_head'])
        for idx, h in enumerate(headers)
    ]
    data = [hdr_row]
    for r in rows:
        data.append([
            Paragraph(_safe_text(val), ctx['st_cell_right'] if idx in right_cols else ctx['st_cell'])
            for idx, val in enumerate(r)
        ])
    tbl = Table(data, colWidths=list(col_widths), repeatRows=1)
    tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), ctx['pal']['primary']),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, ctx['pal']['slate_bg']]),
        ('GRID', (0, 0), (-1, -1), 0.45, ctx['pal']['border']),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    return tbl


def _non_blank_kv_pairs(pairs):
    """Filter out empty fields so blank PAN/Aadhaar/optional fields do not clutter generated PDFs."""
    return [(k, v) for k, v in pairs if v not in (None, '', '—')]


def _pairs_to_4col_table(pairs, ctx):
    cleaned = _non_blank_kv_pairs(pairs)
    if not cleaned:
        return None
    rows = []
    for i in range(0, len(cleaned), 2):
        k1, v1 = cleaned[i]
        k2, v2 = cleaned[i + 1] if i + 1 < len(cleaned) else ('', '')
        rows.append([k1, v1, k2, v2])
    return _kv_table(rows, ctx)


def build_haji_profile_pdf_bytes(haji, user, doc_mode='profile') -> bytes:
    company = CompanySettings.get_solo()
    can_sensitive = getattr(user, 'can_view_sensitive_identity', False)
    bookings = list(haji.bookings.filter(is_active=True).select_related('package', 'agent').order_by('-booking_date', '-id'))
    primary_b = bookings[0] if bookings else None
    assigned_agent = primary_b.agent if (primary_b and primary_b.agent_id) else None
    transactions = list(haji.transactions.select_related('booking', 'receipt').order_by('transaction_date', 'sr_no'))

    doc_title = 'Haji Registration Details' if doc_mode == 'registration' else 'Haji Complete Profile'
    doc_no = f'REG-{haji.formatted_serial}' if doc_mode == 'registration' else f'PRF-{haji.formatted_serial}'
    issue_date = timezone.localdate().strftime('%d-%b-%Y')

    def story_fn(ctx):
        elems = [
            _build_header_block(company, doc_title, doc_no, issue_date, ctx),
            Spacer(1, 6),
            Paragraph('1. Haji Information', ctx['st_sec']),
            _kv_table([
                ['Haji Name', haji.display_name, 'Registration ID', haji.formatted_serial],
                ['Mobile', haji.contact_number, 'Email', (haji.email or '—') if can_sensitive else 'Restricted'],
                ['Package', primary_b.package_name_snapshot if primary_b else 'Not Assigned', 'Agent', f'{assigned_agent.name} ({assigned_agent.agent_id})' if assigned_agent else 'Not Assigned'],
                ['Passport Number', haji.masked_passport if haji.passport_number else '—', 'Passport Expiry', haji.passport_expiry_date.strftime('%d-%b-%Y') if (can_sensitive and haji.passport_expiry_date) else ('Restricted' if not can_sensitive else '—')],
            ], ctx),
        ]

        personal_pairs = [
            ('Date of Birth', haji.date_of_birth.strftime('%d-%b-%Y') if (can_sensitive and haji.date_of_birth) else ('Restricted' if not can_sensitive else '')),
            ('Place of Birth', haji.place_of_birth if can_sensitive else 'Restricted'),
            ('Gender', haji.gender),
            ('Nationality', haji.nationality),
            ("Father's Name", haji.father_name),
            ("Mother's Name", haji.mother_name),
            ('Emergency Contact', haji.emergency_contact_number),
            ('Agent Contact', assigned_agent.contact_number if assigned_agent else ''),
            ('Residential Address', haji.formatted_address.replace('\n', ', ') if (can_sensitive and haji.formatted_address) else ('Restricted' if not can_sensitive else '')),
        ]
        t_pers = _pairs_to_4col_table(personal_pairs, ctx)
        if t_pers:
            elems.extend([Spacer(1, 4), t_pers])

        # 2. Passport Details (Separate Table)
        passport_pairs = [
            ('Passport Number', (haji.passport_number or '') if can_sensitive else haji.masked_passport),
            ('Holder Name', haji.passport_holder_name if can_sensitive else ''),
            ('Date of Issue', haji.passport_issue_date.strftime('%d-%b-%Y') if (can_sensitive and haji.passport_issue_date) else ''),
            ('Place of Issue', haji.passport_issue_place if can_sensitive else ''),
            ('Date of Expiry', haji.passport_expiry_date.strftime('%d-%b-%Y') if (can_sensitive and haji.passport_expiry_date) else ''),
            ('Issuing Authority', haji.passport_issuing_authority if can_sensitive else ''),
        ]
        t_pp = _pairs_to_4col_table(passport_pairs, ctx)
        if t_pp:
            elems.extend([Paragraph('2. Passport Details', ctx['st_sec']), t_pp])

        # 3. PAN Card Details (Separate Table — only shown if non-blank)
        pan_pairs = [
            ('PAN Number', (haji.pan_number or '') if can_sensitive else haji.masked_pan),
            ('Name as per PAN', haji.pan_holder_name if can_sensitive else ''),
            ("Father's Name (PAN)", haji.pan_father_name if can_sensitive else ''),
            ('PAN Linked Status', haji.get_pan_linked_status_display() if haji.pan_number else ''),
        ]
        t_pan = _pairs_to_4col_table(pan_pairs, ctx)
        if t_pan:
            elems.extend([Paragraph('3. PAN Card Details', ctx['st_sec']), t_pan])

        # 4. Aadhaar Card Details (Separate Table — always masked unless empty)
        aadhaar_pairs = [
            ('Aadhaar Number', haji.masked_aadhaar if (haji.aadhaar_number or haji.aadhaar_last4) else ''),
            ('Name as per Aadhaar', haji.aadhaar_holder_name if can_sensitive else ''),
            ('Aadhaar YOB / DOB', (haji.aadhaar_dob.strftime('%d-%b-%Y') if haji.aadhaar_dob else haji.aadhaar_year_of_birth) if can_sensitive else ''),
            ('Aadhaar Linked Status', haji.get_aadhaar_linked_status_display() if (haji.aadhaar_number or haji.aadhaar_last4) else ''),
            ('Aadhaar Address', haji.aadhaar_address if can_sensitive else ''),
        ]
        t_aad = _pairs_to_4col_table(aadhaar_pairs, ctx)
        if t_aad:
            elems.extend([Paragraph('4. Aadhaar Card Details', ctx['st_sec']), t_aad])

        # 5. Travel & Operational Summary
        travel_pairs = [
            ('Departure Place', haji.departure_place),
            ('Arrival Place', haji.arrival_place),
            ('Tentative Departure', haji.tentative_departure_date.strftime('%d-%b-%Y') if haji.tentative_departure_date else ''),
            ('Tentative Arrival', haji.tentative_arrival_date.strftime('%d-%b-%Y') if haji.tentative_arrival_date else ''),
            ('Vaccination Status', 'Vaccinated' if haji.is_vaccinated else 'Pending'),
            ('Welcome Kit', 'Received' if haji.welcome_kit_received else 'Pending'),
        ]
        t_trv = _pairs_to_4col_table(travel_pairs, ctx)
        if t_trv:
            elems.extend([Paragraph('5. Travel & Operational Checklist', ctx['st_sec']), t_trv])

        # 6. Payment Summary Table
        total_agreed = sum((b.agreement_amount for b in bookings), Decimal('0.00'))
        total_paid = sum((b.total_paid for b in bookings), Decimal('0.00'))
        total_pending = sum((b.pending_amount for b in bookings), Decimal('0.00'))
        elems.extend([
            Paragraph('6. Payment Summary', ctx['st_sec']),
            _grid_table(
                ['Description', 'Amount'],
                [
                    ['Package Agreement Amount', fmt_currency(total_agreed)],
                    ['Total Amount Received', fmt_currency(total_paid)],
                    ['Pending Balance', fmt_currency(total_pending)],
                ],
                [132 * mm, 50 * mm],
                ctx,
                right_cols=(1,),
            ),
        ])

        # 7. Payment Transaction History (Chronological)
        if transactions:
            tx_rows = []
            for tx in transactions:
                rec = getattr(tx, 'receipt', None)
                rec_no = rec.receipt_number if rec else f'TXN #{tx.sr_no}'
                if tx.is_reversed:
                    rec_no = f'{rec_no} (Reversed)'
                tx_rows.append([
                    rec_no,
                    tx.transaction_date.strftime('%d-%b-%Y'),
                    tx.payment_mode,
                    tx.reference_no or '—',
                    fmt_currency(tx.amount),
                ])
            elems.extend([
                Paragraph('7. Payment Transaction History', ctx['st_sec']),
                _grid_table(
                    ['Receipt No.', 'Payment Date', 'Payment Method', 'Transaction ID', 'Received Amount'],
                    tx_rows,
                    [40 * mm, 30 * mm, 34 * mm, 44 * mm, 34 * mm],
                    ctx,
                    right_cols=(4,),
                ),
            ])
        return elems

    terms = 'All travel, hotel & visa schedules remain subject to Saudi Ministry & airline approvals.'
    return _build_pdf_document(company, story_fn, terms_text=terms)


def get_receipt_breakdown(txn, receipt):
    """Return immutable snapshot values so historical receipts never change when future payments occur."""
    if receipt and receipt.snapshot_current_amount is not None:
        return {
            'total_package': receipt.snapshot_package_amount or txn.booking.agreement_amount,
            'previous_payments': receipt.snapshot_previous_paid or Decimal('0.00'),
            'current_payment': receipt.snapshot_current_amount,
            'total_received': receipt.snapshot_total_received or Decimal('0.00'),
            'remaining_balance': receipt.snapshot_remaining_balance if receipt.snapshot_remaining_balance is not None else txn.booking.pending_amount,
        }
    booking = txn.booking
    prior_paid = (
        booking.transactions.filter(status='SUCCESS', sr_no__lt=txn.sr_no)
        .aggregate(total=Decimal('0.00'))
    )
    from django.db.models import Sum
    from django.db.models.functions import Coalesce
    prior_val = (
        booking.transactions.filter(status='SUCCESS', sr_no__lt=txn.sr_no)
        .aggregate(total=Coalesce(Sum('amount'), Decimal('0.00')))['total']
        or Decimal('0.00')
    )
    curr = txn.amount if txn.status == 'SUCCESS' else Decimal('0.00')
    tot_rec = (prior_val + curr).quantize(Decimal('0.01'))
    return {
        'total_package': booking.agreement_amount,
        'previous_payments': Decimal(prior_val).quantize(Decimal('0.01')),
        'current_payment': Decimal(txn.amount).quantize(Decimal('0.01')),
        'total_received': tot_rec,
        'remaining_balance': (booking.agreement_amount - tot_rec).quantize(Decimal('0.01')),
    }


def build_payment_receipt_pdf_bytes(txn, receipt) -> bytes:
    company = CompanySettings.get_solo()
    breakdown = get_receipt_breakdown(txn, receipt)
    received_by = txn.created_by.display_name if txn.created_by_id else 'Authorized Office Staff'

    def story_fn(ctx):
        elems = [
            _build_header_block(
                company,
                company.receipt_header or 'Official Payment Receipt',
                receipt.receipt_number,
                txn.transaction_date.strftime('%d-%b-%Y'),
                ctx,
            ),
            Spacer(1, 7),
            Paragraph('Receipt & Pilgrim Information', ctx['st_sec']),
            _kv_table([
                ['Receipt Number', receipt.receipt_number, 'Receipt Date', txn.transaction_date.strftime('%d-%b-%Y')],
                ['Haji Name', txn.haji.display_name, 'Registration No.', txn.haji.formatted_serial],
                ['Mobile Number', txn.haji.contact_number, 'Email Address', txn.haji.email or '—'],
                ['Package Name', f'{txn.booking.package_name_snapshot} ({txn.booking.room_sharing})', 'Receipt Status', 'REVERSED' if txn.is_reversed else 'CONFIRMED'],
            ], ctx),
            Paragraph('Payment Information Breakdown', ctx['st_sec']),
            _grid_table(
                ['Description', 'Details'],
                [
                    ['Total Package Amount', fmt_currency(breakdown['total_package'])],
                    ['Previous Payments', fmt_currency(breakdown['previous_payments'])],
                    ['Current Payment', fmt_currency(breakdown['current_payment'])],
                    ['Total Received', fmt_currency(breakdown['total_received'])],
                    ['Remaining Balance', fmt_currency(breakdown['remaining_balance'])],
                    ['Payment Method', txn.payment_mode],
                    ['Transaction ID / Reference', txn.reference_no or '—'],
                ],
                [102 * mm, 80 * mm],
                ctx,
                right_cols=(1,),
            ),
            Spacer(1, 8),
            Paragraph(f'<b>Amount in Words:</b> {_safe_text(amount_to_indian_words(txn.amount))}', ctx['st_cell']),
            Spacer(1, 4),
            Paragraph(f'<b>Received By:</b> {_safe_text(received_by)}', ctx['st_cell']),
        ]
        if txn.remarks:
            elems.extend([Spacer(1, 4), Paragraph(f'<b>Payment Remarks:</b> {_safe_text(txn.remarks)}', ctx['st_cell'])])
        if txn.is_reversed:
            elems.extend([Spacer(1, 4), Paragraph(f'<b>REVERSAL REASON:</b> {_safe_text(txn.reversal_reason)}', ctx['st_cell_bold'])])
        return elems

    terms = company.receipt_footer_note or 'Computer-generated official receipt; valid with authorized stamp/signature.'
    return _build_pdf_document(company, story_fn, terms_text=terms)


def build_haji_statement_pdf_bytes(haji, user, outstanding_only: bool = False) -> bytes:
    company = CompanySettings.get_solo()
    can_sensitive = getattr(user, 'can_view_sensitive_identity', False)
    bookings = list(haji.bookings.filter(is_active=True).select_related('package', 'agent').order_by('-booking_date', '-id'))
    primary_b = bookings[0] if bookings else None
    agent = primary_b.agent if (primary_b and primary_b.agent_id) else None
    transactions = list(haji.transactions.select_related('booking', 'receipt').filter(status='SUCCESS').order_by('transaction_date', 'sr_no'))

    title = 'Outstanding Balance Statement' if outstanding_only else 'Official Payment Statement'
    doc_no = f'OBS-{haji.formatted_serial}' if outstanding_only else f'STMT-{haji.formatted_serial}'

    total_agreed = sum((b.agreement_amount for b in bookings), Decimal('0.00'))
    total_paid = sum((b.total_paid for b in bookings), Decimal('0.00'))
    total_pending = sum((b.pending_amount for b in bookings), Decimal('0.00'))

    def story_fn(ctx):
        elems = [
            _build_header_block(company, title, doc_no, timezone.localdate().strftime('%d-%b-%Y'), ctx),
            Spacer(1, 6),
            Paragraph('Haji & Package Account Summary', ctx['st_sec']),
            _kv_table([
                ['Haji Name', haji.display_name, 'Registration ID', haji.formatted_serial],
                ['Mobile', haji.contact_number, 'Email', (haji.email or '—') if can_sensitive else 'Restricted'],
                ['Package', primary_b.package_name_snapshot if primary_b else '—', 'Agent', f'{agent.name} ({agent.agent_id})' if agent else 'Not Assigned'],
                ['Passport No.', haji.masked_passport if haji.passport_number else '—', 'Passport Expiry', haji.passport_expiry_date.strftime('%d-%b-%Y') if (can_sensitive and haji.passport_expiry_date) else '—'],
            ], ctx),
            Paragraph('Financial Summary', ctx['st_sec']),
            _grid_table(
                ['Description', 'Amount'],
                [
                    ['Package Agreement Amount', fmt_currency(total_agreed)],
                    ['Total Amount Received', fmt_currency(total_paid)],
                    ['Pending Balance', fmt_currency(total_pending)],
                ],
                [132 * mm, 50 * mm],
                ctx,
                right_cols=(1,),
            ),
        ]
        if transactions and not outstanding_only:
            tx_rows = [
                [
                    getattr(tx, 'receipt', None).receipt_number if getattr(tx, 'receipt', None) else f'TXN #{tx.sr_no}',
                    tx.transaction_date.strftime('%d-%b-%Y'),
                    tx.payment_mode,
                    tx.reference_no or '—',
                    fmt_currency(tx.amount),
                ]
                for tx in transactions
            ]
            elems.extend([
                Paragraph('Chronological Payment Transactions', ctx['st_sec']),
                _grid_table(
                    ['Receipt No.', 'Payment Date', 'Payment Method', 'Transaction ID', 'Received Amount'],
                    tx_rows,
                    [40 * mm, 30 * mm, 34 * mm, 44 * mm, 34 * mm],
                    ctx,
                    right_cols=(4,),
                ),
            ])
        return elems

    return _build_pdf_document(company, story_fn, terms_text='Please clear remaining dues prior to visa stamping & flight issuance.')


def build_booking_confirmation_pdf_bytes(booking, user) -> bytes:
    company = CompanySettings.get_solo()
    can_sensitive = getattr(user, 'can_view_sensitive_identity', False)
    haji = booking.haji
    agent = booking.agent

    def story_fn(ctx):
        elems = [
            _build_header_block(
                company,
                'Booking Confirmation',
                f'BKG-{booking.pk:05d}',
                booking.booking_date.strftime('%d-%b-%Y'),
                ctx,
            ),
            Spacer(1, 7),
            Paragraph('Pilgrim & Booking Details', ctx['st_sec']),
            _kv_table([
                ['Haji Name', haji.display_name, 'Registration ID', haji.formatted_serial],
                ['Mobile', haji.contact_number, 'Email', (haji.email or '—') if can_sensitive else 'Restricted'],
                ['Package', booking.package_name_snapshot, 'Agent', f'{agent.name} ({agent.agent_id})' if agent else 'Not Assigned'],
                ['Room Sharing', booking.room_sharing, 'Booking Date', booking.booking_date.strftime('%d-%b-%Y')],
                ['Passport No.', haji.masked_passport if haji.passport_number else '—', 'Departure -> Arrival', f'{haji.departure_place or "—"} -> {haji.arrival_place or "—"}'],
            ], ctx),
            Paragraph('Package Financials', ctx['st_sec']),
            _grid_table(
                ['Description', 'Amount'],
                [
                    ['Package Standard Rate (Snapshot)', fmt_currency(booking.package_rate_snapshot)],
                    ['Package Agreement Amount', fmt_currency(booking.agreement_amount)],
                    ['Total Amount Received', fmt_currency(booking.total_paid)],
                    ['Pending Balance', fmt_currency(booking.pending_amount)],
                ],
                [132 * mm, 50 * mm],
                ctx,
                right_cols=(1,),
            ),
        ]
        if booking.booking_remarks:
            elems.extend([Spacer(1, 6), Paragraph(f'<b>Booking Remarks:</b> {_safe_text(booking.booking_remarks)}', ctx['st_cell'])])
        return elems

    return _build_pdf_document(company, story_fn, terms_text='This booking confirmation is subject to agreed installment milestones & travel policies.')


def build_agreement_summary_pdf_bytes(agreement, user) -> bytes:
    company = CompanySettings.get_solo()
    haji = agreement.haji
    primary_b = haji.primary_booking
    agent = primary_b.agent if (primary_b and primary_b.agent_id) else None
    revisions = list(agreement.revisions.select_related('performed_by')[:15])

    def story_fn(ctx):
        elems = [
            _build_header_block(
                company,
                'Model Agreement Record',
                agreement.agreement_id,
                agreement.agreement_date.strftime('%d-%b-%Y'),
                ctx,
            ),
            Spacer(1, 7),
            Paragraph('Agreement & Pilgrim Summary', ctx['st_sec']),
            _kv_table([
                ['Agreement ID', agreement.agreement_id, 'Agreement Number', agreement.agreement_number],
                ['Agreement Title', agreement.title, 'Agreement Date', agreement.agreement_date.strftime('%d-%b-%Y')],
                ['Haji Name', haji.display_name, 'Registration ID', haji.formatted_serial],
                ['Mobile', haji.contact_number, 'Email', haji.email or '—'],
                ['Package', primary_b.package_name_snapshot if primary_b else '—', 'Agent', f'{agent.name} ({agent.agent_id})' if agent else 'Not Assigned'],
                ['Current Status', agreement.status, 'Attached Filename', agreement.original_filename or '—'],
            ], ctx),
        ]
        if agreement.description:
            elems.extend([
                Paragraph('Description / Remarks', ctx['st_sec']),
                Paragraph(_safe_text(agreement.description), ctx['st_cell']),
            ])
        if revisions:
            rev_rows = [
                [
                    f'v{r.revision_number}',
                    r.action,
                    r.original_filename or '—',
                    r.performed_by.display_name if r.performed_by_id else 'System',
                    timezone.localtime(r.created_at).strftime('%d-%b-%Y %H:%M'),
                ]
                for r in revisions
            ]
            elems.extend([
                Paragraph('Upload & Modification History', ctx['st_sec']),
                _grid_table(
                    ['Rev', 'Action', 'Document File', 'Staff User', 'Date & Time'],
                    rev_rows,
                    [16 * mm, 32 * mm, 58 * mm, 38 * mm, 38 * mm],
                    ctx,
                ),
            ])
        return elems

    return _build_pdf_document(company, story_fn, terms_text='Issued as official Model Agreement tracking summary by the CRM office.')
