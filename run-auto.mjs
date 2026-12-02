// 单连接驱动：注入自动播放脚本 -> 导航 -> 保持连接并实时打印状态。
//   node run-auto.mjs "<studentstudy URL>" 3600
// 参数2 是运行秒数（默认 1800）。Ctrl+C 可中断。
import fs from 'node:fs';

const HTTP = process.env.CDP_HTTP || 'http://127.0.0.1:9222';
const url = process.argv[2];
const secs = Number(process.argv[3] || 1800);
if (!url) {
  console.error('用法: node run-auto.mjs "<url>" [秒数]');
  process.exit(2);
}
const SRC = fs.readFileSync('js/auto.js', 'utf8');

async function listTargets() {
  const r = await fetch(HTTP + '/json/list');
  return r.json();
}

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let seq = 0;
    const pending = new Map();
    const listeners = [];
    const t = setTimeout(() => reject(new Error('ws 超时')), 8000);
    ws.onopen = () => {
      clearTimeout(t);
      resolve({
        send(method, params = {}, timeout = 60000) {
          const id = ++seq;
          ws.send(JSON.stringify({ id, method, params }));
          return new Promise((ok, bad) => {
            pending.set(id, { ok, bad });
            setTimeout(() => {
              if (pending.has(id)) { pending.delete(id); bad(new Error(method + ' 超时')); }
            }, timeout);
          });
        },
        on(fn) { listeners.push(fn); },
        close() { try { ws.close(); } catch (e) { } },
      });
    };
    ws.onmessage = (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.id && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id);
        m.error ? p.bad(new Error(JSON.stringify(m.error))) : p.ok(m.result);
        return;
      }
      if (m.method) listeners.forEach((f) => f(m));
    };
    ws.onerror = () => { clearTimeout(t); reject(new Error('ws 连不上')); };
    ws.onclose = () => clearTimeout(t);
  });
}

const pages = (await listTargets()).filter((x) => x.type === 'page' && x.webSocketDebuggerUrl);
const target = pages.find((p) => p.url.includes('chaoxing')) || pages[0];
if (!target) { console.error('没有可用页面'); process.exit(1); }

console.log('# target:', target.url.slice(0, 110));
const c = await connect(target.webSocketDebuggerUrl);

await c.send('Page.enable');
await c.send('Runtime.enable');
const reg = await c.send('Page.addScriptToEvaluateOnNewDocument', { source: SRC });
console.log('# 注入 id =', reg.identifier);

c.on((m) => {
  if (m.method === 'Runtime.consoleAPICalled') {
    const a = (m.params.args || []).map((x) => x.value ?? x.description ?? '').join(' ');
    if (a.includes('[cx]') || a.includes('cx')) console.log(`[${new Date().toLocaleTimeString()}]`, a.slice(0, 200));
  } else if (m.method === 'Page.frameNavigated' && !m.params.frame.parentId) {
    console.log(`[${new Date().toLocaleTimeString()}] 导航 ->`, m.params.frame.url.slice(0, 110));
  } else if (m.method === 'Page.javascriptDialogOpening') {
    console.log(`[${new Date().toLocaleTimeString()}] 弹窗:`, m.params.message.slice(0, 80));
    c.send('Page.handleJavaScriptDialog', { accept: true }).catch(() => { });
  }
});

console.log('# 导航到章节…');
await c.send('Page.navigate', { url });
console.log(`# 运行 ${secs}s，Ctrl+C 结束`);

const t0 = Date.now();
const timer = setInterval(() => {
  const el = ((Date.now() - t0) / 1000).toFixed(0);
  if (Number(el) >= secs) {
    console.log('# 到时，退出');
    clearInterval(timer);
    c.close();
    process.exit(0);
  }
}, 5000);

process.on('SIGINT', () => { console.log('\n# 手动结束'); c.close(); process.exit(0); });

await new Promise(() => { });