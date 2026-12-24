"""Keeps an AI client inside the folders a person chose, and copies what it reads."""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path, PurePosixPath

from .tool import UserError

MAX_FILE = 200 * 1024 * 1024
SAFE_WALK = os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW")


class Workspace:
    """Paths look like `name/inside/file.csv`, where `name` is one of the chosen folders."""

    def __init__(self, folders: list[Path]):
        self.roots: dict[str, Path] = {}
        for given in folders:
            root = given.expanduser().resolve()
            if not root.is_dir():
                raise UserError(f"{given} isn't a folder.")
            if root == Path(root.anchor) or root == Path.home().resolve():
                raise UserError(f"{root} is too broad to share. Choose the folder that holds the files you need.")
            name, n = root.name, 2
            while name in self.roots:
                name, n = f"{root.name}-{n}", n + 1
            self.roots[name] = root

    def split(self, given: str) -> tuple[Path, tuple[str, ...]]:
        if not self.roots:
            raise UserError("No folder is shared, so only the samples can run. Start LanternKit with --workspace FOLDER.")
        parts = PurePosixPath(given.replace("\\", "/")).parts
        if not parts or "\0" in given or parts[0] not in self.roots:
            raise UserError(f"Paths start with a shared folder: {', '.join(self.roots)}.")
        rest = parts[1:]
        if any(p in ("..", ".") or p.startswith(".") or ":" in p for p in rest):
            raise UserError("That path isn't allowed. Hidden files and “..” are blocked.")
        return self.roots[parts[0]], rest

    def files(self, limit: int = 200) -> tuple[list[dict[str, object]], bool]:
        found: list[dict[str, object]] = []
        for name, root in self.roots.items():
            for base, folders, names in os.walk(root, followlinks=False):
                folders[:] = sorted(f for f in folders if not f.startswith(".") and f not in ("node_modules", "__pycache__"))
                for file in sorted(names):
                    path = Path(base) / file
                    if file.startswith(".") or path.is_symlink() or not path.is_file():
                        continue
                    if len(found) >= limit:
                        return found, True
                    found.append({"path": "/".join((name, *path.relative_to(root).parts)), "bytes": path.stat().st_size})
        return found, False

    def copy_in(self, given: str, target: Path) -> Path:
        """Copy one file out of the workspace without following any link on the way."""
        root, rest = self.split(given)
        if not rest:
            raise UserError(f"{given} is a folder. Name a file.")
        try:
            handle = self._open(root, rest)
        except OSError:
            raise UserError(f"Can't read {given}. It's missing, or it's a link, which isn't allowed.") from None
        with os.fdopen(handle, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise UserError(f"{given} isn't an ordinary file.")
            if info.st_size > MAX_FILE:
                raise UserError(f"{given} is over 200 MB.")
            target.mkdir(parents=True, exist_ok=True)
            with (target / rest[-1]).open("xb") as copy:
                shutil.copyfileobj(source, copy)
        return target / rest[-1]

    @staticmethod
    def _open(root: Path, rest: tuple[str, ...]) -> int:
        if not SAFE_WALK:  # Windows
            path = root.joinpath(*rest)
            if path.resolve() != path or not path.is_relative_to(root):
                raise OSError
            return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        at = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in rest[:-1]:
                following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
                os.close(at)
                at = following
            return os.open(rest[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
        finally:
            os.close(at)

    def destination(self, given: str) -> Path:
        """A folder to export to. Everything that exists on the way must be a real folder."""
        root, rest = self.split(given)
        path = root
        for part in rest:
            path = path / part
            if path.is_symlink() or path.exists() and not path.is_dir():
                raise UserError(f"{given} goes through a link or a file, which isn't allowed.")
        return path
