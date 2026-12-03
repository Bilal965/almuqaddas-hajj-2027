"""Modular OCR package supporting RapidOCR (PaddleOCR ONNX), Tesseract, Document AI, and PDF/image preprocessing."""
from .providers import BaseOCRProvider, OCRLine, get_ocr_provider
from .pipeline import check_ocr_duplicates, run_document_ocr

__all__ = [
    'BaseOCRProvider',
    'OCRLine',
    'get_ocr_provider',
    'check_ocr_duplicates',
    'run_document_ocr',
]
