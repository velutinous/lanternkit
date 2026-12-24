"""Builds the public gallery in docs/ from the recorded demo results in src/lanternkit/web/samples.

    python scripts/site.py            write docs/index.html and docs/demo/
    python scripts/site.py --check    fail if docs/ is out of date

Every page says the results were recorded. Nothing on the site runs a tool.
"""
from __future__ import annotations

import html
import shutil
import sys
import tempfile
from pathlib import Path

from lanternkit import registry
from lanternkit.core.tool import Result
from lanternkit.gallery import bundled

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/velutinous/lanternkit"
CSS = """
:root{--ink:#14213a;--sheet:#fff;--table:#e8eef2;--petrol:#0b5563;--mark:#ffd84a;--doubt:#a3341f;--rule:#b9c6cf;--soft:#46566b}
*{box-sizing:border-box}body{margin:0;background:var(--table);color:var(--ink);font:1.05rem/1.55 "Atkinson Hyperlegible",system-ui,sans-serif;overflow-wrap:anywhere}
header{background:var(--ink);color:#fff;padding:1rem clamp(1rem,4vw,3rem);display:flex;flex-wrap:wrap;gap:.3rem 1.5rem;align-items:baseline}
header a{color:#fff}header b{font-size:1.2rem}header nav{margin-left:auto;display:flex;flex-wrap:wrap;gap:.3rem 1.2rem}
main{padding:1.5rem clamp(1rem,4vw,3rem) 4rem;max-width:74rem;margin:0 auto}h1{font-size:clamp(1.8rem,5vw,2.6rem);line-height:1.15;margin:.5rem 0 .6rem}
h2{font-size:1.25rem;margin:0 0 .3rem}h3{font-size:1rem;margin:1.2rem 0 .3rem}p,li{max-width:70ch}a{color:var(--petrol)}
:focus-visible{outline:3px solid var(--petrol);outline-offset:2px}header :focus-visible{outline-color:var(--mark)}
.recorded{background:var(--mark);border-left:.5rem solid var(--ink);padding:.7rem 1rem;margin:1rem 0;max-width:none}
.sheet{background:var(--sheet);border:1px solid var(--rule);padding:1.2rem clamp(1rem,3vw,1.6rem);margin:1rem 0}
.tools{list-style:none;padding:0;margin:1rem 0;display:grid;gap:1rem;grid-template-columns:repeat(auto-fill,minmax(min(100%,21rem),1fr))}
.tools li{background:var(--sheet);border:1px solid var(--rule);padding:1.1rem 1.2rem;max-width:none;display:flex;flex-direction:column;gap:.4rem}
.tools p{margin:0}.tools .go{margin-top:auto;padding-top:.5rem;font-weight:700}.soft{color:var(--soft)}
input[type=search]{font:inherit;padding:.6rem .7rem;border:2px solid var(--ink);width:min(100%,28rem);min-height:2.75rem}label{font-weight:700;display:block;margin:.8rem 0 .3rem}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.8rem;margin:1rem 0}dt{color:var(--soft);font-size:.95rem}dd{margin:0;font-weight:700}
.doubt{border-left:.35rem solid var(--doubt);padding-left:.9rem;margin:1rem 0}.doubt h3{color:var(--doubt);margin-top:0}
iframe{width:100%;height:70vh;border:1px solid var(--rule);background:#fff}pre{background:var(--table);padding:.8rem;overflow-x:auto;white-space:pre-wrap}
.files{display:flex;flex-wrap:wrap;gap:.5rem;padding:0;list-style:none}.files a{display:inline-block;border:2px solid var(--petrol);padding:.45rem .8rem;text-decoration:none;font-weight:700;min-height:2.75rem}
[hidden]{display:none!important}
"""
SEARCH = """
const box=document.querySelector('#search'),count=document.querySelector('#count'),items=[...document.querySelectorAll('.tools li')];
function show(){const want=box.value.toLowerCase().split(/\\s+/).filter(Boolean);let n=0;
for(const i of items){i.hidden=!want.every(w=>i.dataset.words.includes(w));n+=!i.hidden}
count.textContent=n?n+(n===1?' tool':' tools'):'No tool matches. Try another word, such as "table" or "recording".'}
box.addEventListener('input',show);show();
"""
e = html.escape
NOTE = "Recorded results. Each one was saved by running the tool once on made-up files. Nothing on this site runs a tool or sends your files anywhere."


