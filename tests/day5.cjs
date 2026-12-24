// Only run against a disposable local DB. Supply an optional WAV saying "show me something spicy under 300 rupees".
const { chromium } = require("playwright");
const { resolve, join } = require("node:path");
const assert = require("node:assert/strict");
const [base, wav] = process.argv.slice(2);
assert(["localhost", "127.0.0.1"].includes(new URL(base).hostname));
async function main() {
  const browser = await chromium.launch({
    channel: process.env.BROWSER || "msedge",
    headless: true,
    args: [
      "--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream",
      ...(wav ? ["--use-file-for-fake-audio-capture=" + resolve(wav)] : []),
    ],
  });
  const page = await browser.newPage({ viewport: { width: 1366, height: 810 } });
  const errors = [];
  const shot = async (name) => {
    if (process.env.SHOTS)
      await page.screenshot({ path: join(process.env.SHOTS, name + ".png"), animations: "disabled" });
  };
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("dialog", (d) => d.accept());
  page.setDefaultTimeout(14000);
  await page.addInitScript(() => {
    window.SpeechRecognition = class {
      start() {
        window.requestedLanguage = this.lang;
        setTimeout(() => {
          this.onresult({ results: [[{ transcript: "हाँ" }]] });
          this.onend();
        }, 20);
      }
      stop() {
        this.onend();
      }
    };
    window.spoken = [];
    window.speechSynthesis.speak = (utterance) => {
      window.spoken.push(utterance.text);
      utterance.onend(new Event("end"));
    };
  });
  try {
    await page.goto(base);
    await page.waitForLoadState("networkidle");
    const click = (s) => page.locator(s).click();
    const say = async (msg) => {
      await page.fill("#prompt", msg);
      await click("#send");
      await page.waitForSelector("#send:enabled");
    };
    await shot("home");
    if (wav) {
      await click("#mic");
      await page.waitForSelector('#mic[aria-label="Stop recording"]');
      await page.waitForTimeout(4250);
      const transcription = page.waitForResponse((r) => r.url().includes("/voice/transcribe"), {
        timeout: 45000,
      });
      await click("#mic");
      const result = await transcription;
      assert.equal(result.status(), 200, await result.text());
      await page.waitForSelector("#send:enabled");
      const draft = await page.inputValue("#prompt");
      console.log("Synthetic speech draft", draft);
      assert.match(draft, /spicy/i);
      assert.equal(await page.locator(".reply").count(), 0);
      assert(await page.isEditable("#prompt"));
      await shot("voice");
    }
    await page.selectOption("#language", "hi");
    await page.route("**/api/voice", (route) => route.fulfill({ json: { local: false } }));
    await page.fill("#prompt", "");
    await click("#mic");
    await page.waitForFunction(() => document.querySelector("#prompt").value === "हाँ");
    assert.equal(await page.evaluate(() => window.requestedLanguage), "hi-IN");
    assert.equal(await page.locator(".reply").count(), 0);
    await page.unroute("**/api/voice");
    await say("Kuch teekha veg ₹300 ke andar, 30 minute mein, moongphali mat dena");
    assert.match(await page.innerText(".answer"), /try kijiye/i);
    await click(".listen");
    assert.match(await page.evaluate(() => window.spoken[0]), /272 rupees/);
    await say("pehla wala add karo");
    assert.match(await page.innerText(".preview .safe"), /peanut.*300.*30 min/i);
    await shot("review");
    await page.setViewportSize({ width: 375, height: 812 });
    await shot("mobile");
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await say("haan nahi");
    assert.equal(await page.locator(".preview .actions").count(), 0);
    await say("bill dikhao");
    await say("haan");
    assert.match(await page.innerText("#tracking"), /placed/i);
    await page.setViewportSize({ width: 1366, height: 810 });
    if (!process.env.FAST) {
      await page.waitForSelector("#usual:not([hidden])", { timeout: 73000 });
      assert.match(await page.innerText("#usualDish"), /Dosa/);
      await page.reload();
      await page.waitForSelector("#showUsual");
      await shot("usual");
      await click("#showUsual");
      await page.waitForSelector(".dish");
      assert.equal(await page.innerText("#count"), "0");
      await click("#forgetUsual");
      await page.waitForSelector("#usual", { state: "hidden" });
      await page.reload();
      await page.waitForLoadState("networkidle");
      assert(await page.isHidden("#usual"));
    }
    assert.deepEqual(errors, []);
    console.log("Browser passed. WAV", Boolean(wav), "Delivery and memory", !process.env.FAST);
  } catch (e) {
    await shot("failure");
    console.error(errors, (await page.locator("body").innerText()).slice(-425));
    throw e;
  } finally {
    await browser.close();
  }
}
main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
