// CDP 客户端（Node 22+ 内置 WebSocket / fetch）
// 用法:
//   node cdp.mjs targets
//   node cdp.mjs frames
//   node cdp.mjs eval "document.title"
//   node cdp.mjs eval --frame studentcourse "document.title"   # 进 iframe 上下文执行
//   node cdp.mjs html --frame studentcourse
//   node cdp.mjs click --frame studentcourse ".chapter_item a"
//   node cdp.mjs nav <url>
//   node cdp.mjs shot out.png
const HTTP = process.env.CDP_HTTP || 'http://127.0.0.1:9222';

async function listTargets() {
  const r = await fetch(HTTP + '/json/list');
  if (!r.ok) throw new Error(`GET /json/list -> ${r.status}`);
  return r.json();
}

function connect(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let seq = 0;
    const pending = new Map();
    const t = setTimeout(() => reject(new Error('ws 连接超时')), 8000);
    ws.onopen = () => {
      clearTimeout(t);
      resolve({
        send(method, params = {}) {
          const id = ++seq;
          ws.send(JSON.stringify({ id, method, params }));
          return new Promise((ok, bad) => {
            pending.set(id, { ok, bad });
            setTimeout(() => {
              if (pending.has(id)) { pending.delete(id); bad(new Error(`${method} 超时`)); }
            }, 90000).unref();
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
    ws.onerror = () => { clearTimeout(t); reject(new Error('ws 连不上 ' + wsUrl)); };
    ws.onclose = () => clearTimeout(t);
  });
}

function pickTarget(list, needle) {
  const pages = list.filter((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  if (!needle) return pages[0];
  const hit = pages.find((t) => (t.url || '').includes(needle));
  if (!hit) throw new Error(`没有 URL 含 "${needle}" 的页面:\n` +
    pages.map((t) => '  ' + t.url.slice(0, 130)).join('\n'));
  return hit;
}

// 找到目标 frame 并建一个 isolated world，返回其 executionContextId
async function frameContext(c, needle) {
  await c.send('Page.enable');
  const tree = await c.send('Page.getFrameTree');
  const frames = [];
  const walk = (n) => { frames.push(n.frame); (n.childFrames || []).forEach(walk); };
  walk(tree.frameTree);

  let f = frames[0];
  if (needle) {
    const hit = frames.find((x) => (x.url || '').includes(needle));
    if (!hit) {
      throw new Error(`没有 URL 含 "${needle}" 的 frame:\n` +
        frames.map((x) => '  ' + (x.url || '(空)').slice(0, 140)).join('\n'));
    }
    f = hit;
  }
  const { executionContextId } = await c.send('Page.createIsolatedWorld', {
    frameId: f.id,
    worldName: 'cx-ctl',
    grantUniveralAccess: true,   // CDP 里就是这个拼写
  });
  return { contextId: executionContextId, url: f.url, frameId: f.id };
}

async function withPage(needle, fn) {
  const list = await listTargets();
  const t = pickTarget(list, needle);
  const c = await connect(t.webSocketDebuggerUrl);
  try {
    return await fn(c, t);
  } finally {
    c.close();
  }
}

function parseFlags(argv) {
  const flags = {}; const rest = [];
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--url') flags.url = argv[++i];
    else if (argv[i] === '--frame') flags.frame = argv[++i];
    else rest.push(argv[i]);
  }
  return { flags, rest };
}

async function evalIn(c, expr, ctxId) {
  const params = {
    expression: expr,
    returnByValue: true,
    awaitPromise: true,
    userGesture: true,
  };
  if (ctxId) params.contextId = ctxId;
  const out = await c.send('Runtime.evaluate', params);
  if (out.exceptionDetails) {
    const d = out.exceptionDetails;
    throw new Error(`JS 异常: ${d.exception?.description || d.text}`);
  }
  return out.result?.value;
}

const [cmd, ...argv] = process.argv.slice(2);
const { flags, rest } = parseFlags(argv);

try {
  if (cmd === 'targets') {
    const pages = (await listTargets()).filter((t) => t.type === 'page');
    console.log(`共 ${pages.length} 个页面`);
    pages.forEach((t, i) => console.log(`[${i}] ${t.title || '(无标题)'}\n     ${t.url.slice(0, 160)}`));
  } else if (cmd === 'frames') {
    await withPage(flags.url, async (c) => {
      await c.send('Page.enable');
      const tree = await c.send('Page.getFrameTree');
      const walk = (n, d = 0) => {
        const f = n.frame;
        console.log('  '.repeat(d) + `${f.id.slice(0, 10)}  ${(f.url || '(空)').slice(0, 160)}`);
        (n.childFrames || []).forEach((ch) => walk(ch, d + 1));
      };
      walk(tree.frameTree);
    });
  } else if (cmd === 'eval') {
    const expr = rest[0];
    if (!expr) throw new Error('缺少表达式');
    const v = await withPage(flags.url, async (c) => {
      const ctx = flags.frame ? (await frameContext(c, flags.frame)).contextId : null;
      return evalIn(c, expr, ctx);
    });
    console.log(typeof v === 'string' ? v : JSON.stringify(v, null, 1));
  } else if (cmd === 'uninject') {
    const id = rest[0];
    if (!id) throw new Error('用法: uninject <identifier>');
    await withPage(flags.url, (c) =>
      c.send('Page.removeScriptToEvaluateOnNewDocument', { identifier: id }));
    console.log('已移除', id);
  } else if (cmd === 'inject') {
    const fs = await import('node:fs');
    const file = rest[0];
    if (!file) throw new Error('用法: inject <script.js>');
    const src = fs.readFileSync(file, 'utf8');
    const v = await withPage(flags.url, async (c) => {
      await c.send('Page.enable');
      return c.send('Page.addScriptToEvaluateOnNewDocument', { source: src });
    });
    console.log('已注册新文档脚本 id=', v.identifier);
  } else if (cmd === 'front') {
    await withPage(flags.url, (c) => c.send('Page.bringToFront'));
    console.log('已前置窗口');
  } else if (cmd === 'clickxy') {
    const x = Number(rest[0]), y = Number(rest[1]);
    if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error('用法: clickxy <x> <y>');
    await withPage(flags.url, async (c) => {
      await c.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
      await c.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
      await c.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
    });
    console.log('clicked', x, y);
  } else if (cmd === 'metrics') {
    const v = await withPage(flags.url, async (c) => {
      const m = await c.send('Page.getLayoutMetrics');
      return {
        cssLayoutViewport: m.cssLayoutViewport,
        cssVisualViewport: m.cssVisualViewport,
        layoutViewport: m.layoutViewport,
      };
    });
    console.log(JSON.stringify(v, null, 1));
  } else if (cmd === 'cookies') {
    const fs = await import('node:fs');
    const outFile = rest[0] || 'scratch/cookies.json';
    const res = await withPage(flags.url, (c) => c.send('Network.getAllCookies'));
    const all = res.cookies || [];
    const keep = all.filter((c) => /chaoxing|xuexitong|fanya/i.test(c.domain || ''));
    fs.mkdirSync('scratch', { recursive: true });
    fs.writeFileSync(outFile, JSON.stringify(keep, null, 1), 'utf8');
    console.log(`全部 cookie ${all.length} 条，学习通相关 ${keep.length} 条 -> ${outFile}`);
    const names = keep.map((c) => `${c.domain} ${c.name}`).sort();
    console.log(names.join('\n'));
  } else if (cmd === 'html') {
    const v = await withPage(flags.url, async (c) => {
      const ctx = flags.frame ? (await frameContext(c, flags.frame)).contextId : null;
      return evalIn(c, 'document.documentElement.outerHTML', ctx);
    });
    process.stdout.write(v || '');
  } else if (cmd === 'click') {
    const sel = rest[0];
    if (!sel) throw new Error('缺少选择器');
    const v = await withPage(flags.url, async (c) => {
      const ctx = flags.frame ? (await frameContext(c, flags.frame)).contextId : null;
      return evalIn(c, `(()=>{const e=document.querySelector(${JSON.stringify(sel)});
        if(!e)return 'NOTFOUND'; e.scrollIntoView({block:'center'}); e.click();
        return 'CLICKED '+(e.innerText||'').trim().slice(0,40);})()`, ctx);
    });
    console.log(v);
  } else if (cmd === 'nav') {
    const url = rest[0];
    if (!url) throw new Error('缺少 URL');
    await withPage(flags.url, async (c) => {
      await c.send('Page.enable');
      await c.send('Page.navigate', { url });
      await new Promise((r) => setTimeout(r, 1500));
    });
    console.log('已导航', url);
  } else if (cmd === 'shot') {
    const path = rest[0] || 'shot.png';
    const out = await withPage(flags.url, (c) => c.send('Page.captureScreenshot', { format: 'png' }));
    const fs = await import('node:fs');
    fs.writeFileSync(path, Buffer.from(out.data, 'base64'));
    console.log('已存', path, fs.statSync(path).size, 'bytes');
  } else {
    console.log('命令: targets | frames | eval | html | click | nav | shot');
    console.log('  --url <子串>    指定页面');
    console.log('  --frame <子串>  进入该 iframe 的 isolated world 执行');
    process.exit(2);
  }
} catch (e) {
  console.error('ERR:', e.message);
  process.exit(1);
}
