"""Command line for burncast."""

import argparse
import json
import os
import shlex
import sys
import tempfile
import webbrowser
from pathlib import Path

from . import __version__
from .discovery import compact, discover
from .engine import CATALOG, HERE, SCENARIOS, forecast, report, validate
from .providers import DEFAULTS, analyze, make_prompt


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(value, str):
        value = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as temp:
        temp.write(value)
    try:
        os.replace(temp.name, path)
    finally:
        if os.path.exists(temp.name):
            os.unlink(temp.name)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def usd(value):
    if 0 < value < 0.000001:
        return "<$0.000001"
    if 0 < value < 0.01:
        return f"${value:.6f}".rstrip("0")
    return f"${value:,.2f}"


def render(plan, out, launch=False):
    text = report(plan)
    result = {name: forecast(plan, name) for name in SCENARIOS}
    write(out / "estimate.json", result)
    target = out / "report.html"
    write(target, text)
    for name, r in result.items():
        label = "priced subtotal" if r["partial"] else "total"
        print(f"{name.title():10} {usd(r['monthly_usd'])} / month  ({label})")
    for entry in result["expected"]["unpriced"]:
        print(f"Missing rate for {entry['model']} in {entry['feature']}")
    print("Report", target.resolve())
    if launch:
        webbrowser.open(target.resolve().as_uri())


def install(tool):
    base = {
        "claude": ".claude",
        "gemini": ".gemini",
        "codex": ".agents",
        "agents": ".agents",
    }[tool]
    target = Path(base) / "skills/burncast/SKILL.md"
    content = (HERE / "skills/burncast/SKILL.md").read_text(encoding="utf8")
    if target.exists() and target.read_text(encoding="utf8") != content:
        raise ValueError(f"Existing skill differs, preserved {target}")
    if not target.exists():
        write(target, content)
    print("Project skill ready at", target)
    print("Ask your coding agent to use burncast to estimate this repository.")


