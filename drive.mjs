// 逐节驱动：量坐标 -> 真实鼠标点击 -> 轮询进度 -> 下一节
//   node drive.mjs --once          只跑第一节，验证链路
//   node drive.mjs --limit 5       跑前 5 节
//   node drive.mjs                 跑完 todo.json 里全部
//   node drive.mjs --fast          每 10s 采样一次
import fs from 'node:fs';

const HTTP = process.env.CDP_HTTP || 'http://127.0.0.1:9222';
// 课程参数从环境变量读；仓库里不放真实值。
//   CX_ENC / CX_COURSEID / CX_CLAZZID / CX_CPI
const ENC = process.env.CX_ENC || '<ENC>';
const C = {
  courseId: process.env.CX_COURSEID || '<COURSEID>',
  clazzid: process.env.CX_CLAZZID || '<CLAZZID>',
  cpi: process.env.CX_CPI || '<CPI>',
};

const argv = process.argv.slice(2);
const once = argv.includes('--once');
const fast = argv.includes('--fast');
const limitIdx = argv.indexOf('--limit');
const limit = limitIdx >= 0 ? Number(argv[limitIdx + 1]) : (once ? 1 : 1e9);

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let seq = 0;
    const pending = new Map();
    const t = setTimeout(() => reject(new Error('ws 超时')), 8000);
    ws.onopen = () => {
      clearTimeout(t);
      resolve({
        send(method, params = {}, ms = 20000) {
          const id = ++seq;
          ws.send(JSON.stringify({ id, method, params }));
          return new Promise((ok, bad) => {
            pending.set(id, { ok, bad });
            setTimeout(() => {
              if (pending.has(id)) { pending.delete(id); bad(new Error(method + ' 超时')); }
            }, ms).unref();
          });
        },
        close() { try { ws.close(); } catch (e) { } },
      });
    };
    ws.onmessage = (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.id && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id);
        m.error ? p.bad(new Error(JSON.stringify(m.error))) : p.ok(m.result);
      }
    };
    ws.onerror = () => { clearTimeout(t); reject(new Error('ws 连不上')); };
    ws.onclose = () => clearTimeout(t);
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const list = JSON.parse(fs.readFileSync('scratch/todo.json', 'utf8'));
const pages = (await fetch(HTTP + '/json/list').then((r) => r.json()))
  .filter((x) => x.type === 'page' && x.webSocketDebuggerUrl);
const target = pages.find((p) => p.url.includes('chaoxing')) || pages[0];
console.log('# 页面:', (target.url || '').slice(0, 90));

const c = await connect(target.webSocketDebuggerUrl);
await c.send('Page.enable');
await c.send('Runtime.enable');
await c.send('Debugger.enable');
await c.send('Debugger.setSkipAllPauses', { skip: true });

async function ev(expr, ctx) {
  const p = { expression: expr, returnByValue: true, awaitPromise: true, userGesture: true };
  if (ctx) p.contextId = ctx;
  const r = await c.send('Runtime.evaluate', p, 9000);
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result?.value;
}

// 致命错误必须退出：吞掉异常会让进程活着但主循环已死，watchdog 只按进程存活判断就永远看不到问题。
// 退出后 watchdog 会按 scratch/done.json 断点重启。
process.on('unhandledRejection', (e) => {
  console.log('  [unhandledRejection] ' + (e && e.message ? e.message : e));
  process.exit(1);
});
process.on('uncaughtException', (e) => {
  console.log('  [uncaughtException] ' + (e && e.message ? e.message : e));
  process.exit(1);
});

async function clickAt(x, y) {
  await c.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await c.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await c.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
}

// 在页面里找含某文本的最内层元素，返回其中心坐标（CSS 像素）
const RECT_JS = (re_src, maxLen) => `(() => {
  const re = new RegExp(${JSON.stringify(re_src)});
  const TXT = (e) => (e ? (e.textContent || '').trim().replace(/\\s+/g, ' ') : '');
  let best = null;
  const walk = (d) => {
    try { d.querySelectorAll('a,span,div,li,button,label').forEach((e) => {
      const t = TXT(e);
      if (!t || t.length > ${maxLen}) return;
      if (!re.test(t)) return;
      const r = e.getBoundingClientRect();
      if (r.width < 4 || r.height < 4) return;
      if (!best || t.length < best.len) best = { x: r.left + r.width / 2, y: r.top + r.height / 2, len: t.length, t };
    }); } catch (e) {}
    try { d.querySelectorAll('iframe').forEach((f) => { try { f.contentDocument && walk(f.contentDocument); } catch (e) {} }); } catch (e) {}
  };
  walk(document);
  return best;
})()`;

