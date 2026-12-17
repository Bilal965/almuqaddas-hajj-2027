"""Background task dispatching for OCR processing (Celery + ThreadPool fallback + sync mode)."""
from concurrent.futures import ThreadPoolExecutor
import logging
from django.conf import settings
from django.db import connections

from platform_core.database_management import ensure_tenant_connection
from platform_core.models import Company
from tenant_core.state import get_current_tenant, use_tenant
from .ocr.pipeline import run_document_ocr

logger = logging.getLogger('crm')

_OCR_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix='crm_ocr')


def _run_ocr_for_company(company_id: int, doc_id: int, force: bool = False, auto_detect: bool = False):
    """Execute OCR inside the caller's exact isolated tenant database context."""
    try:
        company = Company.objects.using('default').select_related('db_config').get(pk=company_id)
        alias = ensure_tenant_connection(company)
        with use_tenant(company, alias):
            run_document_ocr(doc_id, force=force, auto_detect=auto_detect)
    except Exception as exc:
        logger.warning('Background OCR worker error company_id=%s doc_id=%s: %s', company_id, doc_id, exc)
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

    @shared_task(bind=True, max_retries=2)
    def process_document_ocr_celery_task(self, company_id: int, doc_id: int, force: bool = False, auto_detect: bool = False):
        _run_ocr_for_company(company_id, doc_id, force=force, auto_detect=auto_detect)


def dispatch_document_ocr(doc_id: int, force: bool = False, sync: bool | None = None, auto_detect: bool = False):
    """
    Dispatch document OCR using:
    1) Synchronous execution if explicitly requested or OCR_ASYNC_ENABLED=False.
    2) Celery task if CELERY_BROKER_URL and celery are configured.
    3) Built-in ThreadPoolExecutor background worker retaining active tenant context.
    """
    company = get_current_tenant()
    if company is None:
        return 'sync' if run_document_ocr(doc_id, force=force, auto_detect=auto_detect) else 'failed'

    async_enabled = getattr(settings, 'OCR_ASYNC_ENABLED', True) if sync is None else (not sync)
    if not async_enabled:
        run_document_ocr(doc_id, force=force, auto_detect=auto_detect)
        return 'sync'

    broker_url = getattr(settings, 'CELERY_BROKER_URL', '').strip()
    if shared_task is not None and broker_url:
        process_document_ocr_celery_task.delay(company.pk, doc_id, force=force, auto_detect=auto_detect)
        return 'celery'

    _OCR_EXECUTOR.submit(_run_ocr_for_company, company.pk, doc_id, force, auto_detect)
    return 'thread'
