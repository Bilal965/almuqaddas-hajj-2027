"""Modular OCR extraction pipeline, duplicate checking, extraction history, and privacy redaction."""
import logging
import re
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from documents.models import DocumentExtraction, HajiDocument
from hajis.models import Haji
from hajis.validators import (
    DUPLICATE_AADHAAR_MSG,
    DUPLICATE_CONTACT_MSG,
    DUPLICATE_PAN_MSG,
    DUPLICATE_PASSPORT_MSG,
    compute_sensitive_hash,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
    normalize_phone_number,
)
from .parsers import (
    detect_document_type,
    extract_aadhaar_back,
    extract_aadhaar_front,
    extract_flight_ticket,
    extract_model_agreement,
    extract_pan_card,
    extract_passport_back,
    extract_passport_front,
    extract_travel_insurance,
    extract_visa,
)
from .preprocessing import build_enhanced_variant, load_document_images_and_text
from .providers import OCRLine, get_ocr_provider
from .review_service import sync_field_extractions

logger = logging.getLogger('crm')

SENSITIVE_EXTRACTION_KEYS = {'aadhaar_number'}

EXTRACTOR_DISPATCH = {
    HajiDocument.TYPE_PASSPORT_FRONT: extract_passport_front,
    HajiDocument.TYPE_PASSPORT: extract_passport_front,
    HajiDocument.TYPE_PASSPORT_BACK: extract_passport_back,
    HajiDocument.TYPE_PAN_CARD: extract_pan_card,
    HajiDocument.TYPE_AADHAAR_FRONT: extract_aadhaar_front,
    HajiDocument.TYPE_AADHAAR: extract_aadhaar_front,
    HajiDocument.TYPE_AADHAAR_BACK: extract_aadhaar_back,
    HajiDocument.TYPE_VISA: extract_visa,
    HajiDocument.TYPE_FLIGHT_TICKET: extract_flight_ticket,
    HajiDocument.TYPE_INSURANCE: extract_travel_insurance,
    HajiDocument.TYPE_AGREEMENT: extract_model_agreement,
}


def check_ocr_duplicates(fields: dict, exclude_haji_id=None, country: str = 'India', can_view_records: bool = True) -> dict:
    """
    Compare OCR-extracted identity identifiers against active Haji records in the current tenant DB.
    Never exposes duplicates from other tenants; links to existing record only if staff has permission.
    """
    warnings: dict[str, dict] = {}
    qs = Haji.objects.all()
    if exclude_haji_id:
        try:
            qs = qs.exclude(pk=int(exclude_haji_id))
        except (TypeError, ValueError):
            pass

    def _build_hit(haji_obj, msg):
        info = {
            'duplicate': True,
            'message': msg,
        }
        if can_view_records:
            info.update({
                'existing_haji_id': haji_obj.pk,
                'existing_serial': haji_obj.formatted_serial,
                'existing_name': haji_obj.display_name,
                'existing_url': reverse('hajis:detail', kwargs={'pk': haji_obj.pk}),
            })
        return info

    raw_pp = (fields.get('passport_number') or '').strip()
    if raw_pp:
        try:
            norm_pp = normalize_passport(raw_pp, country=country or 'India')
            p_hash = compute_sensitive_hash(norm_pp)
            hit = qs.filter(Q(passport_hash=p_hash) | Q(passport_number__iexact=norm_pp)).first()
            if hit:
                warnings['passport_number'] = _build_hit(
                    hit,
                    f'Duplicate passport number detected. {DUPLICATE_PASSPORT_MSG}',
                )
        except ValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
            warnings['passport_number'] = {'message': msg}
            clean_raw_pp = re.sub(r'\s+', '', raw_pp).upper()
            hit = qs.filter(passport_number__iexact=clean_raw_pp).first()
            if hit:
                warnings['passport_number'] = _build_hit(
                    hit,
                    f'{msg} Duplicate passport number detected. {DUPLICATE_PASSPORT_MSG}',
                )

    raw_pan = (fields.get('pan_number') or '').strip()
    if raw_pan:
        try:
            norm_pan = normalize_pan(raw_pan)
            pan_h = compute_sensitive_hash(norm_pan)
            hit = qs.filter(Q(pan_hash=pan_h) | Q(pan_number__iexact=norm_pan)).first()
            if hit:
                warnings['pan_number'] = _build_hit(hit, DUPLICATE_PAN_MSG)
        except Exception:
            pass

    raw_aadhaar = (fields.get('aadhaar_number') or '').strip()
    if raw_aadhaar and not raw_aadhaar.upper().startswith('X'):
        try:
            norm_a = normalize_aadhaar(raw_aadhaar)
            a_hash = compute_sensitive_hash(norm_a)
            hit = qs.filter(aadhaar_hash=a_hash).first()
            if hit:
                warnings['aadhaar_number'] = _build_hit(hit, DUPLICATE_AADHAAR_MSG)
        except Exception:
            pass

    raw_contact = (fields.get('contact_number') or '').strip()
    if raw_contact:
        try:
            norm_c = normalize_phone_number(raw_contact, default_country=country or 'India')
            hit = qs.filter(normalized_contact=norm_c).first()
            if hit:
                warnings['contact_number'] = _build_hit(hit, DUPLICATE_CONTACT_MSG)
        except Exception:
            pass

    return warnings


