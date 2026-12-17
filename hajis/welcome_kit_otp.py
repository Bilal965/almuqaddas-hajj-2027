"""Transactional Welcome Kit OTP generation, SMS dispatch, verification, rate limiting, and audit logging."""
from datetime import timedelta
import logging
import secrets
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import CompanySettings
from audit.utils import log_audit_event
from hajis.models import (
    Haji,
    WelcomeKitAuditLog,
    WelcomeKitHandover,
    WelcomeKitOTPAttempt,
)
from hajis.sms import get_sms_provider
from hajis.validators import normalize_phone_number
from tenant_core.state import get_current_tenant

logger = logging.getLogger('crm')


def mask_mobile_number(mobile: str) -> str:
    """Return a privacy-safe masked mobile string (e.g. +91XXXXXX3210 or XXXXXX3210)."""
    raw = (mobile or '').strip()
    if not raw:
        return ''
    digits = ''.join(ch for ch in raw if ch.isdigit())
    if len(digits) <= 4:
        return 'X' * len(digits)
    last4 = digits[-4:]
    if raw.startswith('+') and len(digits) > 10:
        cc = raw[: len(raw) - 10]
        return f'{cc}XXXXXX{last4}'
    return f'{"X" * max(4, len(digits) - 4)}{last4}'


def _get_otp_config():
    cfg = CompanySettings.get_solo()
    return {
        'expiry_minutes': max(1, int(cfg.welcome_kit_otp_expiry_minutes or 5)),
        'max_attempts': max(1, int(cfg.welcome_kit_otp_max_attempts or 5)),
        'cooldown_seconds': max(10, int(cfg.welcome_kit_otp_resend_cooldown_seconds or 45)),
        'rate_window_minutes': max(5, int(cfg.welcome_kit_otp_rate_limit_window_minutes or 60)),
        'max_requests_window': max(1, int(cfg.welcome_kit_otp_max_requests_per_window or 5)),
        'sender_id': (cfg.welcome_kit_sms_sender_id or '').strip(),
        'template_id': (cfg.welcome_kit_sms_template_id or '').strip(),
        'company_name': cfg.short_name or cfg.company_name or 'Al-Muqaddas CRM',
    }


def _tenant_meta():
    company = get_current_tenant()
    return (company.pk if company else None), (company.slug if company else '')


def get_registered_haji_mobile_e164(haji: Haji) -> str:
    """Resolve and validate the Haji's registered database mobile number; never trusts user-submitted numbers."""
    raw = (haji.contact_number or '').strip() or (haji.normalized_contact or '').strip()
    if not raw:
        raise ValidationError('This Haji does not have a registered mobile number. Update the profile first.')
    return normalize_phone_number(raw, default_country=haji.country or 'India')


def _audit(
    *,
    handover: WelcomeKitHandover,
    haji: Haji,
    actor,
    event_type: str,
    otp_attempt: WelcomeKitOTPAttempt | None = None,
    sms_provider: str = '',
    sms_reference_id: str = '',
    details: str = '',
    ip_address: str | None = None,
    request=None,
):
    tid, tslug = _tenant_meta()
    WelcomeKitAuditLog.objects.create(
        handover=handover,
        haji=haji,
        otp_attempt=otp_attempt,
        actor=actor,
        tenant_id=handover.tenant_id or tid,
        tenant_slug=handover.tenant_slug or tslug,
        event_type=event_type,
        masked_mobile=handover.masked_mobile,
        handover_status=handover.handover_status,
        otp_status=handover.otp_status,
        sms_provider=sms_provider,
        sms_reference_id=sms_reference_id,
        details=details,
        ip_address=ip_address,
    )
    log_audit_event(
        action='WELCOME_KIT_OTP',
        model_name='WelcomeKitHandover',
        object_id=handover.pk,
        object_repr=f'{haji.formatted_serial} - {haji.display_name}',
        notes=f'{event_type}: {details}'[:250],
        request=request,
    )


