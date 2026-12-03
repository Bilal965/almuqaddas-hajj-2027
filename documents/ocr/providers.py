"""Pluggable OCR provider adapters (RapidOCR/PaddleOCR ONNX, Tesseract, Configurable Document AI)."""
from dataclasses import dataclass
import json
import threading
import urllib.request
from django.conf import settings
from django.utils.module_loading import import_string


@dataclass
class OCRLine:
    """Single recognized text line with normalized confidence [0.0, 1.0]."""

    text: str
    confidence: float = 0.0
    box: list | None = None


class BaseOCRProvider:
    """Abstract OCR adapter so providers can be swapped without modifying CRM views/models."""

    provider_name = 'base'

    def extract_lines(self, image_bgr) -> list[OCRLine]:
        raise NotImplementedError('OCR provider must implement extract_lines(image_bgr).')


class RapidOCRProvider(BaseOCRProvider):
    """Default local OCR adapter powered by PaddleOCR ONNX models via rapidocr_onnxruntime."""

    provider_name = 'rapidocr'
    _engine = None
    _lock = threading.Lock()

    @classmethod
    def _get_engine(cls):
        if cls._engine is None:
            with cls._lock:
                if cls._engine is None:
                    from rapidocr_onnxruntime import RapidOCR

                    cls._engine = RapidOCR()
        return cls._engine

    def extract_lines(self, image_bgr) -> list[OCRLine]:
        engine = self._get_engine()
        result, _ = engine(image_bgr)
        if not result:
            return []

        raw_boxes = []
        for item in result:
            if len(item) >= 3:
                box, text, score = item[0], (item[1] or '').strip(), item[2]
                if not text:
                    continue
                try:
                    conf = round(max(0.0, min(1.0, float(score))), 3)
                except (TypeError, ValueError):
                    conf = 0.0
                if box and len(box) >= 4:
                    xs = [float(pt[0]) for pt in box]
                    ys = [float(pt[1]) for pt in box]
                    x_min, x_max = min(xs), max(xs)
                    y_min, y_max = min(ys), max(ys)
                    raw_boxes.append({
                        'x_min': x_min,
                        'x_max': x_max,
                        'y_mid': (y_min + y_max) / 2.0,
                        'h': max(8.0, y_max - y_min),
                        'text': text,
                        'conf': conf,
                        'box': box,
                    })
                else:
                    raw_boxes.append({
                        'x_min': 0.0,
                        'x_max': 0.0,
                        'y_mid': float(len(raw_boxes) * 30),
                        'h': 20.0,
                        'text': text,
                        'conf': conf,
                        'box': None,
                    })

        if not raw_boxes:
            return []

        # Merge horizontally aligned OCR boxes (same visual line) while keeping clean left-to-right order
        raw_boxes.sort(key=lambda b: (b['y_mid'], b['x_min']))
        rows: list[list[dict]] = []
        for b in raw_boxes:
            placed = False
            for row in rows:
                row_y = sum(r['y_mid'] for r in row) / len(row)
                row_h = max(r['h'] for r in row)
                if abs(b['y_mid'] - row_y) <= max(10.0, 0.55 * max(row_h, b['h'])):
                    row.append(b)
                    placed = True
                    break
            if not placed:
                rows.append([b])

        lines: list[OCRLine] = []
        for row in rows:
            row.sort(key=lambda b: b['x_min'])
            merged_tokens: list[str] = []
            prev_x_max = None
            for b in row:
                tok = b['text']
                # Drop tiny 1-2 char spurious edge duplicate inside heavy horizontal box overlap
                if prev_x_max is not None and b['x_min'] < prev_x_max - 4 and len(tok) <= 2 and merged_tokens:
                    continue
                if merged_tokens and prev_x_max is not None and b['x_min'] < prev_x_max - 4:
                    # Handle overlapping DBNet crops cleanly (e.g. 'Name' + 'e of Father: H' + 'HASSAN')
                    prev = merged_tokens[-1]
                    trimmed_tok = tok
                    matched_overlap = 0
                    for overlap in range(min(len(prev), len(tok)), 0, -1):
                        if prev[-overlap:].lower() == tok[:overlap].lower():
                            matched_overlap = overlap
                            break
                    if matched_overlap:
                        # If prev ends with delimiter+fragment (e.g. ': H' before 'HASSAN'), trim prev's fragment;
                        # otherwise trim the duplicate prefix off tok so whole leading words ('Name') stay intact.
                        prefix_before = prev[:-matched_overlap]
                        if prefix_before and prefix_before[-1] in ' :,.-/' and len(tok) > matched_overlap:
                            merged_tokens[-1] = prefix_before.rstrip()
                            if not merged_tokens[-1]:
                                merged_tokens.pop()
                            merged_tokens.append(tok)
                        else:
                            trimmed_tok = tok[matched_overlap:].lstrip()
                            if trimmed_tok:
                                merged_tokens.append(trimmed_tok)
                    else:
                        merged_tokens.append(tok)
                else:
                    merged_tokens.append(tok)
                prev_x_max = max(prev_x_max or b['x_max'], b['x_max'])
            joined = ' '.join(t for t in merged_tokens if t).strip()
            joined = joined.replace('，', ',').replace('：', ':').replace('；', ';')
            joined = ' '.join(joined.split())
            if joined:
                avg_conf = round(sum(r['conf'] for r in row) / len(row), 3)
                lines.append(OCRLine(text=joined, confidence=avg_conf, box=row[0]['box']))
        return lines


