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
    if result.warning:
        print(f"\nBefore you share it: {result.warning}")
    print(f"\nFiles in {out.resolve()}:")
    for name in result.files:
        print(f"  {name}")


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        if "connections" in self.prog or "connections" in getattr(self, "given", []):  # someone may have typed a key by mistake
            message = "those options weren't understood. Never put a key in a command. Try: lanternkit connections --help"
        super().error(message)


def parser() -> argparse.ArgumentParser:
    top = Parser(prog="lanternkit", description="Local-first AI tools that show their evidence.")
    sub = top.add_subparsers(dest="command", required=True, metavar="command")
    sub.add_parser("list", help="show every tool")
    serve = sub.add_parser("serve", help="open the web app on this computer only")
    serve.add_argument("--port", type=int, default=8760)
    serve.add_argument("--no-open", action="store_true", help="don't open a browser")
    demo = sub.add_parser("demo", help="download the small local models if they're missing, then open the demo gallery")
    demo.add_argument("--port", type=int, default=8760)
    demo.add_argument("--no-open", action="store_true", help="don't open a browser")
    fetch = sub.add_parser("models", help="show or download the local models")
    fetch.add_argument("action", choices=["list", "fetch"], nargs="?", default="list")
    fetch.add_argument("names", nargs="*", help="which models to download (default: all)")
    gallery = sub.add_parser("gallery", help="run every demo and write an offline gallery")
    gallery.add_argument("--out", type=Path, default=Path("gallery"))
    gallery.add_argument("--only", nargs="*", help="refresh just these tools")
    mcp = sub.add_parser("mcp", help="let an AI client on this computer use these tools (MCP over stdio)")
    mcp.add_argument("--workspace", type=Path, action="append", default=[], metavar="FOLDER",
                     help="a folder the AI client may read from. Repeat for more. Without it, only the made-up samples can run")
    mcp.add_argument("--test", action="store_true", help="check the connection with a made-up outage, then stop. No account needed")
    api = sub.add_parser("api", help="let programs on this computer use these tools over HTTP")
    api.add_argument("--port", type=int, default=8770)
    api.add_argument("--workspace", type=Path, action="append", default=[], metavar="FOLDER", help="a folder programs may read from. Repeat for more")
    api.add_argument("--openapi", action="store_true", help="print the OpenAPI description and exit")
    token = sub.add_parser("token", help="make or revoke an access token for the local API. This isn't an AI provider key")
    does = token.add_subparsers(dest="action", required=True, metavar="create|list|revoke")
    one = does.add_parser("create")
    one.add_argument("label", help="what will use it, such as “nightly script”")
    one.add_argument("--allow", nargs="+", choices=["read", "run", "ask"], default=["read", "run"])
    one.add_argument("--tool", nargs="+", choices=registry.slugs(), default=[], help="limit it to these tools")
    one.add_argument("--days", type=float, default=7)
    does.add_parser("list")
    does.add_parser("revoke").add_argument("id")
    asked = sub.add_parser("approvals", help="review what an AI client asked to save or change")
    asked.add_argument("--list", action="store_true", help="show the requests without answering")
    link = sub.add_parser("connections", help="connect a language model, or check a key. Optional: the tools work without one")
    link.add_argument("--json", action="store_true", help="machine-readable output")
    does = link.add_subparsers(dest="action", metavar="check|probe|use|key|limit|forget")
    one = does.add_parser("check", help="list the models a server or key offers. Generates nothing")
    one.add_argument("provider", choices=["ollama", "lmstudio", "openai", "anthropic", "gemini"])
    one.add_argument("--prompt-key", action="store_true", help="type a temporary key, hidden, without saving it")
    one = does.add_parser("probe", help="ask a local model five made-up questions with known answers")
    one.add_argument("provider", choices=["ollama", "lmstudio"])
    one.add_argument("model")
    one.add_argument("--confirm-local", action="store_true", help="you've turned off Ollama's cloud features")
    one = does.add_parser("use", help="save one model for every tool")
    one.add_argument("provider", choices=["ollama", "lmstudio", "openai", "anthropic", "gemini"])
    one.add_argument("model")
    one = does.add_parser("key", help="save or remove a provider key in this computer's credential store")
    one.add_argument("verb", choices=["set", "remove"])
    one.add_argument("provider", choices=["openai", "anthropic", "gemini"])
    one = does.add_parser("limit", help="set hard limits for each run")
    one.add_argument("--spend", type=float, metavar="USD", help="most a run may cost with a hosted model (default: 0, so none is used)")
    one.add_argument("--price-in", type=float, metavar="USD", help="your provider's price per million input tokens")
    one.add_argument("--price-out", type=float, metavar="USD", help="your provider's price per million output tokens")
    one.add_argument("--max-output", type=int, metavar="TOKENS")
    one.add_argument("--seconds", type=float)
    does.add_parser("forget", help="forget the saved model. Keys stay until you remove them")
    page = sub.add_parser("explain", help="ask the connected model to explain an OutageLoom run")
    page.add_argument("run", help="a run ID from the MCP server, or a result folder")
    page.add_argument("--show", action="store_true", help="show exactly what would be sent, and send nothing")
    flow = sub.add_parser("workflow", help="run several tools in a row, with a stop for you before anything is exported")
    does = flow.add_subparsers(dest="action", required=True)
    does.add_parser("list", help="show the workflows")
    one = does.add_parser("run", help="start a workflow. Without --input it uses made-up sample files")
    one.add_argument("recipe")
    one.add_argument("--out", type=Path, required=True, help="a new folder for this run")
    one.add_argument("--input", action="append", default=[], metavar="NAME=PATH", help="a file for one of the workflow's inputs. Repeat for more")
    for name, text in (("status", "show where a run has got to"), ("approve", "say yes at the review step and carry on"), ("resume", "carry on after a failure")):
        does.add_parser(name, help=text).add_argument("folder", type=Path)
    find = sub.add_parser("evidence", help="search your own files on this computer, with exact citations")
    does = find.add_subparsers(dest="action", required=True)
    does.add_parser("index", help="make the index match these files and folders").add_argument("sources", type=Path, nargs="+")
    one = does.add_parser("search", help="ask a question")
    one.add_argument("question")
    one.add_argument("--most", type=int, default=5)
    does.add_parser("status", help="show what is indexed")
    find.add_argument("--index", type=Path, help="where the index is kept. Default: LanternKit's own folder")
    comp = sub.add_parser("compare", help="compare models and prompt versions on the same cases, within hard limits")
    comp.add_argument("--out", type=Path, required=True)
    comp.add_argument("--sample", action="store_true", help="use made-up recorded answers. No model is called")
    comp.add_argument("--recorded", type=Path, help="answers you recorded earlier, as a CSV. No model is called")
    comp.add_argument("--cases", type=Path, help="a CSV with input and expected columns")
    comp.add_argument("--prompts", type=Path, help="a JSON file of prompt versions")
    comp.add_argument("--model", action="append", default=[], metavar="PROVIDER:NAME")
    comp.add_argument("--retries", type=int, default=0)
    comp.add_argument("--minutes", type=float, default=10, help="stop starting new requests after this long")
    comp.add_argument("--at-once", type=int, default=1, help="requests at the same time, up to 4")
    comp.add_argument("--max-requests", type=int, default=500)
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
        result = tool.execute(tool.fixture(out / "sample-input"), out, tool.sample_options, ctx)
    else:
        out = args.out
        if out.exists() and any(out.iterdir()):
            raise UserError(f"{out} already has files in it. Choose a new folder so nothing is overwritten.")
        files = {i.key: list(getattr(args, f"in_{i.key}") or []) for i in tool.inputs}
        given = {o.key: getattr(args, f"opt_{o.key}") for o in tool.options if getattr(args, f"opt_{o.key}") is not None}
        result = tool.execute(files, out, given, ctx)
    show(result, out)


