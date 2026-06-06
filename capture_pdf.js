const { chromium } = require("playwright");
const fs = require("node:fs");

const URL = process.env.TABCLINIC_URL || "http://127.0.0.1:8767/?export=merged";
const WIDTH = 2048;
const HEIGHT = 1260;

(async () => {
  fs.mkdirSync("exports", { recursive: true });
  const browser = await chromium.launch({
    headless: true
  });

  const page = await browser.newPage({
    viewport: { width: WIDTH, height: HEIGHT },
    deviceScaleFactor: 2
  });

  await page.goto(URL, {
    waitUntil: "domcontentloaded"
  });

  await page.waitForLoadState("networkidle").catch(() => {});

  await page.waitForSelector(".app-shell", {
    timeout: 10000
  });

  await page.waitForTimeout(1500);

  await page.pdf({
    path: "exports/tabclinic-final-result.pdf",
    width: `${WIDTH}px`,
    height: `${HEIGHT}px`,
    printBackground: true,
    margin: { top: "0", right: "0", bottom: "0", left: "0" }
  });

  await browser.close();
})();