def page(title: str, up: str, body: str, script: str = "") -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><meta name="description" content="Recorded results from LanternKit's 20 local-first AI tools.">
<link rel="icon" href="data:,"><style>{CSS}</style></head>
<body><header><b><a href="{up}">LanternKit</a></b><span>Recorded results gallery</span>
<nav aria-label="Main"><a href="{up}">All tools</a> <a href="{REPO}">Code on GitHub</a></nav></header>
<main>{body}</main>{f"<script>{script}</script>" if script else ""}</body></html>
"""


def build(out: Path) -> None:
    cards = []
    for tool in registry.every():
        source = bundled() / tool.slug
        result = Result.load(source)
        target = out / "demo" / tool.slug
        shutil.copytree(source, target)
        facts = "".join(f"<div><dt>{e(str(k))}</dt><dd>{e(str(v))}</dd></div>" for k, v in result.facts)
        doubts = f'<div class="doubt"><h3>Needs a person to check</h3><ul>{"".join(f"<li>{e(u)}</li>" for u in result.uncertain[:8])}</ul></div>' if result.uncertain else ""
        files = "".join(f'<li><a href="{e(n)}" download>{e(n)}</a></li>' for n in result.files)
        (target / "index.html").write_text(page(f"{tool.name}: recorded result – LanternKit", "../../", f"""
<h1>{e(tool.name)}</h1><p>{e(tool.tagline)}</p><p class="recorded">{e(NOTE)}</p>
<section class="sheet"><h2>The made-up example</h2><p>{e(tool.sample)}</p></section>
<section class="sheet"><h2>What the tool said</h2><p><b>{e(result.headline)}</b></p><dl>{facts}</dl>{doubts}
<h3>Full report</h3><iframe src="{e(result.view)}" title="{e(tool.name)}: recorded report"></iframe>
<p><a href="{e(result.view)}">Open the report on its own page</a></p>
<h3>Files the tool made</h3><ul class="files">{files}</ul></section>
<section class="sheet"><h2>Run it yourself</h2><p>The live demo runs on your own computer, where you can edit the inputs and try the failure case.</p>
<pre>pip install -e . &amp;&amp; lanternkit demo</pre><p>Then open http://127.0.0.1:8760/t/{tool.slug}. Or from a terminal: <code>lanternkit {tool.slug} demo</code></p>
<h3>Limits</h3><ul>{"".join(f"<li>{e(x)}</li>" for x in tool.limits)}</ul></section>
"""), "utf-8")
        words = e(f"{tool.name} {tool.tagline} {tool.sample}".lower(), quote=True)
        cards.append(f'<li data-words="{words}"><h2>{e(tool.name)}</h2><p>{e(tool.tagline)}</p><p class="soft">{e(result.headline)}</p>'
                     f'<p class="go"><a href="demo/{tool.slug}/" aria-label="See the recorded result for {e(tool.name)}">See the recorded result</a></p></li>')
    (out / "index.html").write_text(page("LanternKit: recorded results from 20 local-first AI tools", "./", f"""
<h1>Tools that show you why.</h1>
<p>LanternKit is 20 open-source AI tools that run on your own computer, point at the evidence behind each answer, and say when they aren’t sure.</p>
<p class="recorded">{e(NOTE)}</p>
<label for="search">Search the tools</label><input type="search" id="search" autocomplete="off"><p id="count" role="status"></p>
<ul class="tools">{"".join(cards)}</ul>
<section class="sheet"><h2>Run the live demos</h2><p>The real tools run on your own computer, with no account, key or cost.</p>
<pre>git clone {REPO}
cd lanternkit
pip install -e . &amp;&amp; lanternkit demo</pre><p>Then open http://127.0.0.1:8760.</p></section>
""", SEARCH), "utf-8")
    (out / ".nojekyll").write_text("")


def tree(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def main() -> int:
    docs = ROOT / "docs"
    with tempfile.TemporaryDirectory() as temp:
        fresh = Path(temp) / "site"
        fresh.mkdir()
        build(fresh)
        made = tree(fresh)
        have = {k: v for k, v in tree(docs).items() if k in ("index.html", ".nojekyll") or k.startswith("demo/")}
        if "--check" in sys.argv:
            if made != have:
                print("docs/ is out of date. Run: python scripts/site.py")
                return 1
            print("docs/ is up to date")
            return 0
        shutil.rmtree(docs / "demo", ignore_errors=True)
        shutil.copytree(fresh, docs, dirs_exist_ok=True)
    print(f"wrote docs/index.html and {len(registry.slugs())} pages under docs/demo/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
