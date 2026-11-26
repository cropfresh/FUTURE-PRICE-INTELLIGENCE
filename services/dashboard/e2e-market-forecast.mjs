// One-off E2E check for ticket FPI-004 (not part of the shipped app).
// Flow A: Ragi + Kolar + 100 km — real db has no fresh Ragi near Kolar, so
//         the page must show the no-data warning and NO invented prices.
// Flow B: Maize + Balaghat + 100 km — real blended forecast + mandi list.
// Run: node e2e-market-forecast.mjs   (dashboard dev server must be running)
import { chromium } from "playwright";

const BASE = process.env.DASHBOARD_URL || "http://localhost:3200/forecast";
const results = [];

function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`);
}

async function pickCommodity(page, text) {
  const input = page.locator('input[aria-label="Search commodity"]');
  await input.click();
  await input.fill(text);
  await page.locator(".search-list button", { hasText: text }).first().click();
}

async function pickPlace(page, state, district) {
  await page.getByTestId("state-select").selectOption({ label: state });
  await page.waitForTimeout(800);
  await page.getByTestId("district-select").selectOption({ label: district });
  await page.waitForTimeout(800);
}

const browser = await chromium.launch();
{
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await page.goto(BASE, { waitUntil: "networkidle" });

  // ---- Flow A: Ragi + Kolar + 100 km → honest no-data ----
  await pickCommodity(page, "Ragi");
  check("A: commodity selected", (await page.locator("body").innerText()).includes("Ragi"));
  await pickPlace(page, "Karnataka", "Kolar");
  await page.getByRole("radio", { name: "100 km" }).click();
  await page.waitForSelector('[data-testid="mandi-list"]', { timeout: 20000 });
  const bodyA = await page.locator("body").innerText();
  check("A: no-data warning shown",
    /no mandi within 100 km has price data/i.test(bodyA), bodyA.slice(0, 120));
  check("A: no invented price", !/₹\s*[\d,]+/.test(
    await page.locator('[data-testid="best-price"]').innerText()));
  check("A: nearby mandi list present",
    (await page.locator('[data-testid="mandi-row"]').count()) > 0);
  check("A: forecast card says no forecast",
    /no forecast available/i.test(bodyA));
  await page.screenshot({ path: "e2e-market-ragi-kolar-390.png", fullPage: true });
  await page.close();
}
{
  // ---- Flow B: Maize + Balaghat + 100 km → mandis + 7-day chart ----
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await page.goto(BASE, { waitUntil: "networkidle" });

  await pickCommodity(page, "Maize");
  await pickPlace(page, "Madhya Pradesh", "Balaghat");
  await page.getByRole("radio", { name: "100 km" }).click();
  await page.waitForSelector('[data-testid="mandi-list"]', { timeout: 20000 });
  const rows = await page.locator('[data-testid="mandi-row"]').count();
  check("B: nearby mandi rows", rows > 0, `${rows} rows`);
  const bodyB = await page.locator("body").innerText();
  check("B: mandi rows show distance", /\d+(\.\d+)? km/.test(bodyB));
  check("B: blended scope label",
    /nearby-market blended forecast|mandi-specific forecast/i.test(bodyB),
    bodyB.slice(0, 80));

  // 7-day forecast → chart with confidence band
  await page.getByRole("radio", { name: "7 days" }).click();
  await page.waitForTimeout(2500);
  const chart = page.locator('[data-testid="forecast-card"] svg.chart');
  check("B: forecast chart visible", (await chart.count()) > 0);
  check("B: confidence label shown", /confidence/i.test(bodyB));
  check("B: last-updated line", /last updated:/i.test(bodyB));
  check("B: no horizontal overflow",
    (await page.evaluate(() =>
      document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)));
  check("B: no page errors", errors.length === 0, errors.slice(0, 2).join("; "));
  await page.screenshot({ path: "e2e-market-maize-balaghat-1280.png", fullPage: true });
  await page.close();
}
await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
