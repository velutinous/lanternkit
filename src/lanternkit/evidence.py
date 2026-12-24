"""Evidence search: a small index of your own files on this computer, searched by words and by meaning, answered with exact citations.

It shares its cutting and searching with RetrievalLab and its keyword scoring with CaseCompass. Files that change are read again. Files that go are forgotten.
"""
from __future__ import annotations

import csv
import hashlib
import re
from pathlib import Path
from typing import Any

import numpy as np

from .core import state
from .core.tool import UserError
from .tools import retrievallab as lab

TYPES = {".md", ".txt", ".log", ".rst", ".csv", ".pdf"}
MOST = 20_000_000


def pieces_of(path: Path, name: str) -> list[dict[str, Any]]:
    """Cut a file into pieces that each know where they came from: lines, a table row, or a PDF page."""
    kind = path.suffix.lower()
    if kind == ".pdf":
        import pypdfium2

        out = []
        with pypdfium2.PdfDocument(str(path)) as book:
            for n in range(min(len(book), 500)):
                text = " ".join(book[n].get_textpage().get_text_range().split())
                out += [{"text": chunk, "where": f"page {n + 1}"} for chunk in re.findall(r".{1,700}(?:\s|$)", text) if chunk.strip()]
        return out
    text = path.read_text("utf-8-sig", errors="replace")
    if kind == ".csv":
        rows = list(csv.reader(text.splitlines()))
        return [{"text": "; ".join(f"{h}: {v}" for h, v in zip(rows[0], row) if v.strip()), "where": f"row {n}"} for n, row in enumerate(rows[1:], 2) if any(v.strip() for v in row)] if rows else []
    return [{"text": p.text, "where": f"line {p.start}" if p.start == p.end else f"lines {p.start} to {p.end}"} for p in lab.paragraphs(name, text)]


class Store:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or state.folder("evidence")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.record: dict[str, Any] = state.load(self.folder / "index.json") or {"files": {}}
        self.vectors = lab.Vectors()
        if (self.folder / "vectors.npz").exists():
            with np.load(self.folder / "vectors.npz") as saved:
                self.vectors.known = dict(zip(saved["texts"].tolist(), saved["vectors"]))

    def update(self, sources: list[Path]) -> dict[str, int]:
        """Make the index match these files and folders. Unchanged files cost nothing. Missing ones are removed."""
        wanted: dict[str, Path] = {}
        for source in sources:
            if not source.exists():
                raise UserError(f"Can't find {source}.")
            for path in ([source] if source.is_file() else sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink())):
                if path.suffix.lower() in TYPES and not any(part.startswith(".") for part in path.parts[-3:]):
                    wanted[str(path.resolve())] = path
        if sum(p.stat().st_size for p in wanted.values()) > MOST:
            raise UserError("That's more than 20 MB of files. Index a smaller folder.")
        files, counts = self.record["files"], {"added": 0, "changed": 0, "removed": 0, "unchanged": 0, "pieces_embedded": 0}
        for key in [k for k in files if k not in wanted]:
            del files[key]
            counts["removed"] += 1
        for key, path in wanted.items():
            mark = hashlib.sha256(path.read_bytes()).hexdigest()
            if files.get(key, {}).get("sha") == mark:
                counts["unchanged"] += 1
                continue
            counts["changed" if key in files else "added"] += 1
            files[key] = {"sha": mark, "name": path.name, "pieces": pieces_of(path, path.name)}
        texts = [t for f in files.values() for p in f["pieces"] for t in (p["text"], *re.split(r"(?<=[.!?])\s+", p["text"]))]
        counts["pieces_embedded"] = len({t for t in texts if t not in self.vectors.known})
        if texts:
            self.vectors.of(texts)
        self.vectors.known = {t: self.vectors.known[t] for t in set(texts)}  # vectors of removed text go too
        self.save()
        return counts

    def save(self) -> None:
        state.save(self.folder / "index.json", self.record)
        texts = sorted(self.vectors.known)
        np.savez_compressed(self.folder / "vectors.npz", texts=np.array(texts, dtype=object) if not texts else np.array(texts), vectors=np.array([self.vectors.known[t] for t in texts]))

    def search(self, question: str, most: int = 5) -> dict[str, Any]:
        entries = [(f["name"], key, p) for key, f in sorted(self.record["files"].items()) for p in f["pieces"]]
        if not entries:
            return {"answered": False, "why": "The index is empty. Add files first.", "results": []}
        if not question.strip():
            raise UserError("Type a question to search for.")
        index = lab.Index([lab.Piece(name, n, n, p["text"]) for n, (name, _, p) in enumerate(entries)], self.vectors)
        asked = self.vectors.of([question])[0]
        self.vectors.known.pop(question, None)
        order, sure = index.search(lab.SEARCHES[3], question, asked)
        results = []
        for i in order[:most]:
            name, key, piece = entries[i]
            parts = re.split(r"(?<=[.!?])\s+", piece["text"])
            results.append({"file": name, "path": key, "where": piece["where"], "citation": f"{name}, {piece['where']}", "quote": parts[int(np.argmax(index.sentences[i] @ asked))][:300],
                            "closeness": round(float((index.sentences[i] @ asked).max()), 3)})
        answered = sure >= lab.SURE[lab.SEARCHES[3]]
        return {"answered": answered, "why": "" if answered else "Nothing in the index is close enough to count as an answer. The nearest passages are listed anyway.", "results": results}

    def status(self) -> dict[str, Any]:
        return {"folder": str(self.folder), "files": len(self.record["files"]), "pieces": sum(len(f["pieces"]) for f in self.record["files"].values()), "names": sorted(f["name"] for f in self.record["files"].values())[:50]}
