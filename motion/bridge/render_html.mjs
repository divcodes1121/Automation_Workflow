// Render a seekable HTML page to a transparent PNG sequence, one frame per 1/fps.
//
//   node render_html.mjs job.json
//
// job.json: { page, out_dir, width, height, fps, duration, props, chrome }
//
// The page is seeked, never played, so every frame is deterministic. Seek contract,
// first match wins (covers what the installed skills produce):
//   1. window.__seek(t)            - the page's own seek function (may return a Promise)
//   2. window.__timelines          - GSAP / HyperFrames / motion-kit timelines, by name
//   3. document.getAnimations()    - CSS @keyframes / transitions / Web Animations
// Before any script runs the page gets window.__props (the clip's data) and
// window.__MOTION = {fps, duration, width, height}. A page may set window.__ready to a
// Promise (fonts, images, lottie data) and it is awaited before frame 0.
// The background is transparent unless the page paints one.

import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import puppeteer from "puppeteer-core";

const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const { page: pagePath, out_dir, width, height, fps, duration } = job;
const frames = Math.max(1, Math.round(duration * fps));
fs.mkdirSync(out_dir, { recursive: true });

const browser = await puppeteer.launch({
  executablePath: job.chrome,
  headless: true,
  args: ["--allow-file-access-from-files", "--hide-scrollbars", "--mute-audio",
         "--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb"],
});
let failed = null;
try {
  const page = await browser.newPage();
  page.on("pageerror", (e) => { failed = failed || `page error: ${e.message}`; });
  page.on("console", (m) => { if (m.type() === "error") console.error(`[page] ${m.text()}`); });
  await page.setViewport({ width, height, deviceScaleFactor: 1 });
  await page.evaluateOnNewDocument((props, meta) => {
    window.__props = props;
    window.__MOTION = meta;
  }, job.props || {}, { fps, duration, width, height });
  await page.goto(pathToFileURL(path.resolve(pagePath)).href, { waitUntil: "load" });
  await page.evaluate(async () => {
    if (document.fonts) await document.fonts.ready;
    if (window.__ready && typeof window.__ready.then === "function") await window.__ready;
  });
  if (failed) throw new Error(failed);

  for (let i = 0; i < frames; i++) {
    const t = i / fps;
    await page.evaluate(async (t) => {
      if (typeof window.__seek === "function") {
        await window.__seek(t);
      } else if (window.__timelines) {
        for (const tl of Object.values(window.__timelines)) {
          tl.pause();
          tl.totalTime ? tl.totalTime(t, false) : tl.seek(t, false);
        }
      }
      for (const a of document.getAnimations()) {  // CSS keyframes + WAAPI, always
        a.pause();
        a.currentTime = t * 1000;
      }
    }, t);
    if (failed) throw new Error(failed);
    const file = path.join(out_dir, String(i).padStart(5, "0") + ".png");
    await page.screenshot({ path: file, omitBackground: true, type: "png", optimizeForSpeed: true });
    if (i % 30 === 0) console.log(`@@clip ${i}/${frames}`);
  }
  console.log(JSON.stringify({ frames }));
} finally {
  await browser.close();
}
if (failed) { console.error(failed); process.exit(2); }