const VIDEO_JS = `(() => {
  const out = [];
  const walk = (d, dep) => {
    try { d.querySelectorAll('video').forEach((v) => out.push({
      dep, cur: Math.round(v.currentTime || 0),
      dur: isFinite(v.duration) ? Math.round(v.duration) : 0,
      paused: v.paused, muted: v.muted, rs: v.readyState
    })); } catch (e) {}
    try { d.querySelectorAll('iframe').forEach((f) => { try { f.contentDocument && walk(f.contentDocument, dep + 1); } catch (e) {} }); } catch (e) {}
  };
  walk(document, 0);
  return out;
})()`;

const PLAY_CHECK = `(async () => {
  const o = [];
  const walk = (d) => {
    try { d.querySelectorAll('video').forEach((v) => o.push(v)); } catch (e) {}
    try { d.querySelectorAll('iframe').forEach((f) => { try { f.contentDocument && walk(f.contentDocument); } catch (e) {} }); } catch (e) {}
  };
  walk(document);
  if (!o.length) return { n: 0, ok: false };
  const v = o[0];
  v.muted = true; v.volume = 0;
  let err = null;
  try { await Promise.race([v.play(), new Promise((r) => setTimeout(r, 5000))]); }
  catch (e) { err = e.name; }
  await new Promise((r) => setTimeout(r, 1500));
  return {
    n: o.length,
    ok: !err && v.readyState >= 2,
    err, rs: v.readyState,
    dur: isFinite(v.duration) ? Math.round(v.duration) : 0,
    cur: Math.round(v.currentTime || 0),
    net: v.networkState,
    mediaErr: v.error ? v.error.code : null,
  };
})()`;

const SWITCH_LINE = (name) => `(() => {
  const want = ${JSON.stringify(name)};
  const find = (d) => {
    let hit = null;
    try { d.querySelectorAll('label,li').forEach((e) => { if (!hit && (e.textContent || '').trim() === want) hit = e; }); } catch (e) {}
    if (hit) return hit;
    let r = null;
    try { d.querySelectorAll('iframe').forEach((f) => { try { if (r) return; f.contentDocument && (r = find(f.contentDocument)); } catch (e) {} }); } catch (e) {}
    return r;
  };
  const e = find(document);
  if (!e) return false;
  e.click();
  const inp = e.querySelector && e.querySelector('input');
  if (inp) { try { inp.click(); } catch (err) {} }
  return true;
})()`;

// 起播：失败就换 CDN 线路再来一次（公网1 常有坏源，公网2 通常可用）
async function ensurePlaying() {
  let last = null;
  for (let i = 0; i < 4; i++) {
    try { last = await ev(PLAY_CHECK); } catch (e) { last = { ok: false, err: e.message }; }
    if (last && last.ok) return last;
    const line = i === 0 ? '公网1' : (i === 1 ? '公网2' : null);
    if (line) {
      let sw = false;
      try { sw = await ev(SWITCH_LINE(line)); } catch (e) { }
      console.log(`  [switch] ${line} -> ${sw}`);
      await sleep(4000);
    } else {
      await sleep(3000);
    }
  }
  return last;
}

async function clickText(re, maxLen = 12, label = '') {
  const r = await ev(RECT_JS(re, maxLen));
  if (!r) { console.log(`  [miss] ${label || re}`); return false; }
  await clickAt(r.x, r.y);
  console.log(`  [click] ${label || r.t} @(${Math.round(r.x)},${Math.round(r.y)})`);
  return true;
}

function chapterUrl(kid) {
  return `https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=${C.courseId}` +
    `&clazzid=${C.clazzid}&chapterId=${kid}&cpi=${C.cpi}&enc=${ENC}&mooc2=1&ut=s`;
}

