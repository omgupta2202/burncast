"""Local candidate index for the agent. Never import or run a target project."""

import json
import os
import re
from pathlib import Path

EXCLUDE_DIRS = set(
    "node_modules vendor dist build coverage target site-packages venv env pods __pycache__ migrations deriveddata .git".split()
)
IGNORE = re.compile(
    r"(?:^\.|\.min\.|lock$|\.map$|\.(?:pdf|png|avif|webp|jpe?g|zip|csv|svg|eot|sql|db|ttf|md|rst|log|lock|pyc|woff2?|parquet|jsonl|mp[34]|mov|bin)$|credential|secret|password|private.key|\.pem$)",
    re.I,
)
SIGNALS = {
    "schedule": (
        r"\b(?:cron(?:job|tab)?|cron_expression|celery_beat_schedule|beat_schedule|"
        r"add_periodic_task|schedule_expression|scheduleexpression|onSchedule|"
        r"scheduleJob|scheduleAtFixedRate|periodic_task|CronTrigger)\b|"
        r"@(?:Scheduled|Cron)\s*\(|\.add_job\s*\(|\bschedule\.every\b|"
        r"^\s*(?:[0-9*/,-]+\s+){5}\S|^\s*@(?:hourly|daily|weekly|monthly|yearly)\b"
    ),
    "generation": r"chat\.completions|chatcompletion|responses\.create|messages\.(?:create|stream)|generat[eE]_?content|generate_?text\(|stream_?text\(|/v1/(?:messages|responses|chat/completions)|invoke_?model|\bconverse(?:_?stream)?(?:_\w+)?\(|\bConverse(?:Stream)?Command\b|ChatBedrock|ChatOpenAI|ChatAnthropic|\bllm\.complete\(",
    "embedding": r"\.embeddings?\.(?:create|embed)|embed_?(?:content|query|documents)|\bembed\(|/v1/embeddings",
    "speech": r"audio\.(?:speech|transcriptions)|text[_-]?to[_-]?speech|speech[_-]?to[_-]?text|elevenlabs|deepgram|whisper-",
    # Match Textract by case so names like DocumentExtraction do not count.
    "images / OCR": r"images\.(?:generate|edit)|generate_?image|ocr\.process|mistral-ocr|replicate\.run|bedrockruntime|"
    r"(?-i:(?<![a-z])textract|Textract|(?<![A-Z])TEXTRACT)",
    "vector database": r"pinecone|pgvector|qdrant|milvus|weaviate|chromadb|opensearch|vectorfield\(",
    "compute": r"runpod|modal\.(?:app|gpu)|nvidia.com/gpu|\bgpu\s*[:=]|\bvllm\b|sagemaker|ollama",
    "AI services": r"tavily|langsmith|langfuse|cohere(?!n)|litellm|openrouter|together\.ai|huggingface|vertexai|generativeai|anthropic|openai|langchain|groq\(",
}
# Most source files have no AI references. A substring pass in C keeps the
# more expensive line-by-line matcher off the hot path in large monorepos.
HINTS = (
    "cron schedule periodic_task add_job @hourly @daily @weekly @monthly @yearly "
    "chat responses. messages /v1/responses generat stream invoke converse chatbedrock llm. embed audio. speech elevenlabs deepgram whisper "
    "images. ocr replicate bedrockruntime textract pinecone pgvector qdrant milvus weaviate chromadb "
    "opensearch vectorfield runpod modal. gpu vllm sagemaker ollama tavily langsmith langfuse cohere "
    "litellm openrouter together.ai huggingface vertexai anthropic openai langchain groq gpt- claude- titan- "
    "gemini- mistral- eleven_ o1- o3- o4- tts- llama deepseek-"
).split()
RULES = re.compile(
    "|".join(f"(?P<r{idx}>{rule})" for idx, rule in enumerate(SIGNALS.values())), re.I
)
MODELS = re.compile(
    r"\b(?:gpt-(?:image-)?[0-9]|gpt-oss-|titan-(?:embed|text|image)-|claude-(?:opus|sonnet|haiku|fable|[0-9])|gemini-[0-9]|text-embedding-[0-9]|whisper-[0-9]|mistral-(?:ocr|large|small)|eleven_(?:flash|turbo|multilingual)|o[134]-mini|tts-1|llama-?[0-9]|deepseek-(?:chat|reasoner|v[0-9]))[a-z0-9_.-]{0,42}\b",
    re.I,
)
TEST = re.compile(
    r"(?:^|/)(?:tests?[/_.]|fixtures?/|examples?/|benchmarks?[/.]|evaluate[.])|(?:_test|\.test|\.spec)\.",
    re.I,
)


def discover(root):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Scan a project directory")
    result = dict(project=root.name, files_read=0, skipped=0, candidates=[])
    for directory, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d.lower() not in EXCLUDE_DIRS and not d.startswith("."))
        for name in sorted(names):
            path = Path(directory, name)
            if IGNORE.search(name) or path.is_symlink() or not path.is_file():
                continue
            try:
                if path.stat().st_size > 1024 * 1024:
                    result["skipped"] += 1
                    continue
                raw = path.read_bytes()
                if b"\0" in raw:
                    continue
                content = raw.decode("utf8")
            except (OSError, UnicodeError):
                result["skipped"] += 1
                continue
            result["files_read"] += 1
            crontab = name.lower().endswith(("crontab", ".cron", ".crontab"))
            lowered = content.lower()
            if not crontab and not any(hint in lowered for hint in HINTS):
                continue
            signals, models = {}, {}
            for n, line in enumerate(content.splitlines(), 1):
                if len(line) > 5000:
                    continue
                lower_line = line.lower()
                if not crontab and not any(hint in lower_line for hint in HINTS):
                    continue
                for match in RULES.finditer(line):
                    kind = list(SIGNALS)[match.lastindex - 1]
                    lines = signals.setdefault(kind, [])
                    if len(lines) < 16 and (not lines or lines[-1] != n):
                        lines.append(n)
                for model in MODELS.findall(line):
                    models.setdefault(model, n)
            if signals or models:
                relative = path.relative_to(root).as_posix()
                result["candidates"].append(
                    dict(
                        path=relative,
                        test=bool(TEST.search(relative)),
                        signals=signals,
                        models=models,
                    )
                )
    return result


def compact(index, limit=44000):
    """Preserve concrete calls and infrastructure ahead of declarations."""

    def priority(row):
        return (
            row["test"],
            not set(row["signals"]).difference({"AI services"}),
            not row["models"],
            row["path"],
        )

    payload = {k: v for k, v in index.items() if k != "candidates"}
    payload.update(candidates=[], omitted=0)
    for row in sorted(index["candidates"], key=priority):
        size = len(json.dumps(row)) + 2
        if size > limit:
            payload["omitted"] += 1
        else:
            payload["candidates"].append(row)
            limit -= size
    return payload
