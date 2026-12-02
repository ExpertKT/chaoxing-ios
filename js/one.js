// 最小验证：只请求一个知识点的 cards，看真实返回。
const k = (window.__K || '1253758832');
const u = `/knowledge/cards?clazzid=155991099&courseid=267489056&knowledgeid=${k}` +
  `&num=0&ut=s&cpi=566640841&v=20160407-3&mooc2=1`;
const t0 = Date.now();
const r = await fetch(u, { credentials: 'include' });
const t = await r.text();
const dt = Date.now() - t0;

await fetch('http://127.0.0.1:8899/one', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ k, url: u, status: r.status, len: t.length, ms: dt, full: t.slice(0, 80000) }),
});

return JSON.stringify({
  k, status: r.status, len: t.length, ms: dt,
  head: t.replace(/\s+/g, ' ').slice(0, 400),
});