const DONE_FILE = 'scratch/done.json';
let doneSet = new Set();
try { doneSet = new Set(JSON.parse(fs.readFileSync(DONE_FILE, 'utf8'))); } catch (e) { }
if (doneSet.size) console.log(`# 断点：已完成 ${doneSet.size} 节，将跳过`);
const markDone = (kid) => {
  doneSet.add(kid);
  try { fs.writeFileSync(DONE_FILE, JSON.stringify([...doneSet], null, 1)); } catch (e) { }
};

let done = 0;
const failed = [];
for (const item of list.slice(0, limit)) {
  if (doneSet.has(item.kid)) {
    console.log(`\n--- skip ${item.kid} ${item.title} (已完成)`);
    continue;
  }
  console.log(`\n=== [${done + 1}/${Math.min(list.length, limit)}] ${item.kid} ${item.title} ===`);
  try { await c.send('Page.navigate', { url: chapterUrl(item.kid) }); }
  catch (e) { console.log('  [warn] 导航失败: ' + e.message); }
  await sleep(6000);
  await c.send('Page.bringToFront');

  // 1) 切到「2 学习内容」
  for (let i = 0; i < 4; i++) {
    let vids0 = [];
    try { vids0 = await ev(VIDEO_JS) || []; } catch (e) { }
    if (vids0.length) break;
    await clickText('学习内容', 12, '学习内容');
    await sleep(2500);
  }
  await sleep(2000);

  // 2) 直接 play()：videojs 的 preload=none，点按钮不加载，play() 才拉流
  let vids = [];
  try { vids = await ev(VIDEO_JS) || []; } catch (e) { console.log('  [warn] 读 video 失败'); }
  console.log('  video:', JSON.stringify(vids));
  if (vids.length) {
    const pr = await ensurePlaying();
    console.log('  play:', JSON.stringify(pr));
    if (!pr || !pr.ok) {
      // 起播失败 ≠ 看完：不写 done.json，留给下一轮重启重试，否则这节会被永久跳过
      console.log('  [warn] 起播失败，本节留待重试（不记 done）');
      failed.push(`${item.kid} ${item.title}`);
      continue;
    }
  } else {
    console.log('  [warn] 本节没检测到 video（可能是文档/测验节）');
    markDone(item.kid);
    done++;
    continue;
  }

  // 3) 轮询到 92%
  const t0 = Date.now();
  let last = -1;
  let stalled = 0;
  while (Date.now() - t0 < 3600_000) {
    await sleep(fast ? 10000 : 20000);
    let v = [];
    try { v = await ev(VIDEO_JS); } catch (e) { console.log('  poll err', e.message); continue; }
    const good = v.filter((x) => x.dur > 1);
    if (!good.length) { console.log('  ...无有效时长'); continue; }
    const cur = good.reduce((a, x) => a + x.cur, 0);
    const dur = good.reduce((a, x) => a + x.dur, 0);
    const ratio = cur / dur;
    process.stdout.write(`  ${cur}/${dur}s ${(ratio * 100).toFixed(0)}%${good.every((x) => x.paused) ? ' paused' : ''}\r`);
    if (cur === last) {
      stalled++;
      if (stalled % 3 === 0) {
        try { await ev(`(async () => {
          const o = [];
          const w = (d) => {
            try { d.querySelectorAll('video').forEach((v) => o.push(v)); } catch (e) {}
            try { d.querySelectorAll('iframe').forEach((f) => { try { f.contentDocument && w(f.contentDocument); } catch (e) {} }); } catch (e) {}
          };
          w(document);
          for (const v of o) {
            try {
              v.muted = true; v.volume = 0;
              await Promise.race([v.play(), new Promise((r) => setTimeout(r, 4000))]);
            } catch (e) { }
          }
          return o.length;
        })()`); } catch (e) { console.log('  nudge err ' + e.message); }
      }
    }
    else stalled = 0;
    last = cur;
    if (ratio >= 0.92) { console.log(`\n  ✔ 达标 ${(ratio * 100).toFixed(0)}%`); break; }
  }
  markDone(item.kid);
  done++;
}

console.log(`\n完成 ${done} 节`);
if (failed.length) console.log('起播失败待重试：\n' + failed.map((x) => '  ' + x).join('\n'));
c.close();
process.exit(0);