def get_or_init_handover(haji: Haji) -> WelcomeKitHandover:
    tid, tslug = _tenant_meta()
    masked = ''
    try:
        masked = mask_mobile_number(get_registered_haji_mobile_e164(haji))
    except ValidationError:
        masked = mask_mobile_number(haji.contact_number or '')

    handover, created = WelcomeKitHandover.objects.get_or_create(
        haji=haji,
        defaults={
            'tenant_id': tid,
            'tenant_slug': tslug,
            'handover_status': (
                WelcomeKitHandover.STATUS_DELIVERED if haji.welcome_kit_received else WelcomeKitHandover.STATUS_NOT_ISSUED
            ),
            'otp_status': WelcomeKitHandover.OTP_VERIFIED if haji.welcome_kit_received else WelcomeKitHandover.OTP_NONE,
            'masked_mobile': masked,
        },
    )
    if masked and handover.masked_mobile != masked:
        handover.masked_mobile = masked
        handover.save(update_fields=['masked_mobile', 'updated_at'])
    return handover


def request_welcome_kit_otp(haji: Haji, user, *, ip_address: str | None = None, is_resend: bool = False, request=None) -> dict:
    """
    Generate a cryptographically random 6-digit OTP, store ONLY its hash, dispatch SMS via the real SMS provider,
    enforce cooldown + per-Haji/per-user rate limits, and transition state strictly upon SMS success.
    """
    mobile_e164 = get_registered_haji_mobile_e164(haji)
    masked_mobile = mask_mobile_number(mobile_e164)
    cfg = _get_otp_config()
    now = timezone.now()
    tid, tslug = _tenant_meta()

    with transaction.atomic():
        get_or_init_handover(haji)
        handover = WelcomeKitHandover.objects.select_for_update().get(haji=haji)

        if handover.handover_status == WelcomeKitHandover.STATUS_DELIVERED or haji.welcome_kit_received:
            raise ValidationError('Welcome Kit has already been delivered and verified for this Haji.')

        # 1. Cooldown check against most recent successfully-sent attempt for this Haji
        last_sent = (
            WelcomeKitOTPAttempt.objects.filter(
                haji=haji,
                status=WelcomeKitOTPAttempt.STATUS_SENT,
            )
            .order_by('-requested_at', '-id')
            .first()
        )
        if last_sent:
            elapsed = (now - last_sent.requested_at).total_seconds()
            if elapsed < cfg['cooldown_seconds']:
                wait_sec = int(cfg['cooldown_seconds'] - elapsed) + 1
                raise ValidationError(f'Please wait {wait_sec}s before requesting another OTP.')

        # 2. Sliding-window rate limit per Haji & per authenticated staff user
        window_start = now - timedelta(minutes=cfg['rate_window_minutes'])
        haji_recent_count = WelcomeKitOTPAttempt.objects.filter(
            haji=haji,
            requested_at__gte=window_start,
        ).exclude(status=WelcomeKitOTPAttempt.STATUS_SMS_FAILED).count()
        if haji_recent_count >= cfg['max_requests_window']:
            _audit(
                handover=handover,
                haji=haji,
                actor=user,
                event_type=WelcomeKitAuditLog.EVENT_RATE_LIMITED,
                details=f'Haji OTP limit reached ({haji_recent_count}/{cfg["max_requests_window"]} in {cfg["rate_window_minutes"]}m).',
                ip_address=ip_address,
                request=request,
            )
            raise ValidationError(
                f'Maximum OTP request limit reached for this Haji ({cfg["max_requests_window"]} per {cfg["rate_window_minutes"]} minutes).'
            )

        user_recent_count = WelcomeKitOTPAttempt.objects.filter(
            requested_by=user,
            requested_at__gte=window_start,
        ).exclude(status=WelcomeKitOTPAttempt.STATUS_SMS_FAILED).count()
        if user_recent_count >= max(cfg['max_requests_window'] * 4, 20):
            _audit(
                handover=handover,
                haji=haji,
                actor=user,
                event_type=WelcomeKitAuditLog.EVENT_RATE_LIMITED,
                details='Staff user OTP dispatch rate limit reached.',
                ip_address=ip_address,
                request=request,
            )
            raise ValidationError('You have exceeded the hourly OTP dispatch limit. Please wait before sending more OTPs.')

        # 3. Invalidate all previous active/unconsumed OTPs before issuing a new one
        prev_active = WelcomeKitOTPAttempt.objects.filter(
            haji=haji,
            is_consumed=False,
            status=WelcomeKitOTPAttempt.STATUS_SENT,
        )
        prev_count = prev_active.count()
        if prev_count:
            prev_active.update(status=WelcomeKitOTPAttempt.STATUS_SUPERSEDED, is_consumed=True)
            _audit(
                handover=handover,
                haji=haji,
                actor=user,
                event_type=WelcomeKitAuditLog.EVENT_OTP_SUPERSEDED,
                details='Previous active OTP invalidated upon new OTP request.',
                ip_address=ip_address,
                request=request,
            )

        # 4. Cryptographically random 6-digit OTP; store salted hash ONLY
        otp_plain = f'{secrets.randbelow(1000000):06d}'
        otp_hash = make_password(otp_plain)
        expires_at = now + timedelta(minutes=cfg['expiry_minutes'])

        prior_resend_total = WelcomeKitOTPAttempt.objects.filter(haji=haji).count()
        attempt = WelcomeKitOTPAttempt.objects.create(
            handover=handover,
            haji=haji,
            requested_by=user,
            tenant_id=tid,
            tenant_slug=tslug,
            masked_mobile=masked_mobile,
            otp_hash=otp_hash,
            status=WelcomeKitOTPAttempt.STATUS_REQUESTED,
            expires_at=expires_at,
            max_attempts=cfg['max_attempts'],
            resend_count=prior_resend_total if (is_resend or prior_resend_total > 0) else 0,
        )
        handover.handover_status = WelcomeKitHandover.STATUS_OTP_REQUESTED
        handover.otp_status = WelcomeKitHandover.OTP_REQUESTED
        handover.masked_mobile = masked_mobile
        handover.save(update_fields=['handover_status', 'otp_status', 'masked_mobile', 'updated_at'])

        _audit(
            handover=handover,
            haji=haji,
            actor=user,
            otp_attempt=attempt,
            event_type=WelcomeKitAuditLog.EVENT_OTP_REQUESTED,
            details=f'OTP generated for {masked_mobile}; expires in {cfg["expiry_minutes"]}m.',
            ip_address=ip_address,
            request=request,
        )

        # 5. Dispatch real SMS via modular SMS provider (NEVER mark Sent if SMS provider fails!)
        provider = get_sms_provider()
        sms_res = provider.send_otp(
            mobile_e164=mobile_e164,
            otp=otp_plain,
            haji_name=haji.display_name,
            company_name=cfg['company_name'],
            expiry_minutes=cfg['expiry_minutes'],
            sender_id=cfg['sender_id'],
            template_id=cfg['template_id'],
        )
        # Immediately drop plaintext variable reference after provider call
        del otp_plain

        attempt.sms_provider = sms_res.provider_name
        attempt.sms_reference_id = sms_res.reference_id or ''
        attempt.sms_delivery_status = sms_res.delivery_status or ''

        if not sms_res.ok:
            attempt.status = WelcomeKitOTPAttempt.STATUS_SMS_FAILED
            attempt.is_consumed = True
            attempt.sms_error = (sms_res.error_message or 'SMS gateway rejected request.')[:400]
            attempt.save(
                update_fields=[
                    'status',
                    'is_consumed',
                    'sms_provider',
                    'sms_reference_id',
                    'sms_delivery_status',
                    'sms_error',
                ]
            )
            handover.otp_status = WelcomeKitHandover.OTP_SMS_FAILED
            if handover.handover_status == WelcomeKitHandover.STATUS_OTP_REQUESTED:
                handover.handover_status = WelcomeKitHandover.STATUS_NOT_ISSUED
            handover.save(update_fields=['handover_status', 'otp_status', 'updated_at'])

            _audit(
                handover=handover,
                haji=haji,
                actor=user,
                otp_attempt=attempt,
                event_type=WelcomeKitAuditLog.EVENT_SMS_FAILED,
                sms_provider=sms_res.provider_name,
                details=attempt.sms_error,
                ip_address=ip_address,
                request=request,
            )
            logger.warning(
                'Welcome Kit SMS OTP failed for haji_id=%s provider=%s err=%s',
                haji.pk,
                sms_res.provider_name,
                attempt.sms_error[:180],
            )
            raise ValidationError(f'SMS OTP delivery failed: {attempt.sms_error}')

        attempt.status = WelcomeKitOTPAttempt.STATUS_SENT
        attempt.save(
            update_fields=['status', 'sms_provider', 'sms_reference_id', 'sms_delivery_status']
        )
        handover.handover_status = WelcomeKitHandover.STATUS_VERIFICATION_PENDING
        handover.otp_status = WelcomeKitHandover.OTP_SENT
        handover.save(update_fields=['handover_status', 'otp_status', 'updated_at'])

        _audit(
            handover=handover,
            haji=haji,
            actor=user,
            otp_attempt=attempt,
            event_type=WelcomeKitAuditLog.EVENT_OTP_SENT,
            sms_provider=sms_res.provider_name,
            sms_reference_id=sms_res.reference_id,
            details=f'OTP delivered to {masked_mobile} via {sms_res.provider_name}.',
            ip_address=ip_address,
            request=request,
        )
        logger.info(
            'Welcome Kit SMS OTP dispatched for haji_id=%s masked=%s provider=%s ref=%s',
            haji.pk,
            masked_mobile,
            sms_res.provider_name,
            sms_res.reference_id,
        )

    return {
        'ok': True,
        'haji_id': haji.pk,
        'haji_name': haji.display_name,
        'masked_mobile': masked_mobile,
        'handover_status': handover.handover_status,
        'handover_status_label': handover.get_handover_status_display(),
        'otp_status': handover.otp_status,
        'otp_status_label': handover.get_otp_status_display(),
        'expires_at': expires_at.isoformat(),
        'expiry_seconds': cfg['expiry_minutes'] * 60,
        'cooldown_seconds': cfg['cooldown_seconds'],
        'max_attempts': cfg['max_attempts'],
        'provider': sms_res.provider_name,
        'reference_id': sms_res.reference_id,
    }


