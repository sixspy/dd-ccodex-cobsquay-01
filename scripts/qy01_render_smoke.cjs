#!/usr/bin/env node
/* cobsquay-01 前端渲染冒烟：jsdom 加载真实 index.html + 本地 Vue3 + static/js 全部脚本，
 * 挂载真实 app，对接正在运行的服务（默认 http://127.0.0.1:14811），
 * 完全通过 DOM 操作走 登录 → 投喂 → 沙箱 → 正式册 → 拒帧廊 → 退出，
 * 断言关键文案与真实数据渲染、无控制台错误，并落盘各页 HTML 快照。
 *
 * 用法：node scripts/qy01_render_smoke.cjs [baseUrl] [jsdomModulePath]
 */
"use strict";
const fs = require("fs");
const path = require("path");

const BASE = process.argv[2] || "http://127.0.0.1:14811";
const JSDOM_PATH = process.argv[3] || "/tmp/jsdom-smoke/node_modules/jsdom";
const STATIC = path.resolve(__dirname, "..", "static");
const REPORT_DIR = path.resolve(__dirname, "..", "reports");

const { JSDOM } = require(JSDOM_PATH);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const failures = [];
  const pass = (name, ok, detail) => {
    console.log((ok ? "PASS" : "FAIL") + " · render/" + name + (detail ? " — " + detail : ""));
    if (!ok) failures.push(name);
  };

  const indexHtml = await (await globalThis.fetch(BASE + "/")).text();
  const dom = new JSDOM(indexHtml, {
    url: BASE + "/",
    pretendToBeVisual: true,
    runScripts: "outside-only",
  });
  const { window } = dom;
  const doc = window.document;
  const errors = [];
  window.addEventListener("error", (e) =>
    errors.push("window.error: " + ((e.error && e.error.stack) || e.message))
  );
  window.console.error = (...args) =>
    errors.push("console.error: " + args.map((a) => (a && a.stack ? a.stack : String(a))).join(" "));
  window.console.warn = () => {};

  // jsdom 无 fetch：用 Node fetch 补到被测服务（相对路径拼 BASE）
  window.fetch = (input, init) => globalThis.fetch(new URL(String(input), BASE).href, init);

  const run = (rel) => window.eval(fs.readFileSync(path.join(STATIC, rel), "utf8"));
  run("vendor/vue.global.prod.js");
  run("js/helppanels.js");
  run("js/api.js");
  run("js/views.js");
  run("js/app.js");

  const text = () => doc.body.textContent.replace(/\s+/g, " ");
  async function waitFor(needle, timeoutMs = 8000) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      if (text().includes(needle)) return true;
      await sleep(100);
    }
    return false;
  }
  const clickButton = (needle) => {
    const btn = [...doc.querySelectorAll("button")].find((b) => b.textContent.includes(needle) && !b.disabled);
    if (!btn) return false;
    btn.click();
    return true;
  };
  const snapshot = (name) =>
    fs.writeFileSync(path.join(REPORT_DIR, `render_${name}.html`), doc.getElementById("app").innerHTML);

  // ---- 登录页（真实 in-DOM 模板渲染）----
  pass("vue_app_mounted", !!doc.getElementById("app").__vue_app__, "#app.__vue_app__");
  pass("login_page_rendered", await waitFor("码头值班登录"), "登录页标题");
  pass("login_page_shows_task", text().includes("QY-END-MISS-01"), "登录页任务口径说明");
  snapshot("0_login");

  // ---- 真实点击登录（表单默认 quay01/quay01）----
  pass("login_button_clicked", clickButton("进入控制台"), "点击登录");
  pass("after_login_feed_page", await waitFor("cobsquay-01"), "登录后进入投喂页");
  await sleep(1200); // 等投喂页 meta/state/feeds 并发请求落定
  snapshot("1_feed");
  const feedText = text();
  pass("feed_policy_selector", feedText.includes("甲路径 · 即时拒写") && feedText.includes("乙路径 · 廊内草稿"), "口径分段控件");
  pass("feed_sample_identity", feedText.includes("QY-END-MISS-01") && feedText.includes("HOIST-ALPHA") && feedText.includes("甲一泊位"), "样本/泊位/吊具");
  pass("feed_consistency_green", feedText.includes("三处读口同源一致"), "投喂页同源一致徽标");
  pass("feed_checks_formal_zero", feedText.includes("本样本匹配 0 行（要求 0）"), "册面零增检查项");
  pass("feed_checks_refuse", /拒帧廊面：拒收\/草稿 \d+ 条（要求可读 ≥1）/.test(feedText), "拒帧廊可读检查项");
  pass("feed_recent_table_rows", doc.querySelectorAll(".table-panel tbody tr").length >= 2, "近期投喂表有数据行");

  // ---- 沙箱页 ----
  pass("nav_sandbox_clicked", clickButton("填充帧沙箱"), "导航到沙箱");
  pass("sandbox_page", await waitFor("刀1 复现"), "沙箱页刀1区");
  await sleep(500);
  pass("sandbox_cut1_clicked", clickButton("刀1 一键复现 QY-END-MISS-01"), "点击刀1复现");
  pass("sandbox_cut1_result", await waitFor("rejected"), "刀1返回 rejected");
  await sleep(800);
  const sbText = text();
  pass("sandbox_cut1_reason", sbText.includes("missing_end"), "刀1原因 missing_end");
  pass("sandbox_cut1_consistency", sbText.includes("三处读口同源一致"), "刀1同源面板");
  pass("sandbox_decode_clicked", clickButton("试解帧"), "点击试解帧");
  pass("sandbox_seal_red", await waitFor("封口灯：红"), "沙箱封口灯亮红");
  await sleep(300);
  pass("sandbox_seal_reason", text().includes("missing_end"), "红灯原因 missing_end");
  snapshot("2_sandbox");

  // ---- 正式册页 ----
  pass("nav_formal_clicked", clickButton("正式吊次册"), "导航到正式册");
  pass("formal_gate_panel", await waitFor("END 闸门 · QY-END-MISS-01 册面核对"), "册页 END 闸门面板");
  await sleep(800);
  const fmText = text();
  pass("formal_consistency", fmText.includes("三处读口同源一致"), "册页同源徽标");
  pass("formal_sample_match_zero", fmText.includes("本样本匹配 0 行"), "正式册无 QY 样本行");
  pass("formal_empty_or_rows", fmText.includes("册面暂无正式吊次") || doc.querySelectorAll("table tbody tr").length > 0, "册面表格渲染");
  snapshot("3_formal");

  // ---- 拒帧廊页 ----
  pass("nav_refuse_clicked", clickButton("拒帧廊"), "导航到拒帧廊");
  pass("refuse_page", await waitFor("拒帧廊 · 三读口同源"), "廊页同源区标题");
  await sleep(800);
  const rfText = text();
  pass("refuse_has_sample_rows", rfText.includes("QY-END-MISS-01"), "廊内有 QY-END-MISS-01 记录");
  pass("refuse_missing_end_pill", rfText.includes("缺END"), "缺END 原因 pill");
  pass("refuse_auto_rejected_label", rfText.includes("即时拒收"), "甲路径即时拒收核对态");
  pass("refuse_consistency", rfText.includes("三处读口同源一致"), "廊页同源徽标");
  pass("refuse_table_rows", doc.querySelectorAll("table tbody tr").length >= 5, "拒帧廊表格多行");
  snapshot("4_refuse");

  // ---- 退出 ----
  pass("logout_clicked", clickButton("退出"), "点击退出");
  pass("back_to_login", await waitFor("码头值班登录"), "退出回到登录页");
  snapshot("5_logout");

  const realErrors = errors.filter((e) => !/favicon|Failed to load resource|Could not load/i.test(e));
  pass("no_render_console_errors", realErrors.length === 0, realErrors.slice(0, 3).join(" | "));

  console.log(`\n渲染冒烟：${failures.length === 0 ? "全部通过" : "失败 " + failures.length + " 项: " + failures.join(", ")}`);
  process.exit(failures.length === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error("HARNESS_CRASH", e);
  process.exit(2);
});
