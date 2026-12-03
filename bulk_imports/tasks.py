"""Background task dispatch for bulk imports (Celery + ThreadPoolExecutor retaining tenant DB context)."""
from concurrent.futures import ThreadPoolExecutor
import logging
from typing import Optional

from django.conf import settings
from django.db import connections

from platform_core.database_management import ensure_tenant_connection
from platform_core.models import Company
from tenant_core.state import get_current_tenant, use_tenant

from .importer import execute_bulk_import_batch

logger = logging.getLogger('crm')

_IMPORT_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix='crm_bulk_import')


def _run_bulk_import_for_company(company_id: int, batch_id: int, actor_user_id: Optional[int] = None):
    try:
        company = Company.objects.using('default').select_related('db_config').get(pk=company_id)
        alias = ensure_tenant_connection(company)
        with use_tenant(company, alias):
            execute_bulk_import_batch(batch_id, actor_user_id=actor_user_id)
    except Exception as exc:
        logger.warning('Background bulk import error company_id=%s batch_id=%s: %s', company_id, batch_id, exc)
    finally:
        for conn in connections.all():
            try:
                conn.close_if_unusable_or_obsolete()
            except Exception:
                pass


try:
    from celery import shared_task
except ImportError:
    shared_task = None


if shared_task is not None:

    @shared_task(bind=True, max_retries=1)
    def execute_bulk_import_celery_task(self, company_id: int, batch_id: int, actor_user_id: Optional[int] = None):
        _run_bulk_import_for_company(company_id, batch_id, actor_user_id=actor_user_id)


def dispatch_bulk_import(batch, actor_user_id: Optional[int] = None, force_sync: bool = False) -> str:
    """
    Run import synchronously for small batches or when BULK_IMPORT_SYNC is True,
    otherwise dispatch via Celery (if configured) or ThreadPoolExecutor preserving tenant DB.
    """
    company = get_current_tenant()
    sync_mode = bool(
        force_sync
        or getattr(settings, 'BULK_IMPORT_SYNC', False)
        or (batch.ready_count <= int(getattr(settings, 'BULK_IMPORT_ASYNC_THRESHOLD', 25)))
        or company is None
    )
    if sync_mode or company is None:
        execute_bulk_import_batch(batch.pk, actor_user_id=actor_user_id)
        return 'sync'

    broker = getattr(settings, 'CELERY_BROKER_URL', '') or ''
    if shared_task is not None and broker:
        try:
            execute_bulk_import_celery_task.delay(company.pk, batch.pk, actor_user_id=actor_user_id)
            return 'celery'
        except Exception as exc:
            logger.warning('Celery bulk import dispatch failed, falling back to thread worker: %s', exc)

    _IMPORT_EXECUTOR.submit(_run_bulk_import_for_company, company.pk, batch.pk, actor_user_id)
    return 'thread'
