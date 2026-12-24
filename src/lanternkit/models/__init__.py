"""Shared local model adapters. Nothing here sends your files anywhere.

Weights are either inside an installed wheel (OCR) or fetched once, by an explicit command,
from the publisher's own file host and checked against a pinned SHA-256.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import tarfile
import urllib.request
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..core.tool import Ctx, UserError


@dataclass(frozen=True)
class Model:
    key: str
    name: str
    purpose: str
    licence: str
    source: str
    download_mb: float
    url: str = ""
    sha256: str = ""
    marker: str = ""  # file whose presence means "installed"


CATALOGUE = {
    m.key: m
    for m in [
        Model("ocr", "PP-OCRv6 small (detection + recognition, ONNX)", "Reads text and its position in images",
              "Apache-2.0", "Bundled in the rapidocr wheel on PyPI", 0),
        Model("ner", "spaCy en_core_web_sm 3.8.0", "Finds names, places and organisations in English text",
              "MIT", "conda-forge package spacy-model-en_core_web_sm", 12.7,
              "https://conda.anaconda.org/conda-forge/noarch/spacy-model-en_core_web_sm-3.8.0-pyhd8ed1ab_0.conda",
              "27649bd0e680285e186c71d8e3e7ac393a6ead2b857b5fb45e391579280e4121", "ner/config.cfg"),
        Model("embed", "all-MiniLM-L6-v2 (ONNX)", "Turns English text into vectors for meaning-based matching",
              "Apache-2.0", "Chroma's published ONNX export", 83.2,
              "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz",
              "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3", "embed/model.onnx"),
    ]
}


def home() -> Path:
    return Path(os.environ.get("LANTERNKIT_HOME", Path.home() / ".cache" / "lanternkit"))


def installed(key: str) -> bool:
    model = CATALOGUE[key]
    return not model.url or (home() / model.marker).exists()


def require(key: str) -> Path:
    if not installed(key):
        m = CATALOGUE[key]
        raise UserError(f"This needs {m.name} ({m.download_mb:.0f} MB, {m.licence}). Run: lanternkit models fetch {key}")
    return home() / key


def fetch(key: str, ctx: Ctx | None = None) -> None:
    model, ctx = CATALOGUE[key], ctx or Ctx()
    if installed(key):
        return
    request = urllib.request.Request(model.url, headers={"User-Agent": "lanternkit-model-fetch"})
    blob = bytearray()
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0) or 1
            while chunk := response.read(1 << 18):
                blob += chunk
                ctx.step(f"Downloading {model.name}", len(blob) / total * 0.9)
    except OSError as error:
        raise UserError(f"Couldn't download {model.name}: {error}. Check your connection and try again.") from error
    digest = hashlib.sha256(blob).hexdigest()
    if digest != model.sha256:
        raise UserError(f"{model.name} failed its checksum, so it was not installed. Got {digest[:12]}….")
    temp = home() / f"{key}.partial"
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True)
    if key == "ner":
        import zstandard

        inner = zipfile.ZipFile(io.BytesIO(bytes(blob)))
        name = next(n for n in inner.namelist() if n.startswith("pkg-"))
        stream = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(inner.read(name)))
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            tar.extractall(temp / "raw", filter="data")
        source = next((temp / "raw").rglob("config.cfg")).parent
    else:
        with tarfile.open(fileobj=io.BytesIO(bytes(blob)), mode="r:gz") as tar:
            tar.extractall(temp / "raw", filter="data")
        source = next((temp / "raw").rglob("model.onnx")).parent
    final = home() / key
    shutil.rmtree(final, ignore_errors=True)
    source.rename(final)
    shutil.rmtree(temp, ignore_errors=True)
    ctx.step(f"{model.name} is ready", 1)


# --- text and position from pixels -------------------------------------------
@dataclass
class Word:
    text: str
    score: float
    box: tuple[float, float, float, float]


@dataclass
class Line:
    text: str
    score: float
    box: tuple[float, float, float, float]
    words: list[Word]


def _rect(points) -> tuple[float, float, float, float]:
    xs, ys = [float(p[0]) for p in points], [float(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


@lru_cache(1)
def _ocr():
    from rapidocr import RapidOCR

    return RapidOCR(params={"Global.log_level": "critical", "Global.use_cls": False, "Global.text_score": 0.0})


def detect_text(bgr) -> list[tuple[float, float, float, float]]:
    """Text regions only, which is about three times faster than reading them."""
    found = _ocr().text_det(bgr)
    return [] if found.boxes is None else [_rect(b) for b in found.boxes]


def read_text(bgr) -> list[Line]:
    """Every text line with word boxes. Low-confidence lines are kept so callers can flag them."""
    found = _ocr()(bgr, return_word_box=True, use_cls=False, text_score=0.0)
    if found.boxes is None:
        return []
    lines = []
    for index, (box, text, score) in enumerate(zip(found.boxes, found.txts, found.scores)):
        raw = found.word_results[index] if found.word_results and index < len(found.word_results) else ()
        words = [Word(str(w[0]), float(w[1]), _rect(w[2])) for w in raw if w and w[2] is not None]
        lines.append(Line(str(text), float(score), _rect(box), words))
    return sorted(lines, key=lambda line: (round(line.box[1] / 6), line.box[0]))


# --- names and places --------------------------------------------------------
@lru_cache(1)
def _ner():
    import spacy

    return spacy.load(require("ner"))


def nlp(text: str):
    return _ner()(text)


# --- meaning -----------------------------------------------------------------
@lru_cache(1)
def _embedder():
    import onnxruntime
    from tokenizers import Tokenizer

    folder = require("embed")
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tokenizer.enable_truncation(256)
    tokenizer.enable_padding()
    return tokenizer, onnxruntime.InferenceSession(str(folder / "model.onnx"), providers=["CPUExecutionProvider"])


def embed(texts: list[str]):
    """Unit-length sentence vectors, so a dot product is cosine similarity."""
    import numpy as np

    if not texts:
        return np.zeros((0, 384), dtype="float32")
    tokenizer, session = _embedder()
    out = []
    for start in range(0, len(texts), 32):
        batch = tokenizer.encode_batch([t or " " for t in texts[start : start + 32]])
        ids = np.array([b.ids for b in batch], dtype="int64")
        mask = np.array([b.attention_mask for b in batch], dtype="int64")
        hidden = session.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
        pooled = (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
        out.append(pooled / np.linalg.norm(pooled, axis=1, keepdims=True))
    return np.concatenate(out).astype("float32")
