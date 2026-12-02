// 扫描整门课：取所有知识点 -> 请求 cards 接口 -> 回传本地落盘。
// 只读，不提交任何进度。课程参数从当前页面 URL 自动取，不写死。
const q = new URLSearchParams(location.search);
const P = {
  clazzid: q.get('clazzid') || q.get('clazzId') || '<CLAZZID>',
  courseid: q.get('courseid') || q.get('courseId') || '<COURSEID>',
  cpi: q.get('cpi') || '<CPI>',
};

const items = [...document.querySelectorAll('.chapter_item')];
const titles = {};
items.forEach((e) => {
  const s = (e.id || '').replace('cur', '');
  if (/^\d+$/.test(s)) titles[s] = (e.getAttribute('title') || '').slice(0, 50);
});
const ids = [...new Set(Object.keys(titles))];

const cardsUrl = (k) =>
  `/knowledge/cards?clazzid=${P.clazzid}&courseid=${P.courseid}&knowledgeid=${k}` +
  `&num=0&ut=s&cpi=${P.cpi}&v=20160407-3&mooc2=1`;

const rows = [];
const samples = [];

async function one(k) {
  const r = await fetch(cardsUrl(k), { credentials: 'include' });
  const t = await r.text();
  return { k, title: titles[k] || '', status: r.status, len: t.length, head: t.slice(0, 220), full: t };
}

for (let i = 0; i < ids.length; i += 5) {
  const batch = ids.slice(i, i + 5);
  const got = await Promise.all(
    batch.map((k) => one(k).catch((e) => ({ k, err: String(e).slice(0, 120) })))
  );
  for (const x of got) {
    if (samples.length < 2 && x.full && x.full.length > 200) {
      samples.push({ k: x.k, title: x.title, full: x.full.slice(0, 60000) });
    }
    rows.push({
      k: x.k, title: x.title, status: x.status, len: x.len,
      err: x.err, head: x.err ? '' : (x.head || ''),
    });
  }
}

await fetch('http://127.0.0.1:8899/scan', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ course: P, idCount: ids.length, rows, samples }),
});

return JSON.stringify({
  idCount: ids.length,
  ok200: rows.filter((r) => r.status === 200).length,
  other: rows.filter((r) => r.status !== 200).map((r) => `${r.k}:${r.status ?? r.err}`).slice(0, 10),
  sample0: rows[0] && { k: rows[0].k, status: rows[0].status, len: rows[0].len, head: (rows[0].head || '').slice(0, 160) },
});
