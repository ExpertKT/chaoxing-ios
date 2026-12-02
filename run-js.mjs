// 在指定 CDP 页面（或 iframe）里执行一个 .js 文件。
//   node run-js.mjs js/scan.js
//   node run-js.mjs js/scan.js --frame studentcourse --timeout 280
import fs from 'node:fs';

const HTTP = process.env.CDP_HTTP || 'http://127.0.0.1:9222';

function parseArgs(argv) {
  const o = { file: null, url: null, frame: null, timeout: 240000 };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--url') o.url = argv[++i];
    else if (argv[i] === '--frame') o.frame = argv[++i];
    else if (argv[i] === '--timeout') o.timeout = Number(argv[++i]);
    else if (!o.file) o.file = argv[i];
  }
  return o;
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
    const t = setTimeout(() => reject(new Error('ws 超时')), 8000);
    ws.onopen = () => {
      clearTimeout(t);
      resolve({
        send(method, params = {}, timeout = 0) {
          const id = ++seq;
          ws.send(JSON.stringify({ id, method, params }));
          return new Promise((ok, bad) => {
            pending.set(id, { ok, bad });
            const ms = timeout || 60000;
            setTimeout(() => {
              if (pending.has(id)) { pending.delete(id); bad(new Error(method + ' 超时 ' + ms + 'ms')); }
            }, ms).unref();
          });
        },
        close() { ws.close(); },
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

function pickTarget(list, needle) {
  const pages = list.filter((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  if (!needle) return pages[0];
  const hit = pages.find((t) => (t.url || '').includes(needle));
  if (!hit) throw new Error('没有 URL 含 "' + needle + '" 的页面:\n' +
    pages.map((t) => '  ' + t.url.slice(0, 130)).join('\n'));
  return hit;
}

async function frameContext(c, needle) {
  // Page.getFrameTree 不需要 Page.enable；省掉 enable 能少等一大截
  const tree = await c.send('Page.getFrameTree');
  const frames = [];
  const walk = (n) => { frames.push(n.frame); (n.childFrames || []).forEach(walk); };
  walk(tree.frameTree);
  let f = frames[0];
  if (needle) {
    const hit = frames.find((x) => (x.url || '').includes(needle));
    if (!hit) throw new Error('没有 URL 含 "' + needle + '" 的 frame:\n' +
      frames.map((x) => '  ' + (x.url || '(空)').slice(0, 140)).join('\n'));
    f = hit;
  }
  const { executionContextId } = await c.send('Page.createIsolatedWorld', {
    frameId: f.id, worldName: 'cx-ctl', grantUniveralAccess: true,
  });
  return { contextId: executionContextId, url: f.url };
}

const args = parseArgs(process.argv.slice(2));
if (!args.file) {
  console.error('用法: node run-js.mjs <script.js> [--frame 子串] [--url 子串] [--timeout ms]');
  process.exit(2);
}
const code = fs.readFileSync(args.file, 'utf8');

const list = await listTargets();
const target = pickTarget(list, args.url);
console.error(`# page: ${target.title}`);

const c = await connect(target.webSocketDebuggerUrl);
try {
  await c.send('Runtime.enable');
  let ctxId = null;
  if (args.frame) {
    const fc = await frameContext(c, args.frame);
    ctxId = fc.contextId;
    console.error(`# frame: ${fc.url.slice(0, 120)}`);
  }
  const params = {
    expression: `(async () => { ${code} })()`,
    returnByValue: true,
    awaitPromise: true,
    userGesture: true,
  };
  if (ctxId) params.contextId = ctxId;
  const out = await c.send('Runtime.evaluate', params, args.timeout);
  if (out.exceptionDetails) {
    console.error('JS 异常:', JSON.stringify(out.exceptionDetails, null, 1).slice(0, 3000));
    process.exit(3);
  }
  const v = out.result?.value;
  console.log(typeof v === 'string' ? v : JSON.stringify(v, null, 1));
} finally {
  c.close();
}