"""Small HTML builder for script-free, self-contained reports. Everything is escaped by default."""
from __future__ import annotations

import base64
from collections.abc import Iterable
from html import escape
from pathlib import Path

CSS = """
:root{--ink:#14213a;--sheet:#fff;--table:#e8eef2;--petrol:#0b5563;--mark:#ffd84a;--doubt:#a3341f;--rule:#b9c6cf}
*{box-sizing:border-box}body{margin:0;padding:1.25rem clamp(1rem,4vw,2.5rem) 3rem;background:var(--sheet);color:var(--ink);
font:1rem/1.55 "Atkinson Hyperlegible",system-ui,sans-serif}h1{font-size:1.6rem;line-height:1.2;margin:.2rem 0 .6rem;max-width:32ch}
h2{font-size:1.2rem;margin:2rem 0 .5rem}h3{font-size:1rem;margin:1.2rem 0 .3rem}p,li{max-width:72ch}
table{border-collapse:collapse;width:100%;font-size:.94rem}.scroll{overflow-x:auto;margin:.6rem 0}
th,td{text-align:left;vertical-align:top;padding:.45rem .7rem .45rem 0;border-bottom:1px solid var(--rule)}
th{font-weight:700}mark{background:var(--mark);color:inherit;padding:0 .15em}
.doubt{border-left:.35rem solid var(--doubt);padding:.1rem 0 .1rem .8rem;margin:.8rem 0}.doubt b{color:var(--doubt)}
code,pre{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.9em}pre{background:var(--table);padding:.8rem;overflow-x:auto}
img,video,svg{max-width:100%;height:auto}figure{margin:1rem 0}figcaption{font-size:.92rem}
a{color:var(--petrol)}:focus-visible{outline:3px solid var(--petrol);outline-offset:2px}summary{cursor:pointer;padding:.3rem 0}
.muted{color:#46566b}.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:1rem}
"""


class Html(str):
    """Marks a string as already-safe markup."""


def h(value: object) -> str:
    return value if isinstance(value, Html) else escape(str(value), quote=True)


def el(tag: str, *children: object, **attrs: object) -> Html:
    rendered = "".join(
        f' {k.rstrip("_").replace("_", "-")}="{escape(str(v), quote=True)}"' for k, v in attrs.items() if v is not None
    )
    return Html(f"<{tag}{rendered}>{''.join(h(c) for c in children)}</{tag}>")


def join(items: Iterable[object], sep: str = "") -> Html:
    return Html(sep.join(h(i) for i in items))


def table(headers: list[object], rows: Iterable[Iterable[object]], caption: str = "") -> Html:
    head = el("tr", *[el("th", x, scope="col") for x in headers])
    body = join(el("tr", *[el("td", c) for c in row]) for row in rows)
    cap = el("caption", caption) if caption else ""
    return el("div", el("table", cap, el("thead", head), el("tbody", body)), class_="scroll", tabindex="0",
              role="region", aria_label=caption or "Table")


def doubts(items: list[str]) -> Html:
    if not items:
        return Html("")
    return el("section", el("h2", "Needs a person to check"), el("div", el("ul", *[el("li", i) for i in items]), class_="doubt"))


def image(path: Path, alt: str, caption: str = "") -> Html:
    kind = "png" if path.suffix.lower() == ".png" else "jpeg"
    src = f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()
    return el("figure", Html(f'<img src="{src}" alt="{escape(alt, quote=True)}">'), el("figcaption", caption) if caption else "")


def write(path: Path, title: str, *body: object) -> None:
    path.write_text(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
        f"<style>{CSS}</style></head><body><main>{''.join(h(b) for b in body)}</main></body></html>",
        "utf-8",
    )
