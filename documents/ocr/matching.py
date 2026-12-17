"""Smart Haji Matching across current tenant DB using Passport, PAN, Aadhaar, Reg No, and Name cues."""
import re
from django.db.models import Q
from django.urls import reverse

from hajis.models import Haji, HajiFlightTicket, HajiTravelInsurance, HajiVisa
from hajis.validators import (
    compute_sensitive_hash,
    normalize_aadhaar,
    normalize_pan,
    normalize_passport,
)


def find_matching_hajis(fields: dict, current_haji=None, limit: int = 8) -> dict:
    """
    Search active Hajis in the current tenant database for probable matches.
    Never attaches automatically to uncertain matches; highlights exact vs ambiguous candidates.
    """
    if not fields and not current_haji:
        return {
            'candidates': [],
            'proposed_haji_id': None,
            'is_uncertain': True,
            'message': 'No identifying fields were extracted yet. Select a Haji manually if needed.',
        }

    scored: dict[int, dict] = {}

    def _add_hit(haji_obj: Haji, score: float, reason: str, exact: bool):
        entry = scored.get(haji_obj.pk)
        if not entry:
            entry = {
                'id': haji_obj.pk,
                'serial': haji_obj.formatted_serial,
                'display_name': haji_obj.display_name,
                'city': haji_obj.city or '',
                'detail_url': reverse('hajis:detail', kwargs={'pk': haji_obj.pk}),
                'confidence': score,
                'match_reasons': [],
                'exact': exact,
            }
            scored[haji_obj.pk] = entry
        entry['confidence'] = max(entry['confidence'], score)
        entry['exact'] = entry['exact'] or exact
        if reason not in entry['match_reasons']:
            entry['match_reasons'].append(reason)

    # 1. Exact Passport Number match
    raw_pp = (fields.get('passport_number') or '').strip()
    if raw_pp:
        clean_pp = re.sub(r'\s+', '', raw_pp).upper()
        try:
            norm_pp = normalize_passport(clean_pp, country=fields.get('nationality') or 'India')
        except Exception:
            norm_pp = clean_pp
        pp_hash = compute_sensitive_hash(norm_pp)
        for h in Haji.objects.filter(Q(passport_hash=pp_hash) | Q(passport_number__iexact=norm_pp))[:5]:
            _add_hit(h, 0.99, 'Passport Number exact match', True)

    # 2. Exact PAN Number match
    raw_pan = (fields.get('pan_number') or '').strip()
    if raw_pan:
        try:
            norm_pan = normalize_pan(raw_pan)
            pan_h = compute_sensitive_hash(norm_pan)
            for h in Haji.objects.filter(Q(pan_hash=pan_h) | Q(pan_number__iexact=norm_pan))[:5]:
                _add_hit(h, 0.98, 'PAN Number exact match', True)
        except Exception:
            pass

    # 3. Exact Aadhaar Number match
    raw_aad = (fields.get('aadhaar_number') or '').strip()
    if raw_aad and not raw_aad.upper().startswith('X'):
        try:
            norm_a = normalize_aadhaar(raw_aad)
            a_h = compute_sensitive_hash(norm_a)
            for h in Haji.objects.filter(aadhaar_hash=a_h)[:5]:
                _add_hit(h, 0.98, 'Aadhaar Number exact match', True)
        except Exception:
            pass

    # 4. Registration Number / Serial Number match (e.g. HAJ-0005 or 5)
    raw_reg = (fields.get('registration_number') or '').strip()
    if raw_reg:
        m_num = re.search(r'(\d+)$', raw_reg)
        if m_num:
            serial_val = int(m_num.group(1))
            for h in Haji.objects.filter(serial_number=serial_val)[:3]:
                _add_hit(h, 0.96, f'Registration {h.formatted_serial} match', True)

    # 5. Existing reference matches (Visa, PNR, Policy, File Refs)
    if fields.get('visa_number'):
        for v in HajiVisa.objects.select_related('haji').filter(
            visa_number__iexact=fields['visa_number'].strip(),
            haji__is_deleted=False,
        )[:3]:
            _add_hit(v.haji, 0.94, 'Existing Visa record reference', True)

    if fields.get('pnr'):
        for t in HajiFlightTicket.objects.select_related('haji').filter(
            pnr__iexact=fields['pnr'].strip(),
            haji__is_deleted=False,
        )[:3]:
            _add_hit(t.haji, 0.94, 'Existing Flight PNR reference', True)

    if fields.get('policy_number'):
        for ins in HajiTravelInsurance.objects.select_related('haji').filter(
            policy_number__iexact=fields['policy_number'].strip(),
            haji__is_deleted=False,
        )[:3]:
            _add_hit(ins.haji, 0.94, 'Existing Insurance Policy reference', True)

    # 6. Name-based candidate matching (flagged uncertain when name-only or multiple hits)
    name_cands = [
        fields.get('passport_holder_name'),
        fields.get('visa_holder_name'),
        fields.get('passenger_name'),
        fields.get('policy_holder_name'),
        fields.get('haji_name'),
        fields.get('pan_holder_name'),
        fields.get('aadhaar_holder_name'),
        ' '.join(p for p in (fields.get('full_name', ''), fields.get('surname', '')) if p).strip(),
    ]
    raw_name = next((n.strip() for n in name_cands if n and n.strip()), '')
    if raw_name:
        tokens = [t for t in re.split(r'\s+', raw_name) if len(t) >= 2]
        if tokens:
            q = Q()
            for tok in tokens[:3]:
                q &= (Q(full_name__icontains=tok) | Q(surname__icontains=tok) | Q(given_name__icontains=tok))
            for h in Haji.objects.filter(q)[:limit]:
                same_dob = bool(fields.get('date_of_birth') and h.date_of_birth and h.date_of_birth.isoformat() == fields['date_of_birth'])
                _add_hit(
                    h,
                    0.91 if same_dob else 0.72,
                    'Name + DOB match' if same_dob else 'Name similarity match',
                    same_dob,
                )

    candidates = sorted(scored.values(), key=lambda c: (-c['confidence'], c['id']))[:limit]
    exact_hits = [c for c in candidates if c['exact']]

    if len(exact_hits) == 1:
        top = exact_hits[0]
        return {
            'candidates': candidates,
            'proposed_haji_id': top['id'],
            'is_uncertain': False,
            'message': f"Proposed match: {top['serial']} — {top['display_name']} ({', '.join(top['match_reasons'])}).",
        }
    if len(candidates) > 1:
        return {
            'candidates': candidates,
            'proposed_haji_id': None,
            'is_uncertain': True,
            'message': f'Multiple probable Hajis matched ({len(candidates)}). Please verify and select the exact Haji below.',
        }
    if len(candidates) == 1:
        only = candidates[0]
        return {
            'candidates': candidates,
            'proposed_haji_id': only['id'],
            'is_uncertain': True,
            'message': f"Possible match by name only: {only['serial']} — {only['display_name']}. Confirm manually before attaching.",
        }
    return {
        'candidates': [],
        'proposed_haji_id': current_haji.pk if current_haji else None,
        'is_uncertain': False,
        'message': 'No automatic Haji match found in this company. Select a Haji manually or leave unassigned.',
    }
