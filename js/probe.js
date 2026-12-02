// 课程页结构探测：只看结构，不点任何东西。
const txt = (e) => (e.innerText || '').trim().replace(/\s+/g, ' ');
const r = { url: location.href, title: document.title };

r.iframes = [...document.querySelectorAll('iframe')].map((f) => {
  let same = false, doc = null;
  try { same = !!f.contentDocument && f.contentDocument.readyState !== 'uninitialized'; } catch (e) { }
  if (same) { try { doc = f.contentDocument; } catch (e) { } }
  return {
    id: f.id || '', name: f.name || '', cls: (f.className || '').toString().slice(0, 40),
    src: (f.src || '').slice(0, 130), sameDoc: same,
    inner: doc ? { title: doc.title, len: (doc.body ? doc.body.innerText.length : 0) } : null,
  };
});

const sel = (s) => { try { return [...document.querySelectorAll(s)]; } catch (e) { return []; } };

// 章节容器候选
r.containers = sel('[class*=chapter],[class*=Chapter],[class*=catalog],[class*=Catalog],[id*=chapter],[id*=catalog],[id*=Chapter]')
  .filter((e) => e.children.length > 0)
  .slice(0, 25)
  .map((e) => ({
    tag: e.tagName, id: e.id || '', cls: (e.className || '').toString().slice(0, 60),
    kids: e.children.length, t: txt(e).slice(0, 70),
  }));

// 章节条目：找带 href 且文本像章节的
r.items = sel('a[href]')
  .map((a) => ({ t: txt(a).slice(0, 50), h: (a.getAttribute('href') || '') }))
  .filter((x) => x.t && /chapter|knowledge|catalog|work|studentStudy|do\?/i.test(x.h))
  .slice(0, 60);

// 有没有进度标记（已完成的章节一般有图标/字样）
r.progressMarks = sel('[class*=finish],[class*=complete],[class*=done],[class*=status]')
  .slice(0, 20)
  .map((e) => ({ cls: (e.className || '').toString().slice(0, 50), t: txt(e).slice(0, 40) }));

// 课程元信息
r.meta = {
  cookies: document.cookie.split(';').map((s) => s.split('=')[0].trim()).filter(Boolean),
  hasFrames: window.frames.length,
  href: location.href.slice(0, 200),
};

return JSON.stringify(r, null, 1);
