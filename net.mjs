// CDP 网络抓包：记录页面发出的所有请求，含 URL / 方法 / 状态 / POST 体。
//   node net.mjs                 # 抓 20 秒
//   node net.mjs 45              # 抓 45 秒
//   node net.mjs 45 --url knowledge
//   node net.mjs --filter multimedia,log,cards
import fs from 'node:fs';

const HTTP = process.env.CDP_HTTP || 'http://127.0.0.1:9222';
const argv = process.argv.slice(2);
let secs = 20, needle = null, filter = null, outFile = null;
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === '--url') needle = argv[++i];
  else if (argv[i] === '--filter') filter = argv[++i].split(',').filter(Boolean);
  else if (argv[i] === '--out') outFile = argv[++i];
  else if (/^\d+$/.test(argv[i])) secs = Number(argv[i]);
}

async function listTargets() {
  const r = await fetch(HTTP + '/json/list');
  if (!r.ok) throw new Error('GET /json/list -> ' + r.status);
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
        send(method, params = {}) {
          const id = ++seq;
          ws.send(JSON.stringify({ id, method, params }));
          return new Promise((ok, bad) => {
            pending.set(id, { ok, bad });
            setTimeout(() => { if (pending.has(id)) { pending.delete(id); bad(new Error(method + ' 超时')); } }, 60000);
          });
        },
        on(fn) { listeners.push(fn); },
        close() { ws.close(); },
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

const list = await listTargets();
const pages = list.filter((t) => t.type === 'page' && t.webSocketDebuggerUrl);
const target = needle ? pages.find((t) => (t.url || '').includes(needle)) : pages[0];
if (!target) {
  console.error('没找到页面。现有:\n' + pages.map((p) => '  ' + p.url.slice(0, 120)).join('\n'));
  process.exit(1);
}
console.error(`# 抓包目标: ${target.title}\n# ${target.url.slice(0, 140)}\n# 持续 ${secs}s …`);

const c = await connect(target.webSocketDebuggerUrl);
const reqs = new Map();
const rows = [];

await c.send('Network.enable', { maxPostDataSize: 65536 });
await c.send('Page.enable');

c.on(async (m) => {
  if (m.method === 'Network.requestWillBeSent') {
    const r = m.params.request;
    reqs.set(m.params.requestId, {
      id: m.params.requestId,
      method: r.method,
      url: r.url,
      type: m.params.type,
      post: r.postData || '',
      status: null,
      mime: null,
      t: Date.now(),
    });
  } else if (m.method === 'Network.responseReceived') {
    const q = reqs.get(m.params.requestId);
    if (q) { q.status = m.params.response.status; q.mime = m.params.response.mimeType; }
  } else if (m.method === 'Network.loadingFinished') {
    const q = reqs.get(m.params.requestId);
    if (q) { q.done = true; rows.push(q); reqs.delete(m.params.requestId); }
  }
});

await new Promise((r) => setTimeout(r, secs * 1000));

for (const q of reqs.values()) rows.push(q);

const keep = rows.filter((r) => {
  if (!filter) return true;
  return filter.some((f) => r.url.toLowerCase().includes(f.toLowerCase()));
});

const lines = keep.map((r) => {
  const u = r.url.length > 220 ? r.url.slice(0, 220) + '…' : r.url;
  let s = `[${r.status ?? '-'}] ${r.method} ${u}`;
  if (r.post) s += `\n        POST: ${r.post.slice(0, 300)}`;
  return s;
});

const report = `# ${target.title}\n# 共 ${rows.length} 请求，命中 ${keep.length}\n\n` + lines.join('\n');
if (outFile) fs.writeFileSync(outFile, report, 'utf8');
console.log(report);
c.close();
