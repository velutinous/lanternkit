from __future__ import annotations

import argparse
import json
import secrets
import sys
import tempfile
from pathlib import Path

from . import models, registry
from .core.tool import Cancelled, Ctx, Result, Tool, UserError


def progress(message: str, fraction: float) -> None:
    if sys.stderr.isatty():
        print(f"\r\033[K{fraction * 100:3.0f}%  {message}", end="", file=sys.stderr, flush=True)


def show(result: Result, out: Path) -> None:
    if sys.stderr.isatty():
        print("\r\033[K", end="", file=sys.stderr)
    print(f"\n{result.headline}\n")
    for label, value in result.facts:
        print(f"  {label}: {value}")
    if result.uncertain:
        print("\nNeeds a person to check:")
        for item in result.uncertain:
            print(f"  - {item}")
    print(f"\nFiles in {out.resolve()}:")
    for name in result.files:
        print(f"  {name}")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="lanternkit", description="Local-first AI tools that show their evidence.")
    sub = top.add_subparsers(dest="command", required=True, metavar="command")
    sub.add_parser("list", help="show every tool")
    serve = sub.add_parser("serve", help="open the web app on this computer only")
    serve.add_argument("--port", type=int, default=8760)
    serve.add_argument("--no-open", action="store_true", help="don't open a browser")
    fetch = sub.add_parser("models", help="show or download the local models")
    fetch.add_argument("action", choices=["list", "fetch"], nargs="?", default="list")
    fetch.add_argument("names", nargs="*", help="which models to download (default: all)")
    gallery = sub.add_parser("gallery", help="run every demo and write an offline gallery")
    gallery.add_argument("--out", type=Path, default=Path("gallery"))
    gallery.add_argument("--only", nargs="*", help="refresh just these tools")
    mcp = sub.add_parser("mcp", help="let an AI client on this computer use these tools (MCP over stdio)")
    mcp.add_argument("--workspace", type=Path, action="append", default=[], metavar="FOLDER",
                     help="a folder the AI client may read from. Repeat for more. Without it, only the made-up samples can run")
    asked = sub.add_parser("approvals", help="review what an AI client asked to save or change")
    asked.add_argument("--list", action="store_true", help="show the requests without answering")
    for tool in registry.every():
        page = sub.add_parser(tool.slug, help=tool.tagline, description=tool.tagline,
                              epilog="Limits: " + " ".join(tool.limits))
        does = page.add_subparsers(dest="action", required=True, metavar="demo|run|bench")
        demo = does.add_parser("demo", help=f"run the bundled sample: {tool.sample}")
        demo.add_argument("--out", type=Path)
        bench = does.add_parser("bench", help="measure on held-out synthetic examples")
        bench.add_argument("--out", type=Path, default=Path("results"))
        run = does.add_parser("run", help="use your own files")
        run.add_argument("--out", type=Path, required=True)
        for item in tool.inputs:
            run.add_argument(f"--{item.key.replace('_', '-')}", dest=f"in_{item.key}", type=Path, required=item.required,
                             nargs="+" if item.multiple else 1, default=[], metavar="FILE", help=f"{item.label} ({item.accept})")
        for option in tool.options:
            run.add_argument(f"--{option.key.replace('_', '-')}", dest=f"opt_{option.key}", default=None,
                             choices=option.choices or None, help=f"{option.label} (default: {option.default})")
    return top


def run_tool(tool: Tool, args: argparse.Namespace) -> None:
    ctx = Ctx(progress)
    if args.action == "bench":
        with tempfile.TemporaryDirectory(prefix="lanternkit-") as work:
            measured = tool.bench(Path(work), ctx)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / f"{tool.slug}.json").write_text(json.dumps(measured, indent=2, ensure_ascii=False) + "\n", "utf-8")
        print(json.dumps(measured, indent=2, ensure_ascii=False))
        return
    if args.action == "demo":
        out = args.out or Path(tempfile.mkdtemp(prefix=f"lanternkit-{tool.slug}-"))
        result = tool.execute(tool.fixture(out / "sample-input"), out, {}, ctx)
    else:
        out = args.out
        if out.exists() and any(out.iterdir()):
            raise UserError(f"{out} already has files in it. Choose a new folder so nothing is overwritten.")
        files = {i.key: list(getattr(args, f"in_{i.key}") or []) for i in tool.inputs}
        given = {o.key: getattr(args, f"opt_{o.key}") for o in tool.options if getattr(args, f"opt_{o.key}") is not None}
        result = tool.execute(files, out, given, ctx)
    show(result, out)


def answer_requests(only_list: bool) -> None:
    from .service import Approvals, Runs, describe

    approvals = Approvals(Runs())
    waiting = [a for a in approvals.every() if a["state"] == "waiting"]
    if not waiting:
        print("Nothing is waiting for you.")
    for a in waiting:
        what = "copy files into your folder" if a["kind"] == "export" else "change a result"
        print(f"\nRequest {a['id']} from {''.join(c for c in a['asked_by'] if c.isprintable())}\n{registry.get(a['tool']).name}: {what}\n{describe(a)}")
        if only_list:
            continue
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise UserError("Approving needs a person at a terminal. Run this yourself, or open LanternKit and choose Requests.")
        code = f"{secrets.randbelow(9000) + 1000}"
        given = input(f"Type {code} to approve, or press Enter to refuse: ").strip()
        done = approvals.answer(a["id"], given == code)
        print({"approved": "Done. " + "; ".join(done.get("done", [])), "denied": "Refused. Nothing was changed."}.get(done["state"], done.get("error", "")))


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "list":
            for tool in registry.every():
                print(f"{tool.slug:16} {tool.tagline}")
        elif args.command == "models":
            keys = args.names or list(models.CATALOGUE)
            for key in keys:
                if key not in models.CATALOGUE:
                    raise UserError(f"There's no model called “{key}”. Choose from: {', '.join(models.CATALOGUE)}.")
                if args.action == "fetch":
                    models.fetch(key, Ctx(progress))
                m = models.CATALOGUE[key]
                state = "ready" if models.installed(key) else f"not downloaded, {m.download_mb:.0f} MB"
                print(f"{key:8} {state:28} {m.licence:12} {m.name}")
        elif args.command == "serve":
            from .server import serve

            serve(args.port, not args.no_open)
        elif args.command == "mcp":
            from .mcp_server import serve as serve_mcp

            serve_mcp(args.workspace)
        elif args.command == "approvals":
            answer_requests(args.list)
        elif args.command == "gallery":
            from .gallery import build

            build(args.out, args.only, progress)
        else:
            run_tool(registry.get(args.command), args)
    except UserError as error:
        print(f"\n{error}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, Cancelled):
        print("\nStopped. Your original files were not changed.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
