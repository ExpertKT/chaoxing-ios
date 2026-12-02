# -*- coding: utf-8 -*-
"""
学习通 iOS 考试页解析器（真机校准，2026-12-02，iOS 27.2）

支持两种实测结构：

【A】详情页 / 练习题回顾
    1. (单选题, 2 分) 题干……
    A. 选项一                      ← 字母和内容在同一元素

【B】正式答题页（图像采集中）
    1.              (16,207)       ← 题号独立元素
    （1.0分）        (27,207)
    题干正文……      (16,207,370,116) ← 整块
    A  (32,361)  +  无意 (60,362)   ← 字母和内容分开
    B  (32,431)  +  A+B以上都不是
    C  (32,501)  +  故意

判定方式：先用 A，失败再用 B。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import exam

PROGRESS = re.compile(r"第\s*(\d+)\s*题\s*[;；,，]?\s*共\s*(\d+)\s*题")
SECTION = re.compile(r"^\s*(单选题|多选题|判断题|填空题|简答题|论述题|不定项选择题)\s*[（(]\s*共\s*\d+\s*题")
STEM_A = re.compile(r"^\s*(\d+)\s*[\.．、]\s*[（(]\s*([^)）]{1,12}?)\s*[,，]\s*(\d+(?:\.\d+)?)\s*分\s*[)）]\s*(.*)$", re.S)
OPT_A = re.compile(r"^\s*([A-H])\s*[\.．、\)：:]\s*(.+)$", re.S)
BARE = re.compile(r"^\s*([A-H])\s*$")
SCORE_ONLY = re.compile(r"^[（(]\s*\d+(?:\.\d+)?\s*分\s*[)）]$")
NUM_ONLY = re.compile(r"^\s*\d+\s*[\.．、]\s*$")
TYPE_WORDS = ("单选", "多选", "判断", "填空", "简答", "不定项", "论述", "名词解释")

# 这些不是题目，是页面噪声
NOISE = ("图像采集中", "不允许整卷预览", "答题计时", "下拉刷新", "标记",
         "工具栏", "返回", "何恺韬", "学习通")


@dataclass
class Question:
    index: int = 0
    total: int = 0
    qtype: str = ""
    score: float = 0.0
    stem: str = ""
    letters: list[str] = field(default_factory=list)
    options: list[str] = field(default_factory=list)
    elems: list = field(default_factory=list)
    next_btn: object = None
    prev_btn: object = None
    submit_btn: object = None
    layout: str = ""

    @property
    def need_multi(self) -> bool:
        return "多选" in self.qtype or "不定项" in self.qtype

    @property
    def need_text(self) -> bool:
        return any(k in self.qtype for k in ("填空", "简答", "论述", "名词解释"))

    def summary(self) -> str:
        lines = [f"[{self.index}/{self.total}] {self.qtype} {self.score}分  layout={self.layout}",
                 f"  题干: {self.stem[:110]}"]
        for L, o, e in zip(self.letters, self.options, self.elems):
            lines.append(f"  {L}. {o[:44]}  @({e.cx},{e.cy}) {e.w}x{e.h}")
        if self.next_btn:
            lines.append(f"  下一题 @({self.next_btn.cx},{self.next_btn.cy})")
        return "\n".join(lines)


def _noise(t: str) -> bool:
    if not t:
        return True
    if len(t) <= 12 and any(w in t for w in NOISE):
        return True
    if SECTION.match(t):
        return True
    if SCORE_ONLY.match(t) or NUM_ONLY.match(t):
        return True
    return False


def parse_question(xml: str) -> Question:
    elems = exam.parse(xml)
    q = Question()

    for e in elems:
        m = PROGRESS.search(e.text or "")
        if m:
            q.index, q.total = int(m.group(1)), int(m.group(2))
            break

    # 题型：分节标题优先
    for e in elems:
        t = e.text or ""
        m = SECTION.match(t)
        if m:
            q.qtype = m.group(1)
            break

    # ---------- 结构 A：字母和内容同一元素 ----------
    opts_a = []
    for e in elems:
        t = e.text
        if not t or e.w < 40 or e.h < 12:
            continue
        m = OPT_A.match(t)
        if m and m.group(2).strip():
            opts_a.append((m.group(1), m.group(2).strip(), e))
    if len(opts_a) >= 2 and opts_a[0][0] == "A":
        q.layout = "A"
        for L, body, e in opts_a:
            q.letters.append(L)
            q.options.append(body)
            q.elems.append(e)
        for e in elems:
            m = STEM_A.match(e.text or "")
            if m:
                q.qtype = q.qtype or (m.group(2) or "").strip()
                try:
                    q.score = float(m.group(3))
                except ValueError:
                    pass
                q.stem = (m.group(4) or "").strip()
                break
        if not q.stem:
            q.stem = _biggest_stem(elems, q)
        _fill_buttons(q, elems)
        return q

    # ---------- 结构 B：字母独立 + 内容在右侧 ----------
    q.layout = "B"
    letters = []
    for e in elems:
        t = e.text
        if not t or not BARE.match(t):
            continue
        if e.w > 40 or e.h > 40:      # 太宽的不是字母标记
            continue
        letters.append(e)
    letters.sort(key=lambda x: x.y)

    picked = []
    for e in letters:
        L = BARE.match(e.text).group(1)
        if L in [p[0] for p in picked]:
            continue
        # 同一行、在右侧、有文本的元素
        cands = [o for o in elems
                 if o is not e and abs(o.y - e.y) <= max(10, e.h)
                 and o.x > e.x and o.w > 4 and o.text and not BARE.match(o.text)
                 and not _noise(o.text)]
        if not cands:
            continue
        cands.sort(key=lambda o: o.x)
        picked.append((L, cands[0].text, e, cands[0]))

    if picked and picked[0][0] == "A":
        expect = 65
        for L, body, letter_el, body_el in picked:
            if ord(L) != expect:
                break
            q.letters.append(L)
            q.options.append(body)
            # 点击目标：字母和内容的外包（用字母左侧到内容右侧的中点）
            x1 = min(letter_el.x, body_el.x)
            x2 = max(body_el.x + body_el.w, letter_el.x + letter_el.w)
            y1 = min(letter_el.y, body_el.y)
            y2 = max(letter_el.y + letter_el.h, body_el.y + body_el.h)
            q.elems.append(_Tap(x1, y1, x2 - x1, y2 - y1, letter_el.etype, L))
            expect += 1

    q.stem = _biggest_stem(elems, q)
    if not q.score:
        for e in elems:
            t = e.text or ""
            m = re.search(r"[（(]\s*(\d+(?:\.\d+)?)\s*分\s*[)）]", t)
            if m:
                try:
                    q.score = float(m.group(1))
                except ValueError:
                    pass
                break

    _fill_buttons(q, elems)
    return q


class _Tap:
    """把字母+内容合成一个可点区域，接口对齐 exam.Elem。"""

    __slots__ = ("x", "y", "w", "h", "etype", "label")

    def __init__(self, x, y, w, h, etype, label):
        self.x, self.y, self.w, self.h = int(x), int(y), int(w), int(h)
        self.etype, self.label = etype, label

    @property
    def cx(self):
        return self.x + self.w // 2

    @property
    def cy(self):
        return self.y + self.h // 2

    @property
    def text(self):
        return self.label


def _biggest_stem(elems, q: Question) -> str:
    cands = []
    for e in elems:
        t = e.text
        if not t or _noise(t):
            continue
        if e.etype != "XCUIElementTypeStaticText":
            continue
        # 顶部是姓名(学号)栏和题号行，题干在下面；底部是提示和翻页按钮
        if e.y < 150 or e.y > 700:
            continue
        if not (150 <= e.w <= 410 and 20 <= e.h <= 200):
            continue
        if any(L == t for L in q.letters):
            continue
        if t in q.options:
            continue
        # 姓名(学号) 形态
        if re.match(r"^[\u4e00-\u9fa5]{2,5}\s*[（(]\s*\d{5,}\s*[)）]$", t.strip()):
            continue
        # 纯学号/纯数字
        if re.match(r"^[\s\d()（）]+$", t):
            continue
        cands.append(e)
    if not cands:
        return ""
    cands.sort(key=lambda e: (e.w * e.h), reverse=True)
    return cands[0].text.strip()


def _fill_buttons(q: Question, elems) -> None:
    for e in elems:
        t = (e.text or "").strip()
        if not t or len(t) > 12:
            continue
        if q.next_btn is None and ("下一题" in t or "下一页" in t or "下一頁" in t):
            q.next_btn = e
        elif q.prev_btn is None and "上一题" in t:
            q.prev_btn = e
        elif q.submit_btn is None and ("交卷" in t or "提交" in t):
            q.submit_btn = e


if __name__ == "__main__":
    import pathlib
    import sys
    p = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "scratch/exam-live.xml")
    print(parse_question(p.read_text("utf-8")).summary())