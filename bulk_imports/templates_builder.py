import csv
import io
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from django.http import HttpResponse

from agents.models import Agent
from packages.models import Package
from .parser import sanitize_excel_export_cell
from .schema import IMPORT_FIELD_DEFS, FIELD_DEF_MAP


SECTION_COLORS = {
    'Haji Personal Details': '0B6E4F',
    'Structured Address': '0E7490',
    'Passport Details': '1D4ED8',
    'PAN Details': '6D28D9',
    'Aadhaar Details': 'B45309',
    'Agent & Package Details': 'BE123C',
    'Travel Details': '0F766E',
    'Payment Details': '334155',
}

SAMPLE_VALUES = {
    'full_name': 'Mohammad Imran Khan [EXAMPLE - AUTO SKIPPED]',
    'surname': 'Khan',
    'given_name': 'Mohammad Imran',
    'gender': 'Male',
    'dob': '1978-04-15',
    'place_of_birth': 'Mumbai',
    'father_husband_name': 'Abdul Rashid Khan',
    'mother_name': 'Fatima Begum',
    'nationality': 'Indian',
    'contact_number': '+919876543210',
    'alternate_number': '+919811223344',
    'email': 'imran.example@example.com',
    'notes': 'Sample Haji row (automatically skipped during import)',
    'address_house_no': '402',
    'address_floor_no': '4th Floor',
    'address_street_building': 'Al Noor Residency, Mohammed Ali Road',
    'address_area_locality': 'Dongri',
    'address_city': 'Mumbai',
    'address_district': 'Mumbai City',
    'address_state': 'Maharashtra',
    'address_pin_code': '400003',
    'address_country': 'India',
    'address': '',
    'passport_number': 'Z4512987',
    'passport_holder_name': 'MOHAMMAD IMRAN KHAN',
    'passport_type': 'Normal (P)',
    'passport_issuing_authority': 'RPO Mumbai',
    'passport_issue_date': '2021-06-10',
    'passport_issue_place': 'Mumbai',
    'passport_expiry_date': '2031-06-09',
    'passport_front_ref': 'passports/imran_front.pdf',
    'passport_back_ref': 'passports/imran_back.pdf',
    'pan_number': 'ABCDE1234F',
    'pan_holder_name': 'MOHAMMAD IMRAN KHAN',
    'pan_father_name': 'ABDUL RASHID KHAN',
    'pan_dob': '1978-04-15',
    'pan_verification_status': 'Verified',
    'pan_doc_ref': 'pan/imran_pan.jpg',
    'aadhaar_number': '234567890123',
    'aadhaar_holder_name': 'Mohammad Imran Khan',
    'aadhaar_dob': '1978-04-15',
    'aadhaar_gender': 'Male',
    'aadhaar_address': '402 Al Noor Residency, Dongri, Mumbai 400003',
    'aadhaar_verification_status': 'Verified',
    'aadhaar_doc_front_ref': 'aadhaar/imran_front.jpg',
    'aadhaar_doc_back_ref': 'aadhaar/imran_back.jpg',
    'agent': '',
    'agent_contact': '',
    'package_name': '',
    'agreement_amount': '650000',
    'room_sharing_type': '4 Sharing (Quad)',
    'package_notes': 'Sample package allocation',
    'departure_place': 'Mumbai (BOM)',
    'arrival_place': 'Jeddah (JED)',
    'tentative_departure_date': '2026-06-01',
    'tentative_arrival_date': '2026-07-12',
    'flight_number': 'SV-771',
    'airline': 'Saudia',
    'advance_amount': '100000',
    'payment_mode': 'Bank Transfer',
    'payment_reference_no': 'UTR99887766',
    'payment_date': '2026-03-01',
    'payment_remarks': 'Sample advance booking deposit',
}


