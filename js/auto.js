// 自动注入：静音 -> 切学习内容 -> 播放 -> 等满 92% -> 下一节
// 视频嵌在 cards iframe 里的 videojs iframe（深度 2），必须递归穿透。
(() => {
  if (window.__cxAuto) return;
  window.__cxAuto = true;

  const TXT = (e) => (e ? (e.textContent || '').trim().replace(/\s+/g, ' ') : '');
  let status = 'boot';

  function syncTitle() {
    try { document.title = '[cx ' + status + '] 学生学习页面'; } catch (e) { }
  }
  function badge() {
    try {
      const root = document.body || document.documentElement;
      if (!root) return;
      let b = document.getElementById('__cxBadge');
      if (!b) {
        b = document.createElement('div');
        b.id = '__cxBadge';
        b.style.cssText = 'position:fixed;left:10px;bottom:10px;z-index:2147483647;' +
          'background:rgba(0,0,0,.85);color:#3f6;font:12px/1.5 Consolas,monospace;' +
          'padding:6px 10px;border-radius:6px;pointer-events:none;max-width:560px;white-space:pre-wrap';
        root.appendChild(b);
      }
      b.textContent = '[cx] ' + status;
    } catch (e) { }
  }
  const setStatus = (s) => {
    if (s === status) return;
    status = s; badge(); syncTitle();
    try { console.log('[cx]', s); } catch (e) { }
  };

  // ---- 递归穿透所有同源 iframe
  function deep(root, fn) {
    try { fn(root); } catch (e) { }
    try {
      root.querySelectorAll('iframe').forEach((f) => {
        try { if (f.contentDocument) deep(f.contentDocument, fn); } catch (e) { }
      });
    } catch (e) { }
  }
  function allVideos() {
    const out = [];
    deep(document, (d) => { d.querySelectorAll && d.querySelectorAll('video').forEach((v) => out.push(v)); });
    return out;
  }
  function muteAll() {
    allVideos().forEach((v) => { try { v.muted = true; v.volume = 0; } catch (e) { } });
  }

  // ---- 点「2 学习内容」
  let lastTab = 0;
  function ensureTab() {
    if (allVideos().length) return true;
    if (Date.now() - lastTab < 5000) return false;
    let hit = null;
    deep(document, (d) => {
      if (hit || !d.querySelectorAll) return;
      d.querySelectorAll('a,span,div,li,label').forEach((e) => {
        const t = TXT(e);
        if (!hit && t && t.length <= 12 && /学习内容/.test(t)) hit = e;
      });
    });
    if (hit) {
      lastTab = Date.now();
      try { hit.click(); } catch (e) { }
      // 有些实现绑定在父节点上
      try { hit.parentElement && hit.parentElement.click(); } catch (e) { }
      setStatus('tab-clicked');
      return true;
    }
    return false;
  }

  // ---- 播放
  let lastPlay = 0;
  function tryPlay() {
    if (Date.now() - lastPlay < 4000) return;
    lastPlay = Date.now();
    let clicked = 0;
    deep(document, (d) => {
      if (!d.querySelectorAll) return;
      const btn = d.querySelector('button.vjs-big-play-button');
      if (btn) { try { btn.click(); clicked++; } catch (e) { } }
    });
    allVideos().forEach((v) => {
      try {
        v.muted = true; v.volume = 0;
        if (v.paused) v.play().catch(() => { });
      } catch (e) { }
    });
    return clicked;
  }

  function prog() {
    const vids = allVideos().filter((v) => isFinite(v.duration) && v.duration > 1);
    if (!vids.length) {
      // 有 video 但元数据还没到
      const any = allVideos();
      return any.length ? { loading: true, n: any.length } : null;
    }
    let cur = 0, dur = 0, paused = 0;
    vids.forEach((v) => { cur += v.currentTime || 0; dur += v.duration || 0; if (v.paused) paused++; });
    return { cur, dur, ratio: dur ? cur / dur : 0, allPaused: paused === vids.length, n: vids.length };
  }

  function clickByText(re, maxLen) {
    let hit = null;
    deep(document, (d) => {
      if (hit || !d.querySelectorAll) return;
      d.querySelectorAll('a,button,div,span').forEach((e) => {
        const t = TXT(e);
        if (!hit && t && t.length <= maxLen && re.test(t)) hit = e;
      });
    });
    if (hit) { try { hit.click(); return TXT(hit); } catch (e) { } }
    return null;
  }

  function handleQuiz() {
    let done = null;
    deep(document, (d) => {
      if (done || !d.querySelectorAll) return;
      ['ans-videoquiz', 'videoquiz', 'popup-question', 'vc-question'].forEach((s) => {
        if (done) return;
        const el = d.querySelector('.' + s);
        if (!el) return;
        const opts = el.querySelectorAll('li,label,.option,.answer-item');
        if (opts.length) { try { opts[0].click(); } catch (e) { } }
        const sub = [...el.querySelectorAll('a,button,div')].find((e) => /^(提交|确定|确认|继续)$/.test(TXT(e)));
        if (sub) { try { sub.click(); } catch (e) { } }
        done = s;
      });
    });
    if (done) { setStatus('quiz:' + done); return true; }
    return false;
  }

  let lastLog = 0;
  function loop() {
    try {
      badge();
      muteAll();
      if (handleQuiz()) return;

      const p = prog();
      if (!p) { ensureTab(); tryPlay(); setStatus('no-video'); return; }
      if (p.loading) { tryPlay(); setStatus('loading ' + p.n); return; }

      if (p.allPaused) tryPlay();
      if (Date.now() - lastLog > 5000) {
        lastLog = Date.now();
        setStatus(`play ${Math.round(p.cur)}/${Math.round(p.dur)} ${(p.ratio * 100).toFixed(0)}%` +
          (p.allPaused ? ' paused' : ''));
      }
      if (p.ratio >= 0.92 && p.allPaused) {
        const t = clickByText(/^下一节/, 8);
        setStatus(t ? 'next:' + t : 'done-no-next');
      }
    } catch (e) {
      setStatus('err:' + (e && e.message));
    }
  }

  function boot() { setStatus('ready'); loop(); setInterval(loop, 2500); }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else boot();
})();