def connections(args) -> int:
    from .ai import check, keys, profile

    code = 0
    if args.action is None:
        report = profile.overview()
    elif args.action == "check":
        report = check.local(args.provider) if args.provider in check.LOCAL else check.catalogue(args.provider, keys.ask(args.provider) if args.prompt_key else None)
    elif args.action == "probe":
        report = check.probe(args.provider, args.model, args.confirm_local)
        profile.note_inference(args.provider, args.model, report["passed"], report["total"], report["inference"] == "verified")
        code = 0 if report["passed"] == report["total"] else 1
    elif args.action == "use":
        report = {"status": "saved", **profile.use(args.provider, args.model)}
    elif args.action == "key":
        if args.verb == "set":
            keys.save(args.provider, keys.ask(args.provider))
            report = {"status": "key saved in this computer's credential store", "next": f"lanternkit connections check {args.provider}"}
        else:
            gone = keys.remove(args.provider)
            report = {"status": "key removed from this computer" if gone else "no saved key to remove",
                      "next": f"To stop the key working anywhere, revoke it on the provider's site: {REVOKE[args.provider]}"}
    elif args.action == "limit":
        report = {"status": "limits saved", **profile.limit(spend=args.spend, price_in=args.price_in, price_out=args.price_out, max_output=args.max_output, seconds=args.seconds)["limits"]}
    else:
        report = {"status": "forgotten" if profile.forget() else "nothing was saved"}
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif args.action is None:
        saved = report["saved"]
        print(f"Connected model: {saved['model']} on {check.NAMES[saved['provider']]}, {saved['place']}, {saved['level']}{quality(saved)}" if saved else "No model is connected. Every tool works without one.")
        print("\nOn this computer: ollama, lmstudio. Check one with: lanternkit connections check ollama\nHosted, uses your own account and may cost money:")
        for name, key in report["keys"].items():
            print(f"  {check.NAMES[name]:15} key {'not set' if key['found'] == 'not set' else 'found in the ' + key['found'] + ', not checked'}")
        print("\nThis made no network requests. Guide: docs/connections.md")
    else:
        for name, value in report.items():
            if name == "cases":
                for case in value:
                    print(f"  {case['case']:20} {case['outcome']:16} {case['ms']} ms")
            elif name != "keys":
                print(f"{name}: {', '.join(map(str, value)) or 'none' if isinstance(value, list) else value}")
    return code