def options():
    parser = argparse.ArgumentParser(
        prog="burncast", description="Estimate AI spend with your coding agent."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("guide", help="print the plan contract")
    commands.add_parser("catalog", help="list bundled USD rates")
    init = commands.add_parser("init", help="install an optional project skill")
    init.add_argument("tool", choices=["codex", "claude", "gemini", "agents"])
    for cmd, description in [
        ("scan", "index a project and guide your coding agent"),
        ("plan", "design a forecast from a brief with an agent"),
        ("optimize", "rank changes and request an agent review"),
        ("report", "calculate a plan and render offline HTML and JSON"),
        ("demo", "try the bundled example"),
        ("validate", "validate plan JSON"),
    ]:
        p = commands.add_parser(cmd, help=description)
        p.add_argument("-o", "--out", type=Path, default=Path(".burncast"), help="output directory")
        if cmd in ("report", "optimize", "validate"):
            p.add_argument("file", type=Path, nargs="?", help="default <out>/plan.json")
        if cmd == "scan":
            p.add_argument("root", type=Path, default=Path("."), nargs="?")
        if cmd in ("scan", "plan", "optimize"):
            p.add_argument(
                "--brief",
                type=Path,
                help="optional plain-text brief or deployment context",
            )
            p.add_argument(
                "--provider",
                choices=list(DEFAULTS),
                help="opt in to an independent provider",
            )
            p.add_argument("--model", help="analyzer model for --provider")
            mode = p.add_mutually_exclusive_group()
            mode.add_argument(
                "--preview",
                action="store_true",
                help="print the outgoing prompt locally",
            )
            mode.add_argument(
                "--send",
                action="store_true",
                help="send the prompt to --provider, incurring API charges",
            )
        if cmd != "validate":
            p.add_argument(
                "--open",
                action="store_true",
                help="open a generated report in your browser",
            )
    return parser


def execute(args):
    cmd = args.command
    if cmd == "init":
        return install(args.tool)
    if cmd == "catalog":
        return print(json.dumps(CATALOG, indent=2))
    if cmd == "guide":
        return print((HERE / "guide.md").read_text(encoding="utf8"))
    out = args.out
    destination = out / "plan.json"
    data = {}
    if cmd == "demo":
        demo = read(HERE / "demo.json")
        write(out / "demo.json", demo)
        return render(demo, out, args.open)
    if cmd in ("report", "validate", "optimize"):
        path = args.file or destination
        plan = validate(read(path))
        if cmd == "validate":
            return print("Valid plan", path)
        if cmd == "report":
            return render(plan, out, args.open)
        data["plan"] = plan
        destination = out / "optimized.json"
    if args.send and not args.provider:
        raise ValueError("Choose --provider explicitly before using --send")
    if args.model and not args.provider:
        raise ValueError("--model needs --provider")
    if args.brief:
        data["brief"] = args.brief.read_text(encoding="utf8")
        if len(data["brief"]) > 50000:
            raise ValueError("Please provide a brief of at most 50,000 characters")
    if cmd == "scan":
        index = discover(args.root)
        data["index"] = compact(index)
        if not args.preview:
            write(out / "evidence.json", index)
            print(
                f"Read {index['files_read']} files. Found {len(index['candidates'])} candidate files."
            )
    if args.provider or args.preview:
        if cmd == "plan" and not data.get("brief", "").strip():
            raise ValueError("Supply a text file using --brief")
        prompt = make_prompt(cmd, data)
        if args.preview:
            return print(prompt)
        if not args.send:
            raise ValueError(
                "Use --preview to review the outgoing prompt, then --send to contact the provider"
            )
        if destination.exists():
            raise ValueError(f"Preserved {destination}. Choose a new --out directory.")
        plan = analyze(args.provider, args.model, prompt)
        if cmd == "optimize":
            # Restrict model edits to suggestions. Refuse a changed baseline.
            def baseline(value):
                clone = json.loads(json.dumps(value))
                for f in clone["features"]:
                    for op in f["items"]:
                        op.pop("suggestion", None)
                return clone

            if baseline(plan) != baseline(data["plan"]):
                raise ValueError("Provider changed baseline assumptions. Original plan preserved.")
        write(destination, plan)
        print("Plan", destination)
        return render(plan, out, args.open)
    if cmd == "optimize":
        result = forecast(plan)
        for change in result["savings"]:
            print(
                f"- {usd(change['usd'])}/mo  {change['feature']} — {change['title']} "
                f"({change['effort']} effort). {change['tradeoff']}"
            )
        if not result["savings"]:
            print("No priced savings yet.")
        print(
            f"Agent task — review {path} against the costliest features below. Add or refine suggestions only."
        )
        for f in sorted(result["features"], key=lambda f: -f["usd"])[:5]:
            print(f"  {f['name']}  {usd(f['usd'])}/mo")
    elif cmd == "scan":
        print(
            f"Agent task — analyze {args.root} and {out / 'evidence.json'}. Check source beyond the index. "
            "Trace actual code paths, including wrappers, tests to exclude, and infrastructure."
        )
    else:
        print(
            "Agent task — design a plan from the supplied product description. Ask for a brief if absent."
        )
    if args.brief:
        print("Read the user-supplied context from", args.brief)
    print(
        "Use burncast catalog for exact prices and billing units. Preserve existing user assumptions."
    )
    print(
        f"Write {destination} then run burncast report {shlex.quote(str(destination))} --out {shlex.quote(str(out))}"
        + (" --open" if args.open else "")
        + ". Fix validation errors and return the HTML path."
    )
    print((HERE / "guide.md").read_text(encoding="utf8"))


def main(argv=None):
    try:
        execute(options().parse_args(argv))
    except (ValueError, OSError, RecursionError) as e:
        print("burncast error:", e, file=sys.stderr)
        return 2
    return 0
