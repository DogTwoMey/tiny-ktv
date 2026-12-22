import { readFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright-core";

const [studio, version] = process.argv.slice(2);
const { port } = JSON.parse(readFileSync(join(studio, "launch.json"), "utf8"));
const token = readFileSync(join(studio, "access.token"), "ascii").trim();
if (!Number.isInteger(port) || !token || !version) throw new Error("Missing Studio launch details");

const browser = await chromium.launch();
const errors = [];
try {
  const page = await browser.newPage({ locale: "zh-CN", viewport: { width: 1366, height: 830 } });
  page.setDefaultTimeout(15000);
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") errors.push(message.text());
  });

  const skipGuide = page.getByRole("button", { name: "跳过教程" });
  await page.addLocatorHandler(skipGuide, () => skipGuide.click());

  async function verifyLibrary() {
    await page.getByText("本地服务运行中", { exact: true }).waitFor();
    await page.locator("h1").filter({ hasText: "我的曲库" }).waitFor();
    await page.getByText("添加新歌曲", { exact: true }).waitFor();
    await page.waitForFunction(() => Boolean(navigator.serviceWorker?.controller));
  }

  console.log("Checking installed Studio in Chromium: cold start");
  await page.goto(`http://127.0.0.1:${port}/#token=${encodeURIComponent(token)}`);
  await verifyLibrary();

  console.log("Checking reload with a stale, unversioned entry module");
  await page.evaluate(async prefix => {
    const entry = new URL(document.querySelector('script[type="module"][src]').src).pathname;
    if (!entry.startsWith(prefix)) throw new Error("Studio entry module is not scoped to this release");
    const legacy = await caches.open("tiny-ktv-shell-v5");
    await legacy.put(entry.replace(prefix, "/assets/"), new Response("cached", {
      headers: { "Content-Type": "text/plain" },
    }));
  }, `/assets/${version}/`);
  await page.reload();
  await verifyLibrary();

  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "网络与维护" }).click();
  await page.getByText(`当前版本 v${version} ·`).waitFor();
  if (errors.length) throw new Error("Studio reported browser errors");
  console.log(`Chromium verified the library, reload and settings for Studio v${version}.`);
} catch (error) {
  for (const message of [error.message, ...errors.slice(0, 5)]) {
    console.error(message.replaceAll(token, "[redacted]"));
  }
  process.exitCode = 1;
} finally {
  await browser.close();
}