def verify_welcome_kit_otp(
    haji: Haji,
    otp_code: str,
    user,
    *,
    remarks: str = '',
    ip_address: str | None = None,
    request=None,
) -> dict:
    """
    Verify 6-digit OTP on the backend using server time and atomic row locking.
    Enforces single-use, attempt limits, expiry, and prevents replay or bypass.
    """
    cleaned_otp = ''.join(ch for ch in (otp_code or '') if ch.isdigit())
    if len(cleaned_otp) != 6:
        raise ValidationError('Enter the valid 6-digit numeric OTP.')

    now = timezone.now()
    with transaction.atomic():
        handover = WelcomeKitHandover.objects.select_for_update().filter(haji=haji).first()
        if not handover:
            raise ValidationError('No OTP has been requested for this Haji yet.')

        if handover.handover_status == WelcomeKitHandover.STATUS_DELIVERED or haji.welcome_kit_received:
            raise ValidationError('Welcome Kit is already marked Successfully Delivered. OTPs cannot be reused.')

        attempt = (
            WelcomeKitOTPAttempt.objects.select_for_update()
            .filter(haji=haji, status=WelcomeKitOTPAttempt.STATUS_SENT, is_consumed=False)
            .order_by('-requested_at', '-id')
            .first()
        )
        if not attempt:
            raise ValidationError('No active OTP found. Please request a new OTP.')

        # 1. Server-side expiry check (never trust client timer!)
        if now > attempt.expires_at:
            attempt.status = WelcomeKitOTPAttempt.STATUS_EXPIRED
            attempt.is_consumed = True
            attempt.save(update_fields=['status', 'is_consumed'])
            handover.handover_status = WelcomeKitHandover.STATUS_EXPIRED
            handover.otp_status = WelcomeKitHandover.OTP_EXPIRED
            handover.save(update_fields=['handover_status', 'otp_status', 'updated_at'])
            _audit(
                handover=handover,
                haji=haji,
                actor=user,
                otp_attempt=attempt,
                event_type=WelcomeKitAuditLog.EVENT_OTP_EXPIRED,
                details='OTP expired before verification.',
                ip_address=ip_address,
                request=request,
            )
            raise ValidationError('OTP Expired. Please request a new OTP.')

        # 2. Lockout check
        if attempt.failed_attempts >= attempt.max_attempts:
            attempt.status = WelcomeKitOTPAttempt.STATUS_FAILED
            attempt.is_consumed = True
            attempt.save(update_fields=['status', 'is_consumed'])
            handover.handover_status = WelcomeKitHandover.STATUS_FAILED
            handover.otp_status = WelcomeKitHandover.OTP_FAILED
            handover.save(update_fields=['handover_status', 'otp_status', 'updated_at'])
            raise ValidationError('Maximum verification attempts exceeded. Please request a new OTP.')

        # 3. Verify hashed OTP
        if not check_password(cleaned_otp, attempt.otp_hash):
            attempt.failed_attempts += 1
            attempt.last_attempt_at = now
            remaining = max(0, attempt.max_attempts - attempt.failed_attempts)
            fields_to_update = ['failed_attempts', 'last_attempt_at']

            if remaining == 0:
                attempt.status = WelcomeKitOTPAttempt.STATUS_FAILED
                attempt.is_consumed = True
                fields_to_update.extend(['status', 'is_consumed'])
                handover.handover_status = WelcomeKitHandover.STATUS_FAILED
                handover.otp_status = WelcomeKitHandover.OTP_FAILED
                handover.save(update_fields=['handover_status', 'otp_status', 'updated_at'])
                err_msg = 'Invalid OTP. Maximum attempts reached; please request a new OTP.'
            else:
                err_msg = f'Invalid OTP. {remaining} attempt(s) remaining.'

            attempt.save(update_fields=fields_to_update)
            _audit(
                handover=handover,
                haji=haji,
                actor=user,
                otp_attempt=attempt,
                event_type=WelcomeKitAuditLog.EVENT_VERIFICATION_FAILED,
                details=f'Invalid OTP attempt #{attempt.failed_attempts}/{attempt.max_attempts}.',
                ip_address=ip_address,
                request=request,
            )
            raise ValidationError(err_msg)

        # 4. Success: consume OTP atomically & complete handover!
        attempt.status = WelcomeKitOTPAttempt.STATUS_VERIFIED
        attempt.is_consumed = True
        attempt.verified_at = now
        attempt.last_attempt_at = now
        attempt.save(update_fields=['status', 'is_consumed', 'verified_at', 'last_attempt_at'])

        clean_remarks = (remarks or '').strip()
        handover.handover_status = WelcomeKitHandover.STATUS_DELIVERED
        handover.otp_status = WelcomeKitHandover.OTP_VERIFIED
        handover.handed_over_by = user
        handover.verified_at = now
        handover.delivered_at = now
        if clean_remarks:
            handover.remarks = clean_remarks
        handover.save(
            update_fields=[
                'handover_status',
                'otp_status',
                'handed_over_by',
                'verified_at',
                'delivered_at',
                'remarks',
                'updated_at',
            ]
        )

        # Sync existing Haji summary fields strictly inside the verified transaction
        haji.welcome_kit_received = True
        haji.welcome_kit_date = timezone.localdate(now)
        haji.welcome_kit_handed_by = user.display_name
        if clean_remarks:
            haji.welcome_kit_remarks = clean_remarks
        haji.updated_by = user
        haji.save(
            update_fields=[
                'welcome_kit_received',
                'welcome_kit_date',
                'welcome_kit_handed_by',
                'welcome_kit_remarks',
                'updated_by',
                'updated_at',
            ]
        )

        _audit(
            handover=handover,
            haji=haji,
            actor=user,
            otp_attempt=attempt,
            event_type=WelcomeKitAuditLog.EVENT_HANDOVER_DELIVERED,
            sms_provider=attempt.sms_provider,
            sms_reference_id=attempt.sms_reference_id,
            details=f'Welcome Kit Successfully Delivered to {handover.masked_mobile} (verified by {user.display_name}).',
            ip_address=ip_address,
            request=request,
        )

    return {
        'ok': True,
        'message': 'Welcome Kit Successfully Delivered!',
        'haji_id': haji.pk,
        'handover_status': handover.handover_status,
        'handover_status_label': handover.get_handover_status_display(),
        'otp_status': handover.otp_status,
        'otp_status_label': handover.get_otp_status_display(),
        'delivered_at': timezone.localtime(now).strftime('%d-%b-%Y %I:%M %p'),
        'handed_over_by': user.display_name,
    }