def quality(saved: dict) -> str:
    tried = saved.get("inference")
    return f" ({tried['passed']} of {tried['total']} test questions right)" if tried else ""


REVOKE = {"openai": "https://platform.openai.com/api-keys", "anthropic": "https://platform.claude.com/settings/keys", "gemini": "https://aistudio.google.com/apikey"}


def explain(args) -> None:
    from .ai import explain as asking
    from .ai import profile
    from .service import Runs

    out = Path(args.run) if Path(args.run).is_dir() else Runs().path(args.run) / "out"
    if args.show:
        print(json.dumps(json.loads(asking.request(out)[0]), indent=2, ensure_ascii=False))
        return
    result, reply = asking.explain(registry.get("outageloom"), out, profile.needed(), Ctx(progress))
    kept = result.data["explanation"]
    print(f"{kept['origin']['says']}\n{kept['caution']}\n")
    for claim in kept["claims"]:
        print(f"- {claim['text']} [{', '.join(claim['event_ids'])}] {' '.join(claim['flags'])}")
    print(f"\nAdded to {out / 'incident.md'} and report.html")


def manage_tokens(args) -> None:
    from .core import tokens

    if args.action == "create":
        token, record = tokens.create(args.label, args.allow, args.tool, args.days)
        print(f"{token}", flush=True)
        print(f"\nThis is shown once and isn't stored. It can: {'; '.join(tokens.SCOPES[s] for s in record['scopes'])}.\n"
              f"Tools: {', '.join(record['tools']) or 'all'}. Expires {record['expires']}. Revoke it with: lanternkit token revoke {record['id']}", file=sys.stderr)
    elif args.action == "revoke":
        tokens.revoke(args.id)
        print("Revoked. It stopped working at once.")
    else:
        for t in tokens.every():
            print(f"{t['id']}  {t['state']:8} {t['label']:30} {'/'.join(t['scopes']):14} {', '.join(t['tools']) or 'all tools'}  until {t['expires']}")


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


