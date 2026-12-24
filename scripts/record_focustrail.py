"""Rebuild the walks that ship with FocusTrail. They're real recordings of the made-up pages in focustrail_pages.py."""
import shutil
import tempfile
from pathlib import Path

from lanternkit.tools.focustrail_pages import booking
from lanternkit.tools.focustrail_record import record, spell

home = Path(__file__).parent.parent / "src" / "lanternkit" / "assets" / "focustrail"
for name, page, keys in (("faulty", booking({"trap", "lost"}), "Tab*4 Enter Tab*8"), ("dialog", booking(dialog=True), "Tab*4 Escape Tab*10"), ("quiet", booking({"ring", "name", "mouse"}, "Send us a photo"), "Tab*10")):
    shutil.rmtree(home / name, ignore_errors=True)
    with tempfile.TemporaryDirectory() as work:
        (Path(work) / "page.html").write_text(page, "utf-8")
        record(str(Path(work) / "page.html"), spell(keys), home / name)
    print(name, sum(p.stat().st_size for p in (home / name).iterdir()) // 1024, "KB")
