// 诊断 CDP 延迟是不是反调试 debugger 陷阱导致的。
//   node jsdiag.mjs
const HTTP = process.env.CDP_HTTP || 'http://127.0.0.1:9222';

async function listTargets() {
  const r = await fetch(HTTP + '/json/list');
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
        send(method, params = {}, timeout = 30000) {
          const id = ++seq;
          ws.send(JSON.stringify({ id, method, params }));
          return new Promise((ok, bad) => {
            pending.set(id, { ok, bad });
            setTimeout(() => {
              if (pending.has(id)) { pending.delete(id); bad(new Error(method + ' 超时 ' + timeout)); }
            }, timeout);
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

const pages = (await listTargets()).filter((x) => x.type === 'page' && x.webSocketDebuggerUrl);
const target = pages[0];
console.log('# target:', (target.url || '').slice(0, 90));

const c = await connect(target.webSocketDebuggerUrl);

async function timed(label, fn) {
  const t0 = Date.now();
  try {
    const v = await fn();
    console.log(`  ${label}: ${Date.now() - t0}ms  ->`, JSON.stringify(v).slice(0, 120));
    return { ok: true, ms: Date.now() - t0, v };
  } catch (e) {
    console.log(`  ${label}: ${Date.now() - t0}ms  ERR`, e.message.slice(0, 140));
    return { ok: false, ms: Date.now() - t0 };
  }
}

console.log('\n=== 1. 裸 evaluate（不 enable 任何域）===');
await timed('1+1', () => c.send('Runtime.evaluate', { expression: '1+1', returnByValue: true }, 25000));

console.log('\n=== 2. Debugger.enable + skipAllPauses ===');
await timed('Debugger.enable', () => c.send('Debugger.enable', {}, 25000));
await timed('setSkipAllPauses', () => c.send('Debugger.setSkipAllPauses', { skip: true }, 25000));
await timed('setPauseOnExceptions none', () => c.send('Debugger.setPauseOnExceptions', { state: 'none' }, 25000));

console.log('\n=== 3. 再 evaluate ===');
await timed('1+1', () => c.send('Runtime.evaluate', { expression: '1+1', returnByValue: true }, 25000));
await timed('document.title', () => c.send('Runtime.evaluate', { expression: 'document.title', returnByValue: true }, 25000));
await timed('video count', () => c.send('Runtime.evaluate', {
  expression: 'document.querySelectorAll("video").length + "/" + document.querySelectorAll("iframe").length',
  returnByValue: true,
}, 25000));

console.log('\n=== 4. 看 frame 树 ===');
await timed('getFrameTree', () => c.send('Page.getFrameTree', {}, 25000));

c.close();
