"""Helper utilities for recording audit log entries and computing field diffs."""
import logging
from decimal import Decimal
from datetime import date, datetime
from audit.middleware import get_client_ip, get_current_request
from audit.models import AuditLog

logger = logging.getLogger('crm')


def _serialize_value(val):
    if val is None:
        return None
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    return str(val)


def compute_model_diff(instance, old_data, fields):
    """Compare old dictionary values against updated model instance fields."""
    changes = {}
    for field in fields:
        old_val = _serialize_value(old_data.get(field))
        new_val = _serialize_value(getattr(instance, field, None))
        if old_val != new_val:
            changes[field] = {'old': old_val, 'new': new_val}
    return changes


def log_audit_event(
    action,
    model_name,
    object_id='',
    object_repr='',
    user=None,
    changes=None,
    notes='',
    request=None,
):
    """Persist an AuditLog record safely without crashing primary business workflows."""
    req = request or get_current_request()
    actor = user
    if actor is None and req is not None and getattr(req, 'user', None) and req.user.is_authenticated:
        actor = req.user

    username_snapshot = ''
    if actor is not None:
        username_snapshot = getattr(actor, 'username', '') or str(actor)

    ip_address = get_client_ip(req)
    user_agent = ''
    if req is not None:
        user_agent = (req.META.get('HTTP_USER_AGENT') or '')[:255]

    try:
        AuditLog.objects.create(
            user=actor if (actor and getattr(actor, 'pk', None)) else None,
            username_snapshot=username_snapshot,
            action=action,
            model_name=model_name,
            object_id=str(object_id) if object_id != '' else '',
            object_repr=(object_repr or '')[:255],
            changes=changes or {},
            notes=notes or '',
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except Exception as exc:
        logger.exception('Failed to write audit log (%s %s): %s', action, model_name, exc)
