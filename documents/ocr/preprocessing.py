"""Secure file validation, OpenCV preprocessing, EXIF normalization, and PyMuPDF PDF rendering."""
import io
import os
import shlex
import subprocess
import tempfile
import cv2
import numpy as np
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps


EICAR_SIGNATURE = b'X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'


def scan_file_safety(raw_bytes: bytes, filename: str = ''):
    """Reject obvious executable/script/EICAR payloads and invoke optional configured AV scanner."""
    if not raw_bytes:
        raise ValidationError('Uploaded file is empty.')
    if raw_bytes.startswith(b'MZ') or raw_bytes.startswith(b'\x7fELF') or EICAR_SIGNATURE in raw_bytes:
        raise ValidationError('Security check blocked a potentially unsafe file.')

    scan_cmd = getattr(settings, 'MALWARE_SCAN_COMMAND', '').strip()
    if scan_cmd:
        with tempfile.TemporaryDirectory(prefix='crm_av_') as tmp_dir:
            tmp_path = os.path.join(tmp_dir, os.path.basename(filename or 'upload.bin'))
            with open(tmp_path, 'wb') as fh:
                fh.write(raw_bytes)
            cmd = shlex.split(scan_cmd) + [tmp_path]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode != 0:
                raise ValidationError('Malware scanner flagged the uploaded file.')


def _upscale_if_small(img_bgr: np.ndarray, min_width: int = 1100) -> np.ndarray:
    h, w = img_bgr.shape[:2]
    if w < min_width and w > 0:
        scale = min_width / float(w)
        new_w = int(round(w * scale))
        new_h = int(round(h * scale))
        return cv2.resize(img_bgr, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
    return img_bgr


def build_enhanced_variant(img_bgr: np.ndarray) -> np.ndarray:
    """Apply contrast normalization (CLAHE), denoising, and mild sharpening for noisy scans."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    denoised = cv2.bilateralFilter(gray, 5, 45, 45)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)
    blur = cv2.GaussianBlur(enhanced, (0, 0), 1.2)
    sharpened = cv2.addWeighted(enhanced, 1.4, blur, -0.4, 0)
    return cv2.cvtColor(sharpened, cv2.COLOR_GRAY2BGR)


def load_document_images_and_text(file_path: str, mime_type: str, max_pages: int = 4) -> tuple[list[np.ndarray], list[str]]:
    """
    Safely load PDF or image into BGR OpenCV arrays inside an isolated temp context.
    Returns (page_images_bgr, embedded_pdf_text_lines).
    """
    images: list[np.ndarray] = []
    embedded_lines: list[str] = []

    with open(file_path, 'rb') as fh:
        raw_bytes = fh.read()
    scan_file_safety(raw_bytes, filename=os.path.basename(file_path))

    with tempfile.TemporaryDirectory(prefix='crm_ocr_'):
        if mime_type == 'application/pdf' or file_path.lower().endswith('.pdf'):
            import pymupdf

            doc = pymupdf.open(stream=raw_bytes, filetype='pdf')
            try:
                for page_idx in range(min(len(doc), max_pages)):
                    page = doc[page_idx]
                    page_text = page.get_text('text') or ''
                    for ln in page_text.splitlines():
                        cleaned = ln.strip()
                        if cleaned:
                            embedded_lines.append(cleaned)
                    pix = page.get_pixmap(dpi=220, alpha=False)
                    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
                    images.append(_upscale_if_small(bgr))
            finally:
                doc.close()
        else:
            pil_img = Image.open(io.BytesIO(raw_bytes))
            pil_img = ImageOps.exif_transpose(pil_img)
            if pil_img.mode != 'RGB':
                pil_img = pil_img.convert('RGB')
            arr = np.array(pil_img)
            bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
            images.append(_upscale_if_small(bgr))

    return images, embedded_lines
