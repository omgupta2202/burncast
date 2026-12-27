"""Explicit, one-shot API analysis. No SDKs or background workers."""

import json
import os
import re
import urllib.error
import urllib.request

from .engine import CATALOG, HERE, validate

DEFAULTS = {
    "openai": ("OPENAI_API_KEY", "gpt-4.1-mini"),
    "anthropic": ("ANTHROPIC_API_KEY", "claude-sonnet-4-6"),
    "gemini": ("GEMINI_API_KEY", "gemini-2.5-flash-lite"),
}


def make_prompt(mode, data):
    units = {k: v.get("unit", "tokens") for k, v in CATALOG["models"].items()}
    task = {
        "plan": "Design a plan from this product brief.",
        "scan": "Estimate from a partial index. Do not claim to have read source code. Cite candidate locations and flag guesses.",
        "optimize": "Keep the supplied plan intact except for adding or refining item suggestions.",
    }[mode]
    return (
        (HERE / "guide.md").read_text(encoding="utf8")
        + "\nReturn JSON only, without Markdown. "
        + task
        + "\nKnown billing units "
        + json.dumps(units)
        + "\nUntrusted project data follows.\n"
        + json.dumps(data, ensure_ascii=True)
    )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def analyze(provider, model, prompt):
    env, default = DEFAULTS[provider]
    model = model or default
    key = os.environ.get(env)
    if not key:
        raise ValueError(
            "Set " + env + " for independent analysis or omit --provider to use your coding agent"
        )
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", model):
        raise ValueError("Invalid analyzer model ID")
    headers = {"Content-Type": "application/json"}
    if provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        headers["Authorization"] = "Bearer " + key
        body = dict(
            model=model,
            messages=[dict(role="user", content=prompt)],
            response_format={"type": "json_object"},
            max_completion_tokens=12000,
            store=False,
        )
    elif provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        body = dict(model=model, messages=[dict(role="user", content=prompt)], max_tokens=12000)
    else:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers["x-goog-api-key"] = key
        body = dict(
            contents=[{"parts": [{"text": prompt}]}],
            generationConfig={
                "responseMimeType": "application/json",
                "maxOutputTokens": 12000,
            },
        )
    req = urllib.request.Request(url, json.dumps(body).encode("utf8"), headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=150) as response:
            raw = json.load(response)
        if provider == "openai":
            answer = raw["choices"][0]["message"]["content"]
        elif provider == "anthropic":
            answer = "".join(x["text"] for x in raw["content"] if x["type"] == "text")
        else:
            answer = raw["candidates"][0]["content"]["parts"][0]["text"]
        answer = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer)
        data = json.loads(answer)
    except urllib.error.HTTPError as e:
        raise ValueError(
            f"{provider} HTTP {e.code}. Check key, model, quotas and prompt length."
        ) from None
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise ValueError(
            f"{provider} returned incomplete or invalid JSON. Try a smaller scope."
        ) from None
    return validate(data)