class TesseractOCRProvider(BaseOCRProvider):
    """Tesseract adapter using pytesseract word/line confidence data."""

    provider_name = 'tesseract'

    def extract_lines(self, image_bgr) -> list[OCRLine]:
        import cv2
        import pytesseract
        from PIL import Image

        cmd = getattr(settings, 'OCR_TESSERACT_CMD', '')
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd

        rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        data = pytesseract.image_to_data(pil_img, output_type=pytesseract.Output.DICT)
        grouped: dict[tuple[int, int, int], list[tuple[str, float]]] = {}
        n = len(data.get('text', []))
        for i in range(n):
            word = (data['text'][i] or '').strip()
            if not word:
                continue
            key = (data['block_num'][i], data['par_num'][i], data['line_num'][i])
            try:
                conf = float(data['conf'][i])
            except (TypeError, ValueError):
                conf = 0.0
            grouped.setdefault(key, []).append((word, max(0.0, conf) / 100.0))

        lines: list[OCRLine] = []
        for words in grouped.values():
            line_text = ' '.join(w for w, _ in words).strip()
            avg_conf = round(sum(c for _, c in words) / max(1, len(words)), 3)
            if line_text:
                lines.append(OCRLine(text=line_text, confidence=avg_conf))
        return lines


class ConfigurableDocumentAIProvider(BaseOCRProvider):
    """
    Optional centrally-configured external Document AI adapter.
    Credentials live solely in central platform environment settings, never exposed to tenants.
    """

    provider_name = 'document_ai'

    def extract_lines(self, image_bgr) -> list[OCRLine]:
        endpoint = getattr(settings, 'OCR_AI_ENDPOINT', '')
        api_key = getattr(settings, 'OCR_AI_API_KEY', '')
        if not endpoint:
            return RapidOCRProvider().extract_lines(image_bgr)

        import base64
        import cv2

        ok, buf = cv2.imencode('.png', image_bgr)
        if not ok:
            return RapidOCRProvider().extract_lines(image_bgr)

        payload = json.dumps({'image_base64': base64.b64encode(buf.tobytes()).decode('ascii')}).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        req = urllib.request.Request(endpoint, data=payload, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode('utf-8') or '{}')
                return [
                    OCRLine(text=str(item.get('text', '')).strip(), confidence=float(item.get('confidence', 0.85)))
                    for item in body.get('lines', [])
                    if str(item.get('text', '')).strip()
                ]
        except Exception:
            return RapidOCRProvider().extract_lines(image_bgr)


BUILTIN_PROVIDERS = {
    'rapidocr': RapidOCRProvider,
    'paddleocr': RapidOCRProvider,
    'tesseract': TesseractOCRProvider,
    'document_ai': ConfigurableDocumentAIProvider,
}


def get_ocr_provider(provider_name=None) -> BaseOCRProvider:
    """Resolve active OCR provider from settings or dotted import path."""
    name = (provider_name or getattr(settings, 'OCR_PROVIDER', 'rapidocr') or 'rapidocr').strip()
    lower = name.lower()
    if lower in BUILTIN_PROVIDERS:
        return BUILTIN_PROVIDERS[lower]()
    if '.' in name:
        cls = import_string(name)
        return cls()
    return RapidOCRProvider()
