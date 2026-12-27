// Optional Chrome integration test. Run from the repository root after installing the CLI.
const { chromium } = require("playwright-core");
const { pathToFileURL } = require("node:url");
const fs = require("node:fs");
const { execFileSync } = require("node:child_process");
const os = require("node:os");
const path = require("node:path");
const assert = require("node:assert/strict");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "burncast-"));
const file = (name) => path.join(tmp, name);
const cli = (...args) =>
  execFileSync(process.env.PYTHON || "python3", [
    "-m",
    "burncast",
    ...args,
    "-o",
    tmp,
  ]);
const read = (name) => JSON.parse(fs.readFileSync(file(name)));
const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-8, [a, b].join(" vs "));

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage();
    const errors = [],
      requests = [];
    page.setDefaultTimeout(3500);
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (r) => {
      if (!r.url().startsWith("file:")) requests.push(r.url());
    });
    const load = () => page.goto(pathToFileURL(file("report.html")).href);
    const exportPlan = async () => {
      const download = page.waitForEvent("download");
      await page.click("#export");
      await (await download).saveAs(file("export.json"));
      cli("report", file("export.json"));
      close(
        await page.evaluate(() => last.total),
        read("estimate.json").expected.monthly_usd,
      );
    };
    cli("demo");
    const estimates = read("estimate.json");
    await load();
    for (const width of [320, 375, 390, 620, 768, 860, 1121, 1440]) {
      await page.setViewportSize({ width, height: 840 });
      assert.ok(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth,
        ),
        "overflow at " + width,
      );
    }
    for (const [idx, name] of ["low", "expected", "high"].entries()) {
      await page.locator(".seg button").nth(idx).click();
      const { total, rows, savings } = await page.evaluate(() => last);
      const expected = estimates[name];
      close(total, expected.monthly_usd);
      rows.forEach((row, i) => close(row.cost, expected.features[i].usd));
      savings.forEach((saving, i) =>
        close(saving.usd, expected.savings[i].usd),
      );
    }
    await page.click("#reset");
    await page.fill("#n-customers", "0");
    assert.equal(await page.textContent("#total"), "$75.00");
    assert.equal(await page.textContent("#perUser"), "—");
    await page.fill("#n-customers", "40");
    await page.focus("#r-customers");
    await page.keyboard.press("ArrowRight");
    assert.equal(await page.inputValue("#n-customers"), "41");
    await page.click('[data-edit="0"]');
    await page.fill("#n-adopt", "70");
    await page.fill('input[data-field="units"]', "20");
    await page.click("#dialog summary");
    await page.fill('input[data-field="rate"]', "0.009");
    await page.click("#apply");
    await exportPlan();
    assert.deepEqual(
      read("export.json").features[0].adoption_pct,
      [35, 70, 35],
    );
    await page.locator(".tabs button").nth(1).click();
    // At 20 minutes the proposed 20.4 minutes would increase cost.
    assert.equal(await page.locator(".save").count(), 2);
    await page.locator(".tabs button").nth(2).click();
    await page.click("#scope");
    await page.keyboard.press("Escape");
    const p = read("demo.json");
    p.features[0].name = '</script><script>throw Error("unsafe")</script>';
    p.features[0].items = [{ model: "unknown", input: 500, output: 100 }];
    p.features[1].items = [
      {
        model: "claude-haiku-5-5",
        quantity: 23,
        batch: 10,
        input: 105000,
        output: 1200,
        cached_pct: 30,
        write_pct: 15,
      },
    ];
    fs.writeFileSync(file("input.json"), JSON.stringify(p));
    cli("report", file("input.json"));
    await load();
    assert.equal(await page.isVisible("#warning"), true);
    close(
      await page.evaluate(() => last.total),
      read("estimate.json").expected.monthly_usd,
    );
    await page.click('[data-edit="0"]');
    await page.fill('input[data-price="1"][data-field="input"]', "1");
    await page.fill('input[data-price="1"][data-field="output"]', "4");
    await page.click("#apply");
    assert.equal(await page.isVisible("#warning"), false);
    await exportPlan();
    assert.deepEqual(errors, []);
    assert.deepEqual(requests, []);
    console.log(
      "Passed Chrome scenarios, editing, partial pricing, JSON round trips, network isolation and eight viewport widths.",
    );
  } finally {
    await browser.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