def _default_sample_with_tenant():
    sample = dict(SAMPLE_VALUES)
    first_agent = Agent.objects.filter(is_active=True).order_by('agent_id').first()
    first_pkg = Package.objects.filter(is_active=True).order_by('name').first()
    sample['agent'] = first_agent.agent_id if first_agent else 'AG-001'
    sample['agent_contact'] = first_agent.contact_number if first_agent else '+919800000001'
    sample['package_name'] = first_pkg.name if first_pkg else 'Standard Hajj Package'
    if first_pkg:
        sample['agreement_amount'] = str(first_pkg.standard_rate)
    return sample


def build_sample_xlsx_response() -> HttpResponse:
    wb = openpyxl.Workbook()
    sample = _default_sample_with_tenant()

    # Sheet 1: Consolidated Master Haji Import Sheet with color-coded section headers
    ws = wb.active
    ws.title = 'Haji Import Sheet'

    # Row 1: Section banner row (merged across each section's columns)
    col_idx = 1
    sections = []
    for fdef in IMPORT_FIELD_DEFS:
        if not sections or sections[-1][0] != fdef.section:
            sections.append([fdef.section, col_idx, col_idx])
        else:
            sections[-1][2] = col_idx
        col_idx += 1

    for sec_name, start_c, end_c in sections:
        ws.merge_cells(start_row=1, start_column=start_c, end_row=1, end_column=end_c)
        cell = ws.cell(row=1, column=start_c, value=f'SECTION: {sec_name.upper()}')
        color = SECTION_COLORS.get(sec_name, '0B6E4F')
        cell.fill = PatternFill('solid', fgColor=color)
        cell.font = Font(bold=True, color='FFFFFF', size=10)
        cell.alignment = Alignment(horizontal='center', vertical='center')
    ws.row_dimensions[1].height = 24

    # Row 2: Column Headers
    for idx, fdef in enumerate(IMPORT_FIELD_DEFS, start=1):
        label = f'{fdef.label} *' if fdef.required else fdef.label
        cell = ws.cell(row=2, column=idx, value=label)
        color = SECTION_COLORS.get(fdef.section, '0B6E4F')
        cell.fill = PatternFill('solid', fgColor=color)
        cell.font = Font(bold=True, color='FFFFFF', size=10)
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.column_dimensions[get_column_letter(idx)].width = max(len(label) + 6, 18)
    ws.row_dimensions[2].height = 28

    # Row 3: Sample Example Row (auto-skipped on import)
    for idx, fdef in enumerate(IMPORT_FIELD_DEFS, start=1):
        cell = ws.cell(row=3, column=idx, value=sample.get(fdef.key, ''))
        cell.fill = PatternFill('solid', fgColor='FEF3C7')
        cell.font = Font(italic=True, color='92400E', size=10)
    ws.freeze_panes = 'B3'

    # Organized Tabular Section Reference Sheets
    tab_groups = [
        ('Passport Details', 'Passport Details'),
        ('PAN Details', 'PAN Details'),
        ('Aadhaar Details', 'Aadhaar Details'),
        ('Agent & Package Details', 'Agent & Package Details'),
        ('Travel Details', 'Travel Details'),
        ('Payment Details', 'Payment Details'),
    ]
    for tab_title, sec_name in tab_groups:
        tws = wb.create_sheet(title=tab_title[:31])
        sec_fields = [f for f in IMPORT_FIELD_DEFS if f.section == sec_name]
        if sec_name != 'Haji Personal Details':
            sec_fields = [FIELD_DEF_MAP['full_name'], FIELD_DEF_MAP['contact_number']] + sec_fields
        color = SECTION_COLORS.get(sec_name, '0B6E4F')
        for c_i, fdef in enumerate(sec_fields, start=1):
            label = f'{fdef.label} *' if fdef.required else fdef.label
            hcell = tws.cell(row=1, column=c_i, value=label)
            hcell.fill = PatternFill('solid', fgColor=color)
            hcell.font = Font(bold=True, color='FFFFFF', size=10)
            tws.column_dimensions[get_column_letter(c_i)].width = max(len(label) + 6, 20)
            scell = tws.cell(row=2, column=c_i, value=sample.get(fdef.key, ''))
            scell.fill = PatternFill('solid', fgColor='FEF3C7')
            scell.font = Font(italic=True, color='92400E', size=10)

    # Active Agents & Packages Reference Sheet
    ref_ws = wb.create_sheet(title='Active Agents & Packages')
    ref_ws.cell(row=1, column=1, value='Active Agents in This Company').font = Font(bold=True, size=11)
    ref_ws.cell(row=2, column=1, value='Agent Code').font = Font(bold=True)
    ref_ws.cell(row=2, column=2, value='Agent Name').font = Font(bold=True)
    ref_ws.cell(row=2, column=3, value='Contact Number').font = Font(bold=True)
    for r_i, ag in enumerate(Agent.objects.filter(is_active=True).order_by('agent_id'), start=3):
        ref_ws.cell(row=r_i, column=1, value=ag.agent_id)
        ref_ws.cell(row=r_i, column=2, value=ag.name)
        ref_ws.cell(row=r_i, column=3, value=ag.contact_number)

    ref_ws.cell(row=1, column=5, value='Active Packages in This Company').font = Font(bold=True, size=11)
    ref_ws.cell(row=2, column=5, value='Package Name').font = Font(bold=True)
    ref_ws.cell(row=2, column=6, value='Category').font = Font(bold=True)
    ref_ws.cell(row=2, column=7, value='Standard Rate').font = Font(bold=True)
    for r_i, pkg in enumerate(Package.objects.filter(is_active=True).order_by('name'), start=3):
        ref_ws.cell(row=r_i, column=5, value=pkg.name)
        ref_ws.cell(row=r_i, column=6, value=pkg.get_category_display())
        ref_ws.cell(row=r_i, column=7, value=float(pkg.standard_rate))
    for col in range(1, 8):
        ref_ws.column_dimensions[get_column_letter(col)].width = 24

    # Instructions Sheet
    ins_ws = wb.create_sheet(title='Instructions')
    instructions = [
        'Al-Muqaddas CRM — Bulk Haji Import Template Guidelines',
        '1. Use "Haji Import Sheet" for importing all Haji details in one file (CSV also supported).',
        '2. Mandatory fields (*) on every row: Full Name, Contact Number, Passport Number, and Package (or Batch Default Package). PAN, Aadhaar, Email, and Agent are optional.',
        '3. Row 3 contains a sample [EXAMPLE - AUTO SKIPPED] record. Do not keep your real data inside the example tag — add your rows below Row 3.',
        '4. Refer to the "Active Agents & Packages" tab for exact Agent Codes / Names and Package Names configured in your company.',
        '5. Duplicate Contact Number, Passport Number, PAN Number, or Aadhaar Number (inside file or in CRM) are automatically flagged and skipped.',
        '6. Unknown Package names or unmatched Agents will be flagged under "Needs Review" until confirmed by staff.',
        '7. Excel date cells should be formatted cleanly (YYYY-MM-DD or DD-MM-YYYY). Aadhaar is stored encrypted and shown masked in previews.',
    ]
    for idx, line in enumerate(instructions, start=1):
        c = ins_ws.cell(row=idx, column=1, value=line)
        if idx == 1:
            c.font = Font(bold=True, size=13, color='0B6E4F')
    ins_ws.column_dimensions['A'].width = 110

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = 'attachment; filename="Haji_Bulk_Import_Template.xlsx"'
    return resp


def build_sample_csv_response() -> HttpResponse:
    sample = _default_sample_with_tenant()
    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = [f'{f.label} *' if f.required else f.label for f in IMPORT_FIELD_DEFS]
    writer.writerow([sanitize_excel_export_cell(h) for h in headers])
    writer.writerow([sanitize_excel_export_cell(sample.get(f.key, '')) for f in IMPORT_FIELD_DEFS])
    resp = HttpResponse(buf.getvalue().encode('utf-8-sig'), content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="Haji_Bulk_Import_Template.csv"'
    return resp
