"""File upload validators enforcing extension, size, and magic-byte/content verification."""
import io
import os
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp'}
ALLOWED_DOCUMENT_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}

IMAGE_FORMAT_TO_MIME = {
    'JPEG': 'image/jpeg',
    'PNG': 'image/png',
    'WEBP': 'image/webp',
}


def validate_uploaded_file(uploaded_file, image_only=False):
    """
    Validates uploaded file extension, size, and true binary signature.
    Returns the verified MIME type string.
    """
    if not uploaded_file:
        return None

    max_size = getattr(settings, 'MAX_UPLOAD_FILE_SIZE', 5 * 1024 * 1024)
    if uploaded_file.size > max_size:
        max_mb = max_size // (1024 * 1024)
        raise ValidationError(f'File size exceeds the maximum allowed limit of {max_mb} MB.')

    if uploaded_file.size == 0:
        raise ValidationError('Uploaded file is empty.')

    ext = os.path.splitext(uploaded_file.name or '')[1].lower()
    allowed_exts = ALLOWED_IMAGE_EXTENSIONS if image_only else ALLOWED_DOCUMENT_EXTENSIONS
    if ext not in allowed_exts:
        allowed_str = ', '.join(sorted(allowed_exts))
        raise ValidationError(f'Unsupported file type "{ext}". Allowed types: {allowed_str}.')

    # Read content safely and reset pointer for Django FileField saving
    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(pos)

    if ext == '.pdf':
        if not raw.startswith(b'%PDF-'):
            raise ValidationError('Invalid PDF file signature. Please upload a valid PDF document.')
        return 'application/pdf'

    # Verify image via Pillow
    try:
        img = Image.open(io.BytesIO(raw))
        img.verify()
        fmt = (img.format or '').upper()
        if fmt not in IMAGE_FORMAT_TO_MIME:
            raise ValidationError('Unsupported image format. Please upload JPG, PNG, or WEBP.')
        return IMAGE_FORMAT_TO_MIME[fmt]
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError('Invalid or corrupted image file.') from exc