def authorize_offline_kit_exception(
    haji: Haji,
    admin_user,
    *,
    reason: str,
    remarks: str = '',
    ip_address: str | None = None,
    request=None,
) -> WelcomeKitHandover:
    """Separate Company-Admin-only exceptional offline handover workflow requiring mandatory audit reason."""
    if not admin_user.can_authorize_welcome_kit_exception:
        raise ValidationError('Only Company Admin can authorize an offline Welcome Kit handover exception.')

    clean_reason = (reason or '').strip()
    if len(clean_reason) < 10:
        raise ValidationError('A detailed reason (minimum 10 characters) is mandatory for an offline handover exception.')

    now = timezone.now()
    with transaction.atomic():
        get_or_init_handover(haji)
        handover = WelcomeKitHandover.objects.select_for_update().get(haji=haji)
        if handover.handover_status == WelcomeKitHandover.STATUS_DELIVERED or haji.welcome_kit_received:
            raise ValidationError('Welcome Kit has already been delivered for this Haji.')

        WelcomeKitOTPAttempt.objects.filter(
            haji=haji,
            is_consumed=False,
            status=WelcomeKitOTPAttempt.STATUS_SENT,
        ).update(status=WelcomeKitOTPAttempt.STATUS_SUPERSEDED, is_consumed=True)

        handover.handover_status = WelcomeKitHandover.STATUS_DELIVERED
        handover.otp_status = WelcomeKitHandover.OTP_VERIFIED
        handover.handed_over_by = admin_user
        handover.verified_at = now
        handover.delivered_at = now
        handover.is_exception_handover = True
        handover.exception_reason = clean_reason
        handover.exception_authorized_by = admin_user
        if remarks:
            handover.remarks = remarks.strip()
        handover.save()

        haji.welcome_kit_received = True
        haji.welcome_kit_date = timezone.localdate(now)
        haji.welcome_kit_handed_by = f'{admin_user.display_name} (Admin Exception)'
        if remarks:
            haji.welcome_kit_remarks = remarks.strip()
        haji.updated_by = admin_user
        haji.save(
            update_fields=[
                'welcome_kit_received',
                'welcome_kit_date',
                'welcome_kit_handed_by',
                'welcome_kit_remarks',
                'updated_by',
                'updated_at',
            ]
        )

        _audit(
            handover=handover,
            haji=haji,
            actor=admin_user,
            event_type=WelcomeKitAuditLog.EVENT_ADMIN_EXCEPTION,
            details=f'Offline handover exception authorized by {admin_user.display_name}. Reason: {clean_reason}',
            ip_address=ip_address,
            request=request,
        )

    return handover
