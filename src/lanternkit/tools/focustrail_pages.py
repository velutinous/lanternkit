"""Small made-up pages for FocusTrail. Each fault can be switched on by itself."""
from __future__ import annotations

FAULTS = ("trap", "lost", "ring", "name", "mouse")
STYLE = "body{font:18px sans-serif;margin:28px;max-width:640px;color:#1c2230}a,button,input{font:inherit;margin:6px 10px 6px 0;padding:8px 12px}button{background:#e8ecf5;border:1px solid #6a748c;border-radius:4px}:focus{outline:3px solid #1746c7;outline-offset:2px}.bare:focus{outline:none}fieldset{margin:16px 0}[role=dialog]{border:2px solid #333;padding:16px}.div{display:inline-block;background:#e8ecf5;border:1px solid #6a748c;padding:8px 12px;border-radius:4px}"


def booking(faults: set[str] | frozenset[str] = frozenset(), title: str = "Book a workshop", days: tuple[str, ...] = ("Mon 4", "Tue 5", "Wed 6"), dialog: bool = False) -> str:
    keep = "document.querySelector('#days').addEventListener('keydown',e=>{if(e.key!=='Tab')return;const b=[...document.querySelectorAll('#days button')],i=b.indexOf(document.activeElement)+(e.shiftKey?-1:1);e.preventDefault();b[(i+b.length)%b.length].focus()});" if "trap" in faults else ""
    # The faulty page swaps the button for a new one. The good page keeps it and changes its words.
    add = "const n=document.createElement('button');n.type='button';n.textContent='Remove guest';e.target.replaceWith(n)" if "lost" in faults else "e.target.textContent=e.target.textContent==='Add guest'?'Remove guest':'Add guest'"
    modal = """<div role="dialog" aria-modal="true" aria-label="Terms" id="terms"><p>Please read the terms.</p><button id="yes">Accept</button><button id="no">Decline</button></div>""" if dialog else ""
    hold = "const t=document.querySelector('#terms');if(t){const b=[...t.querySelectorAll('button')];b[0].focus();t.addEventListener('keydown',e=>{if(e.key==='Escape'){t.remove();document.querySelector('a').focus()}if(e.key==='Tab'){e.preventDefault();b[(b.indexOf(document.activeElement)+1)%b.length].focus()}})}" if dialog else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title><style>{STYLE}</style></head><body>{modal}
<nav><a href="#top">Home</a><a href="#help">Help</a></nav><h1>{title}</h1>
<label>Your name <input type="text" id="who"></label><br>
<button type="button" id="add">Add guest</button><button type="button" id="find" {'' if 'name' in faults else 'aria-label="Search"'}><svg width="20" height="20" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="#1c2230" stroke-width="2"/><path d="M12 12l6 6" stroke="#1c2230" stroke-width="2"/></svg></button>
<fieldset id="days"><legend>Pick a day</legend>{''.join(f'<button type="button">{d}</button>' for d in days)}</fieldset>
{'<div class="div" role="button" onclick="1">Upload photo</div>' if 'mouse' in faults else '<button type="button">Upload photo</button>'}
<button type="button" class="{'bare' if 'ring' in faults else ''}">Send booking</button>
<script>document.querySelector('#add').addEventListener('click',e=>{{{add}}});{keep}{hold}</script></body></html>"""
