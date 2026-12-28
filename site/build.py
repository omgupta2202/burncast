"""Build the static site: a landing page at / and the bundled demo at /demo."""

import html
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from burncast.engine import HERE, forecast, report  # noqa: E402

OUT = ROOT / "public"


def usd(value):
    return f"${value:,.2f}"


def main():
    demo = json.loads((HERE / "demo.json").read_text(encoding="utf8"))
    result = forecast(demo)
    readme = (ROOT / "README.md").read_text(encoding="utf8")
    prompt = re.search(r"```text\n(.*?)\n```", readme, re.S)
    if not prompt:
        raise SystemExit("README.md no longer contains the setup prompt")

    rows = "".join(
        f"<tr><th scope=row>{html.escape(s['title'])}<small>{html.escape(s['feature'])}</small></th>"
        f"<td>{usd(s['usd'])}</td><td>{html.escape(s['tradeoff'])}</td></tr>"
        for s in result["savings"]
    )
    page = (ROOT / "site/index.html").read_text(encoding="utf8")
    for key, value in {
        "__PROMPT__": html.escape(prompt.group(1)),
        "__TOTAL__": usd(result["monthly_usd"]),
        "__ROWS__": rows,
    }.items():
        if key not in page:
            raise SystemExit(f"site/index.html is missing {key}")
        page = page.replace(key, value)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    (OUT / "index.html").write_text(page, encoding="utf8")
    (OUT / "demo.html").write_text(report(demo), encoding="utf8")
    shutil.copyfile(ROOT / "docs/dashboard.png", OUT / "dashboard.png")
    print("Site ready in", OUT)


if __name__ == "__main__":
    main()