def _mask_sensitive_for_json(fields: dict) -> tuple[dict, dict]:
    """Split extracted fields into non-sensitive/masked JSON and sensitive Fernet-encrypted JSON."""
    safe_dict = {}
    sensitive_dict = {}
    for k, v in (fields or {}).items():
        if v is None or v == '':
            continue
        if k in SENSITIVE_EXTRACTION_KEYS:
            val_str = str(v).strip()
            sensitive_dict[k] = val_str
            safe_dict[k] = ('X' * max(0, len(val_str) - 4)) + val_str[-4:] if len(val_str) > 4 else 'XXXX'
        else:
            safe_dict[k] = v
    return safe_dict, sensitive_dict


def run_document_ocr(
    doc_id: int,
    force: bool = False,
    provider_name: str | None = None,
    auto_detect: bool = False,
) -> DocumentExtraction | None:
    """
    Execute OCR extraction on an already-saved HajiDocument in the current tenant DB.
    Preserves extraction history without overwriting previously verified records.
    """
    doc = HajiDocument.objects.select_related('haji').get(pk=doc_id)

    # Avoid unnecessary reprocessing for unchanged already-completed files unless forced
    if not force and doc.ocr_status in (HajiDocument.OCR_COMPLETED, HajiDocument.OCR_NEEDS_REVIEW):
        latest = doc.latest_extraction
        if latest:
            return latest

    doc.processing_status = HajiDocument.PROC_PROCESSING
    doc.ocr_status = HajiDocument.OCR_PROCESSING
    doc.ocr_error = ''
    doc.save(update_fields=['processing_status', 'ocr_status', 'ocr_error'])

    provider = get_ocr_provider(provider_name=provider_name)

    try:
        page_images, embedded_lines = load_document_images_and_text(doc.file.path, doc.mime_type)
        all_lines: list[OCRLine] = [OCRLine(text=t, confidence=0.92) for t in embedded_lines]

        if not all_lines:
            for img_bgr in page_images:
                pass1 = provider.extract_lines(img_bgr)
                if len(pass1) < 3:
                    enhanced = build_enhanced_variant(img_bgr)
                    pass2 = provider.extract_lines(enhanced)
                    if len(pass2) >= len(pass1):
                        pass1 = pass2
                all_lines.extend(pass1)

        if not all_lines:
            raise ValueError('No readable text could be detected in the uploaded document.')

        detected_type = detect_document_type(all_lines, fallback_type=doc.document_type)
        if auto_detect or doc.document_type not in HajiDocument.OCR_DOCUMENT_TYPES:
            effective_type = detected_type if detected_type in EXTRACTOR_DISPATCH else doc.document_type
            if effective_type in HajiDocument.OCR_DOCUMENT_TYPES and doc.document_type != effective_type:
                doc.document_type = effective_type
                doc.save(update_fields=['document_type'])
        else:
            effective_type = doc.document_type

        extractor_fn = EXTRACTOR_DISPATCH.get(effective_type)
        if extractor_fn:
            fields, confs, full_addr = extractor_fn(all_lines)
        else:
            fields, confs, full_addr = {}, {}, ''

        if fields.get('passport_number'):
            cleaned_pp = re.sub(r'\s+', '', str(fields['passport_number'])).upper()
            try:
                fields['passport_number'] = normalize_passport(
                    cleaned_pp,
                    country=fields.get('nationality') or 'India',
                )
            except Exception:
                fields['passport_number'] = cleaned_pp

        safe_json, sensitive_json = _mask_sensitive_for_json(fields)

        confidence_meta = {}
        for k, val in safe_json.items():
            confidence_meta[k] = {
                'confidence': float(confs.get(k, 0.75)),
                'source_document': doc.get_document_type_display(),
                'source_doc_id': doc.pk,
                'status': 'AMBER',
            }

        # Preserve prior VERIFIED/CONFIRMED extractions; only mark unverified prior active extractions inactive
        doc.extractions.filter(is_active=True).exclude(
            verification_status__in=(
                DocumentExtraction.VERIFY_VERIFIED,
                DocumentExtraction.VERIFY_CONFIRMED,
                DocumentExtraction.VERIFY_CORRECTED_MANUALLY,
            )
        ).update(is_active=False)

        extraction = DocumentExtraction(
            document=doc,
            detected_document_type=detected_type,
            provider_name=provider.provider_name,
            extracted_data=safe_json,
            confidence_data=confidence_meta,
            full_extracted_address=full_addr,
            verification_status=DocumentExtraction.VERIFY_PENDING_REVIEW,
            is_active=True,
        )
        extraction.set_sensitive_data(sensitive_json)
        extraction.save()
        sync_field_extractions(doc, extraction, safe_json, confs)

        has_fields = bool(safe_json or full_addr)
        doc.processing_status = HajiDocument.PROC_NEEDS_REVIEW if has_fields else HajiDocument.PROC_FAILED
        doc.ocr_status = HajiDocument.OCR_NEEDS_REVIEW if has_fields else HajiDocument.OCR_FAILED
        if not has_fields:
            doc.ocr_error = 'OCR ran but could not identify target fields automatically. Please enter manually.'
        doc.save(update_fields=['processing_status', 'ocr_status', 'ocr_error'])

        logger.info(
            'OCR completed for doc_id=%s type=%s detected=%s provider=%s fields_count=%s',
            doc.pk,
            doc.document_type,
            detected_type,
            provider.provider_name,
            len(safe_json),
        )
        return extraction

    except Exception as exc:
        err_msg = str(exc)[:400] or 'OCR processing failed.'
        doc.processing_status = HajiDocument.PROC_FAILED
        doc.ocr_status = HajiDocument.OCR_FAILED
        doc.ocr_error = err_msg
        doc.save(update_fields=['processing_status', 'ocr_status', 'ocr_error'])

        doc.extractions.filter(is_active=True).exclude(
            verification_status=DocumentExtraction.VERIFY_VERIFIED
        ).update(is_active=False)
        DocumentExtraction.objects.create(
            document=doc,
            detected_document_type=doc.document_type,
            provider_name=provider.provider_name,
            extracted_data={},
            confidence_data={},
            verification_status=DocumentExtraction.VERIFY_FAILED,
            is_active=True,
        )
        logger.warning('OCR failed for doc_id=%s type=%s: %s', doc.pk, doc.document_type, err_msg)
        return None