def workflow(args) -> None:
    from . import flows

    if args.action == "list":
        for recipe in flows.RECIPES.values():
            print(f"{recipe.key:10} {recipe.title}\n{'':10} {recipe.about}\n{'':10} Inputs: {', '.join(recipe.inputs)}\n")
        return
    if args.action == "run":
        given: dict[str, list[Path]] = {}
        for item in args.input:
            name, _, path = item.partition("=")
            given.setdefault(name, []).append(Path(path))
        seen = flows.start(args.recipe, args.out, given or None, Ctx(progress))
    elif args.action == "approve":
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise UserError("Approving needs a person at a terminal. Run this yourself.")
        code = f"{secrets.randbelow(9000) + 1000}"
        if input(f"You've looked at the files in {args.folder / 'steps'}? Type {code} to approve the export: ").strip() != code:
            print("Not approved. Nothing was exported.")
            return
        seen = flows.resume(args.folder, approve=True, ctx=Ctx(progress))
    elif args.action == "resume":
        seen = flows.resume(args.folder, ctx=Ctx(progress))
    else:
        flow = flows.Flow(args.folder)
        if not flow.state:
            raise UserError(f"{args.folder} isn't a workflow folder.")
        seen = flow.view()
    print(f"\n{seen['workflow']}: {seen['state']}")
    for step in seen["steps"]:
        print(f"  {step['state']:8} {step['step']}" + (f"\n{'':11}{step['headline']}" if step.get("headline") else "") + (f"\n{'':11}{step['error']}" if step.get("error") else ""))
    print(f"\nNext: {seen['next']}")


def search_evidence(args) -> None:
    from . import evidence

    store = evidence.Store(args.index)
    if args.action == "index":
        counts = store.update(args.sources)
        print(", ".join(f"{n} {name.replace('_', ' ')}" for name, n in counts.items()))
    elif args.action == "status":
        print(json.dumps(store.status(), indent=2, ensure_ascii=False))
    else:
        found = store.search(args.question, args.most)
        print(found["why"] or "Best matches:")
        for hit in found["results"]:
            print(f"  [{hit['citation']}] {hit['quote']}")


def compare_models(args) -> None:
    from . import compare
    from .ai import profile

    if args.sample or args.recorded:
        rows = compare.read_recorded(compare.sample(args.out / "sample-input") if args.sample else args.recorded)
        source = "Made-up recorded answers from pretend models. No model was called." if args.sample else f"Recorded answers from {args.recorded.name}. No model was called."
        limits: dict = {}
    else:
        if not (args.cases and args.prompts and args.model):
            raise UserError("Give --cases, --prompts and at least one --model, or use --sample.")
        saved = (profile.load() or {}).get("limits", {})
        limits = {**saved, "retries": args.retries, "minutes": args.minutes, "at_once": args.at_once, "max_requests": args.max_requests}
        rows = compare.run(compare.read_cases(args.cases), compare.read_prompts(args.prompts), args.model, limits, on_step=progress)
        source = "Answers from the models named below, asked just now."
    summary = compare.summarise(rows, limits)
    compare.write(args.out, rows, summary, source)
    print(f"\n{source}")
    for t in summary["table"]:
        print(f"  {t['model']:28} {t['prompt']:6} right {t['right']} of {t['cases']}, failed {t['failed']}, p50 {t['p50_seconds']} s, p95 {t['p95_seconds']} s, cost: {t['estimated_cost']}")
    print(f"{len(summary['changes'])} answers changed between prompt versions.\nReport: {args.out / 'report.html'}")


def main(argv: list[str] | None = None) -> int:
    top = parser()
    top.given = sys.argv[1:] if argv is None else argv
    args = top.parse_args(argv)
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
        elif args.command in ("serve", "demo"):
            for key in models.CATALOGUE if args.command == "demo" else ():
                models.fetch(key, Ctx(progress))
            from .server import serve

            serve(args.port, not args.no_open)
        elif args.command == "mcp":
            if args.test:
                from .mcp_test import check

                found = check(print)
                print("\nWorking. " + found["note"] if found["ok"] else "\nNot working yet. See the line marked FAIL.")
                return 0 if found["ok"] else 1
            from .mcp_server import serve as serve_mcp

            serve_mcp(args.workspace)
        elif args.command == "api":
            from . import api

            if args.openapi:
                from .service import Service

                print(json.dumps(api.openapi(Service()), indent=2, ensure_ascii=False))
            else:
                api.serve(args.port, args.workspace)
        elif args.command == "token":
            manage_tokens(args)
        elif args.command == "approvals":
            answer_requests(args.list)
        elif args.command == "connections":
            return connections(args)
        elif args.command == "explain":
            explain(args)
        elif args.command == "workflow":
            workflow(args)
        elif args.command == "evidence":
            search_evidence(args)
        elif args.command == "compare":
            compare_models(args)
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
