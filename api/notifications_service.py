"""Role-filtered, tenant-isolated notification & Expo Push delivery service.

SECURITY INVARIANT: Never put full Passport, PAN, Aadhaar numbers, or unmasked
payment details into notification titles/bodies or push payloads.
"""
import json
import logging
import urllib.request
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import DevicePushToken, MobileNotification, NotificationPreference

logger = logging.getLogger('crm')

EXPO_PUSH_ENDPOINT = 'https://exp.host/--/api/v2/push/send'

EVENT_TO_PREF_FIELD = {
    MobileNotification.EVENT_HAJI_ASSIGNED: 'haji_updates',
    MobileNotification.EVENT_PAYMENT_RECEIVED: 'payment_alerts',
    MobileNotification.EVENT_PAYMENT_PENDING: 'payment_alerts',
    MobileNotification.EVENT_UPCOMING_DEPARTURE: 'departure_alerts',
    MobileNotification.EVENT_PASSPORT_EXPIRY: 'document_expiry_alerts',
    MobileNotification.EVENT_VISA_EXPIRY: 'document_expiry_alerts',
    MobileNotification.EVENT_INSURANCE_EXPIRY: 'document_expiry_alerts',
    MobileNotification.EVENT_AGREEMENT_UPLOADED: 'agreement_alerts',
    MobileNotification.EVENT_WELCOME_KIT_DELIVERED: 'welcome_kit_alerts',
}


def _eligible_users_for_event(event_type: str):
    User = get_user_model()
    qs = User.objects.filter(is_active=True)
    if event_type in (
        MobileNotification.EVENT_PAYMENT_RECEIVED,
        MobileNotification.EVENT_PAYMENT_PENDING,
    ):
        roles = [
            User.ROLE_COMPANY_ADMIN,
            User.ROLE_SUPER_ADMIN,
            User.ROLE_MANAGER,
            User.ROLE_ACCOUNTS_STAFF,
        ]
    elif event_type in (
        MobileNotification.EVENT_WELCOME_KIT_DELIVERED,
        MobileNotification.EVENT_UPCOMING_DEPARTURE,
        MobileNotification.EVENT_VISA_EXPIRY,
        MobileNotification.EVENT_INSURANCE_EXPIRY,
    ):
        roles = [
            User.ROLE_COMPANY_ADMIN,
            User.ROLE_SUPER_ADMIN,
            User.ROLE_MANAGER,
            User.ROLE_BOOKING_STAFF,
            User.ROLE_OPERATIONS_STAFF,
        ]
    elif event_type in (
        MobileNotification.EVENT_HAJI_ASSIGNED,
        MobileNotification.EVENT_PASSPORT_EXPIRY,
        MobileNotification.EVENT_AGREEMENT_UPLOADED,
    ):
        roles = [
            User.ROLE_COMPANY_ADMIN,
            User.ROLE_SUPER_ADMIN,
            User.ROLE_MANAGER,
            User.ROLE_BOOKING_STAFF,
        ]
    else:
        return qs
    return qs.filter(role__in=roles)


def send_expo_push_messages(messages: list[dict]) -> int:
    """Deliver batched Expo push notifications safely; non-blocking & failure-tolerant."""
    if not messages:
        return 0
    headers = {
        'Accept': 'application/json',
        'Accept-Encoding': 'gzip, deflate',
        'Content-Type': 'application/json',
    }
    token = getattr(settings, 'EXPO_PUSH_ACCESS_TOKEN', '')
    if token:
        headers['Authorization'] = f'Bearer {token}'
    payload = json.dumps(messages[:100]).encode('utf-8')
    req = urllib.request.Request(EXPO_PUSH_ENDPOINT, data=payload, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if 200 <= resp.status < 300:
                return len(messages[:100])
    except Exception as exc:
        logger.warning('Expo push delivery failed: %s', exc)
    return 0


def dispatch_role_notification(
    *,
    event_type: str,
    title: str,
    body: str,
    deep_link: str = '',
    haji_id: int | None = None,
    resource_type: str = '',
    resource_id: int | None = None,
    exclude_user_id: int | None = None,
    send_push: bool = True,
) -> int:
    """Persist tenant notifications for role-authorized users and send push if opted-in."""
    recipients = list(_eligible_users_for_event(event_type))
    if not recipients:
        return 0

    pref_field = EVENT_TO_PREF_FIELD.get(event_type)
    now = timezone.now()
    created_items = []
    push_payloads = []

    for user in recipients:
        if exclude_user_id and user.pk == exclude_user_id:
            continue
        pref = NotificationPreference.get_for_user(user)
        notif = MobileNotification.objects.create(
            recipient=user,
            event_type=event_type,
            title=title[:160],
            body=body[:500],
            deep_link=deep_link[:255],
            haji_id=haji_id,
            resource_type=resource_type[:40],
            resource_id=resource_id,
        )
        created_items.append(notif)

        wants_push = pref.push_enabled and (getattr(pref, pref_field, True) if pref_field else True)
        if send_push and wants_push:
            tokens = list(
                DevicePushToken.objects.filter(user=user, is_active=True).values_list('expo_push_token', flat=True)
            )
            for expo_token in tokens:
                if expo_token.startswith('ExponentPushToken[') or expo_token.startswith('ExpoPushToken['):
                    push_payloads.append(
                        {
                            'to': expo_token,
                            'sound': 'default',
                            'title': title[:120],
                            'body': body[:240],
                            'data': {
                                'notification_id': notif.pk,
                                'event_type': event_type,
                                'deep_link': deep_link,
                                'haji_id': haji_id,
                                'resource_type': resource_type,
                                'resource_id': resource_id,
                            },
                        }
                    )
                    notif.pushed_at = now
                    notif.save(update_fields=['pushed_at'])

    if push_payloads and not getattr(settings, 'TESTING', False):
        send_expo_push_messages(push_payloads)

    return len(created_items)
