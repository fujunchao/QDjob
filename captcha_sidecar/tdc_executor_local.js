/**
 * tdc_executor_local.js — 与 crack-tcaptcha 的 tdc_executor.js 等价，
 * 但支持直接喂本地 tdc.js 文件内容（QDjob 只给文件，不给 URL）。
 *
 * Input (stdin JSON):
 *   { tdc_source, ua, trajectory:{kind,points,total_ms}, debug }
 *   TDC 源码通过标准输入传递，避免临时文件和动态 URL 能力。
 * Output (stdout JSON): { collect, eks, tokenid, tlg }
 */

"use strict";

const { JSDOM } = require("jsdom");

const envPatch = require("./env_patch");
const invariants = require("./invariants");
const eventDispatch = require("./event_dispatch");

const LANDING = "https://turing.captcha.gtimg.com/1/template/drag_ele.html";
const REFERER = "https://turing.captcha.gtimg.com/";

function log(msg) {
  process.stderr.write(`[tdc_executor_local] ${msg}\n`);
}

async function waitForTDC(win, timeoutMs = 5000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (win.TDC) return true;
    await new Promise((r) => setTimeout(r, 50));
  }
  return false;
}

async function loadSource(input) {
  if (typeof input.tdc_source !== "string" || input.tdc_source.length < 100) {
    throw new Error("no valid tdc_source provided");
  }
  if (Buffer.byteLength(input.tdc_source, "utf8") > 4 * 1024 * 1024) {
    throw new Error("tdc_source too large");
  }
  return input.tdc_source;
}

async function main() {
  let raw = "";
  for await (const chunk of process.stdin) raw += chunk;
  const input = JSON.parse(raw);
  const { ua, trajectory, debug } = input;

  const tdcSource = await loadSource(input);
  if (!tdcSource || tdcSource.length < 100) throw new Error("tdc source empty/too small");
  if (debug) log(`tdc source: ${tdcSource.length} bytes`);

  const dom = new JSDOM(`<!DOCTYPE html><html><head></head><body></body></html>`, {
    url: LANDING,
    referrer: REFERER,
    userAgent: ua,
    pretendToBeVisual: true,
    runScripts: "dangerously",
  });
  const win = dom.window;

  envPatch.apply(win);
  if (debug) log("env_patch applied");

  const script = win.document.createElement("script");
  script.textContent = tdcSource;
  win.document.head.appendChild(script);

  const ready = await waitForTDC(win, 5000);
  if (!ready) {
    const keys = Object.keys(win).filter((k) => /tdc|tencent|chaos/i.test(k));
    throw new Error("TDC global not found. Candidates: " + JSON.stringify(keys));
  }
  if (debug) log("TDC global ready");

  invariants.apply(win);
  await eventDispatch.dispatch(win, trajectory);
  if (debug) log(`dispatched kind=${trajectory.kind} points=${trajectory.points.length}`);

  await new Promise((r) => setTimeout(r, 250));

  let collect = "";
  let info = "";
  let tokenid = "";
  try {
    collect = typeof win.TDC.getData === "function" ? win.TDC.getData(true) : "";
  } catch (e) {
    log(`getData error: ${e.message || e}`);
  }
  try {
    const r = typeof win.TDC.getInfo === "function" ? win.TDC.getInfo() : "";
    if (r && typeof r === "object") {
      info = r.info || r.eks || r.data || JSON.stringify(r);
      tokenid = r.tokenid || "";
    } else {
      info = String(r || "");
    }
  } catch (e) {
    log(`getInfo error: ${e.message || e}`);
  }

  if (debug) log(`collect_len=${String(collect).length} eks_len=${String(info).length}`);

  process.stdout.write(
    JSON.stringify({
      collect: String(collect || ""),
      eks: String(info || ""),
      tokenid: String(tokenid || ""),
      tlg: String(collect || "").length,
    })
  );
  dom.window.close();
}

main().catch((err) => {
  process.stderr.write(String(err && err.stack ? err.stack : err));
  process.exit(1);
});
