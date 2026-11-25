// One-off E2E check for ticket FPI-002 Phase E (not part of the shipped app).
import { chromium } from "playwright";

const BASE = process.env.DASHBOARD_URL || "http://localhost:3100/crop-view";
const results = [];

function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`);
}

const browser = await chromium.launch();
for (const width of [390, 1280]) {
  const page = await browser.newPage({ viewport: { width, height: 844 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

  await page.goto(BASE, { waitUntil: "networkidle" });

  // commodity select is the first select; state/district/mandi cascade after
  const selects = page.locator("select");
  check(`w${width}: selects present`, (await selects.count()) >= 3);
  await selects.nth(0).selectOption({ label: "Tomato" });
  // state select appears once commodities load
  await page.waitForTimeout(500);
  const stateSelect = page.locator("select").nth(2); // 0=commodity, 1=horizon, 2=state
  const stateOptions = await stateSelect.locator("option").allTextContents();
  check(`w${width}: state options include Andhra Pradesh`,
    stateOptions.some((t) => t.includes("Andhra Pradesh")),
    stateOptions.slice(0, 4).join("|"));
  await stateSelect.selectOption({ label: "Andhra Pradesh" });
  await page.waitForTimeout(500);
  await selects.nth(3).selectOption({ label: "Annamayya" });
  await page.waitForTimeout(500);
  await selects.nth(4).selectOption({ label: "Rayachoti APMC" });
  await page.waitForTimeout(1500);

  const body = await page.locator("body").innerText();
  check(`w${width}: shows net-price ranking`, /net price/i.test(body));
  check(`w${width}: shows Rayachoti APMC (origin)`, body.includes("Rayachoti APMC"));
  check(`w${width}: shows forecast table`, /forecast/i.test(body) && /day/i.test(body));
  check(`w${width}: shows arrival_date (stale rule)`, /arrival/i.test(body));
  check(`w${width}: no horizontal overflow`,
    (await page.evaluate(() =>
      document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)));
  check(`w${width}: no page errors`, errors.length === 0, errors.slice(0, 2).join("; "));
  await page.screenshot({ path: `e2e-crop-view-${width}.png`, fullPage: true });
  await page.close();
}
await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
