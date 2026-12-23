// Run with Node and Playwright against a local, disposable server.
const { chromium } = require("playwright");
const { randomUUID } = require("node:crypto");
const assert = require("node:assert/strict");
const url = process.argv[2] || "http://127.0.0.1:8000";
const email = randomUUID() + "@example.com",
  password = randomUUID();
async function main() {
  const browser = await chromium.launch({ channel: process.env.BROWSER || "msedge", headless: true });
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    page.setDefaultTimeout(10000);
    const click = (selector) => page.locator(selector).click();
    const wait = async () => {
      await page.waitForSelector("#send:enabled", { state: "attached", timeout: 80000 });
    };
    async function say(text) {
      await page.fill("#prompt", text);
      await page.keyboard.press("Enter");
      await wait();
    }
    const check = async (selector, expected) =>
      assert.match(await page.innerText(selector), expected);
    async function open() {
      await page.goto(url);
      await page.waitForSelector("#profile b", { state: "attached" });
      await page.waitForLoadState("networkidle");
    }
    async function width(w, h) {
      await page.setViewportSize({ width: w, height: h });
      assert.equal(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
        true,
        "Overflow at " + w,
      );
    }
    await open();
    await click("#theme");
    for (const w of [320, 375, 430, 768, 1024, 1366, 1536]) await width(w, 800);
    await click("#theme");
    await click("#login");
    await click("#switch");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.fill("#budget", "1000");
    await page.fill("#label", "Demo kitchen");
    await click("#save");
    await page.waitForSelector("#modal", { state: "hidden" });
    await wait();
    await check("#login", /Account/);
    await click("#edit");
    await page.fill("#label", "Test kitchen");
    await click("#save");
    await wait();
    await click("#browse");
    await page.waitForSelector(".dish");
    await page.fill("#price", "299");
    await page.fill("#eta", "30");
    await page.check("#spice");
    await click("#filters button");
    await wait();
    await page.locator(".kitchen").first().click();
    await wait();
    await check(".trace", /get_menu/);
    await click("#new");
    await wait();
    await say("Show me spicy vegetarian food in 30 minutes, no peanuts");
    await check(".trace", /search_restaurants/);
    await page.locator(".dish .soft").first().click();
    await wait();
    await check("#count", /1/);
    await say("make it two");
    await check("#count", /2/);
    await page.locator(".step button").first().click();
    await wait();
    await check("#count", /1/);
    await click(".preview .actions .soft");
    await wait();
    await check("#turns", /No order placed/);
    await click("#cart .primary");
    await wait();
    await click(".preview .actions .primary");
    await wait();
    await check("#tracking", /Placed|Accepted/);
    await check("#count", /0/);
    await page.waitForFunction(
      () => document.getElementById("tracking").innerText.includes("Accepted"),
      null,
      { timeout: 23000 },
    );
    await check("#turns", /Order update/);
    await say("track order");
    await click("#tracking button");
    await wait();
    await check("#tracking", /Cancelled/);
    const calls = await page.locator(".trace").allInnerTexts();
    for (const tool of [
      "add_to_cart",
      "view_cart",
      "preview_order",
      "place_order",
      "track_order",
      "cancel_order",
    ])
      assert.ok(calls.join(" ").includes(tool));
    await click("#login");
    await click("#logout");
    await wait();
    await click("#login");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await click("#save");
    await wait();
    await check("#tracking", /Cancelled/);
    await click("#login");
    await click("#logout");
    await wait();
    await width(390, 844);
    await say(
      "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
    );
    await check(".preview", /272/);
    await width(375, 800);
    await click("#openCart");
    await check("#cart", /272/);
    await click("#clear");
    await wait();
    await check("#count", /0/);
    await click("#closeCart");
    assert.deepEqual(errors, []);
    console.log(
      "Passed: responsive layout, theme, account, profile, menu, chat, MCP edits, checkout, SSE updates, tracking, cancellation, login and mobile guest cart",
    );
  } catch (err) {
    const p = browser.contexts()[0]?.pages()[0];
    if (p) console.error((await p.locator("body").innerText()).slice(-940));
    throw err;
  } finally {
    await browser.close();
  }
}
main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
