"""Pages from scans, photos and PDFs, straightened and ready to read."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageSequence

from .tool import UserError

PAGE_TYPES = ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
MOST = 60


def load(path: Path, limit: int = MOST) -> list[np.ndarray]:
    """RGB pages, about 150 dots per inch for a PDF."""
    try:
        if path.suffix.lower() == ".pdf":
            import pypdfium2

            with pypdfium2.PdfDocument(str(path)) as book:
                if len(book) > limit:
                    raise UserError(f"{path.name} has {len(book)} pages. Split it into parts of up to {limit}.")
                return [np.asarray(page.render(scale=150 / 72).to_pil().convert("RGB")) for page in book]
        with Image.open(path) as image:
            pages = [np.asarray(frame.convert("RGB")) for frame in ImageSequence.Iterator(image)]
    except UserError:
        raise
    except Exception as error:
        raise UserError(f"Couldn't read {path.name}. It may be damaged, locked with a password or an unsupported format.") from error
    if len(pages) > limit:
        raise UserError(f"{path.name} has {len(pages)} pages. Split it into parts of up to {limit}.")
    return pages


def straighten(page: np.ndarray) -> tuple[np.ndarray, float]:
    """Undo a small tilt by finding the angle at which rows of ink line up best."""
    grey = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    scale = min(1.0, 900 / max(grey.shape))
    small = cv2.resize(grey, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ink = (cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15) > 0).astype("float32")
    h, w = ink.shape

    def sharp(angle: float) -> float:
        turned = cv2.warpAffine(ink, cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1), (w, h))
        return float(np.square(np.diff(turned.sum(axis=1))).sum())

    best = max(np.arange(-4, 4.01, 0.5), key=sharp)
    best = max(np.arange(best - 0.4, best + 0.41, 0.1), key=sharp)
    if abs(best) < 0.15 or sharp(best) < 1.03 * sharp(0):
        return page, 0.0
    h, w = grey.shape
    turned = cv2.warpAffine(page, cv2.getRotationMatrix2D((w / 2, h / 2), float(best), 1), (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))
    return turned, float(best)
