import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from burncast.cli import main, read
from burncast.discovery import compact, discover
from burncast.engine import HERE, forecast, report, validate
from burncast.providers import DEFAULTS, analyze


def sample(*items, basis="session"):
    return dict(
        project="Orbit",
        scope="Test workload",
        traffic=dict(customers=[0, 10, 20], users=100, active_pct=20, sessions=3, days=30),
        features=[
            dict(
                name="Test feature",
                note="Assumption",
                basis=basis,
                evidence="API",
                items=list(items),
            )
        ],
    )


class MathTests(unittest.TestCase):
    def test_session_and_month(self):
        plan = sample(dict(model="gpt-4o-mini", input=1000, output=200))
        plan["features"][0].update(adoption_pct=50, frequency=2)
        plan["features"].extend(
            sample(
                dict(
                    model="DB",
                    kind="infrastructure",
                    units=1,
                    price=dict(rate=35, unit="month"),
                ),
                basis="month",
            )["features"]
        )
        r = forecast(plan)
        self.assertEqual(r["features"][0]["events"], 18000)
        self.assertAlmostEqual(r["monthly_usd"], 35 + 18000 * (0.15 * 1000 + 0.60 * 200) / 1e6)
        self.assertAlmostEqual(r["per_customer_usd"], r["monthly_usd"] / 10)
        self.assertAlmostEqual(r["per_user_usd"], r["monthly_usd"] / 1000)
        zero = forecast(plan, "low")
        self.assertIsNone(zero["per_user_usd"])
        self.assertIsNone(zero["per_customer_usd"])
        self.assertEqual(zero["monthly_usd"], 35)
        self.assertAlmostEqual(
            forecast(plan, "high")["monthly_usd"] - 35, 2 * (r["monthly_usd"] - 35)
        )

    def test_trigger_bases(self):
        for basis, n in dict(
            month=1, day=30, customer=10, user=1000, active_day=6000, session=18000
        ).items():
            self.assertEqual(
                forecast(sample(dict(model="whisper-1", units=8), basis=basis))["features"][0][
                    "events"
                ],
                n,
            )

    def test_global_worker_runs_even_without_active_users(self):
        path = Path(__file__).resolve().parents[1] / "examples/scheduled.json"
        plan = read(path)
        self.assertEqual(forecast(plan, "low")["monthly_usd"], 0)
        row = forecast(plan)["features"][0]
        self.assertEqual(row["events"], 2880)
        self.assertEqual(row["items"][0]["calls"], 8640)
        plan["traffic"].update(customers=12000, users=100, sessions=40)
        self.assertEqual(forecast(plan)["features"][0], row)
        self.assertEqual(forecast(plan, "high")["features"][0]["items"][0]["calls"], 14400)

    def test_batch_multimodal(self):
        plan = sample(
            dict(
                model="gpt-image-1",
                input=500,
                image=1000,
                output=200,
                quantity=23,
                batch=10,
            ),
            dict(model="tts-1", units=600),
            dict(model="mistral-ocr-2512", units=8),
            dict(model="modal-l4", units=60, kind="infrastructure"),
            basis="month",
        )
        self.assertAlmostEqual(
            forecast(plan)["monthly_usd"],
            3 * (5 * 500 + 10 * 1000 + 40 * 200) / 1e6 + 600 * 0.000015 + 0.002 * 8 + 0.000206 * 60,
        )

    def test_rates_and_savings(self):
        plan = sample(
            dict(
                model="custom",
                input=1e6,
                output=100,
                cached_pct=50,
                write_pct=10,
                price=dict(input=10, cached=1, output=2, write=13),
                suggestion=dict(
                    title="Trim",
                    effort="Medium",
                    tradeoff="Measure quality",
                    change=dict(input=500000),
                ),
            ),
            basis="month",
        )
        result = forecast(plan)
        self.assertAlmostEqual(result["monthly_usd"], 5.8002)
        self.assertAlmostEqual(result["savings"][0]["usd"], 2.9)

    def test_tiers(self):
        plan = sample(dict(model="claude-haiku-5-5", input=[1, 100000, 100001]), basis="month")
        self.assertAlmostEqual(forecast(plan)["monthly_usd"], 0.01)
        self.assertAlmostEqual(forecast(plan, "high")["monthly_usd"], 0.0500005)

    def test_partial_and_html_escaping(self):
        plan = sample(
            dict(model="</script><script>alert(1)</script>", units=9),
            dict(model="whisper-1", units=10),
            basis="month",
        )
        result = forecast(plan)
        self.assertEqual(len(result["unpriced"]), 1)
        self.assertTrue(result["partial"])
        self.assertAlmostEqual(result["monthly_usd"], 0.06)
        self.assertIsNone(result["features"][0]["items"][0]["usd"])
        self.assertNotIn("<script>alert(1)", report(plan))

    def test_reject_malformed_plans(self):
        for bad in (
            dict(model="whisper-1", input=200),
            dict(model="gpt-4o", units=1),
            dict(model="gpt-4o", input=-1),
            dict(model="unknown", price=dict(rate=0)),
            dict(model="gpt-4o", input=12, write_pct=5),
            dict(model="x", batch=0),
            dict(model="m", calls=True),
            dict(model="m", calls=[1, 2]),
            dict(model="x", call=4),
            dict(model="test", units=float("nan")),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(sample(bad))


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.out = self.base / "output"

    def call(self, *args, status=0):
        stream = io.StringIO()
        with redirect_stderr(stream), redirect_stdout(stream):
            code = main([str(x) for x in args])
        self.assertEqual(code, status, stream.getvalue())
        return stream.getvalue()

    def test_scheduler_hints_do_not_capture_job_body(self):
        for name, text in {
            "jobs.ts": "cron.schedule('*/15 * * * *', privateTask)",
            "Digest.java": "@Scheduled(fixedRate=60000)",
            "jobs.yaml": "kind: CronJob",
            "periodic.py": "app.conf.beat_schedule = {}",
            "crontab": "0 3 * * * privateTask",
        }.items():
            (self.base / name).write_text(text)
        index = discover(self.base)
        self.assertEqual(len(index["candidates"]), 5)
        self.assertNotIn("privateTask", json.dumps(index))
        for row in index["candidates"]:
            self.assertEqual(row["signals"], {"schedule": [1]})

    def test_cross_language_index(self):
        for name, text in {
            "app.ts": "ai.responses.create({model: 'gpt-4.1'})",
            "Store.kt": "import io.pinecone",
            "main.go": 'model := "gemini-2.5-flash-lite"',
            "audio.swift": "audio.transcriptions.create()",
            "train.tf": 'gpu = "H100"',
            "tasks.rb": "messages.create()",
            "jobs.py": "client.embeddings.create(input='sensitive')",
            "script.unknown": "POST /v1/chat/completions",
            ".env": "gpt-4o",
            "credentials.json": "gpt-4.1-mini",
        }.items():
            (self.base / name).write_text(text)
        (self.base / "linked.py").symlink_to(self.base / "jobs.py")
        index = discover(self.base)
        self.assertEqual(len(index["candidates"]), 8)
        self.assertNotIn("sensitive", json.dumps(index))
        self.assertEqual(compact(index, 1)["omitted"], 8)

    def test_bedrock_index(self):
        generation = {
            "client.py": "client.converse(modelId=model)",
            "stream.py": "client.converse_stream(modelId=model)",
            "wrapper.py": "response = converse_resilient(model, messages)",
            "client.ts": "client.send(new ConverseCommand(input))",
            "stream.ts": "client.send(new ConverseStreamCommand(input))",
            "chain.py": "ChatBedrockConverse(model=model)",
        }
        models = {
            "chat.yml": ("model: openai.gpt-oss-120b-1:0", "gpt-oss-120b-1"),
            "embed.yml": ("model: amazon.titan-embed-text-v2:0", "titan-embed-text-v2"),
        }
        for name, text in generation.items():
            (self.base / name).write_text(text)
        for name, (text, _) in models.items():
            (self.base / name).write_text(text)
        rows = {row["path"]: row for row in discover(self.base)["candidates"]}
        self.assertEqual(set(rows), set(generation) | set(models))
        for name in generation:
            self.assertEqual(rows[name]["signals"], {"generation": [1]})
        for name, (_, model) in models.items():
            self.assertEqual(rows[name]["models"], {model: 1})

    def test_ocr_index_ignores_extraction_names(self):
        for name, text in {
            "camel.py": "class DocumentExtraction: pass",
            "lower.py": "documentextraction = textextractor()",
            "upper.py": "DOCUMENTEXTRACTION = 1",
            "prose.py": "# Keep the answer coherent. The converse is also true.",
        }.items():
            (self.base / name).write_text(text)
        self.assertEqual(discover(self.base)["candidates"], [])
        for name, text in {
            "client.py": 'boto3.client("textract")',
            "setting.py": "AWS_TEXTRACT_REGION = region",
            "client.ts": "new TextractClient({})",
            "Client.java": "AmazonTextract client",
        }.items():
            (self.base / name).write_text(text)
        rows = discover(self.base)["candidates"]
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertEqual(row["signals"], {"images / OCR": [1]})

    @patch("urllib.request.build_opener", side_effect=AssertionError("unexpected network"))
    def test_local_workflow(self, opener):
        self.call("scan", self.base, "-o", self.out)
        self.assertTrue((self.out / "evidence.json").exists())
        self.call("plan", "-o", self.out)
        self.call("demo", "-o", self.out)
        file = self.out / "demo.json"
        self.call("validate", file)
        self.call("report", file, "-o", self.out)
        self.assertAlmostEqual(
            read(self.out / "estimate.json")["expected"]["monthly_usd"],
            2298.09748224,
            places=7,
        )
        self.assertIn("agent", self.call("optimize", file).lower())
        self.call("scan", self.base, "--provider", "openai", "--preview")
        self.call("plan", "--provider", "openai", "--send", status=2)
        self.call("scan", self.base, "-o", self.out, "--provider", "gemini", status=2)
        opener.assert_not_called()

    def test_skill_paths(self):
        old = os.getcwd()
        try:
            os.chdir(self.base)
            for tool, folder in (
                ("codex", ".agents"),
                ("gemini", ".gemini"),
                ("claude", ".claude"),
            ):
                self.call("init", tool)
                skill = Path(folder) / "skills/burncast/SKILL.md"
                self.assertTrue(skill.exists())
                skill.write_text("my changes")
                self.call("init", tool, status=2)
                self.assertEqual(skill.read_text(), "my changes")
        finally:
            os.chdir(old)

    @patch("urllib.request.build_opener")
    def test_one_shot_adapters(self, opener):
        plan = read(HERE / "demo.json")
        text = json.dumps(plan)
        responses = dict(
            openai={"choices": [{"message": {"content": text}}]},
            gemini={"candidates": [{"content": {"parts": [{"text": text}]}}]},
            anthropic={"content": [{"type": "text", "text": "```json\n" + text + "\n```"}]},
        )
        for provider, (env, _) in DEFAULTS.items():
            with self.subTest(provider=provider), patch.dict(os.environ, {env: "dummy-api-key"}):
                opener.return_value.open.return_value = io.BytesIO(
                    json.dumps(responses[provider]).encode()
                )
                self.assertEqual(analyze(provider, None, "sample"), plan)
                request = opener.return_value.open.call_args.args[0]
                self.assertNotIn("dummy-api-key", request.full_url)
                self.assertNotIn("dummy-api-key", request.data.decode())
                self.assertIn("sample", request.data.decode())
