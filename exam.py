# -*- coding: utf-8 -*-
"""
考试主循环：读无障碍树 -> 判题 -> 点选项 -> 翻下一题。
带保守节奏（stealth.Pacer）与风控熔断（stealth.Guard）。

四种跑法：

    python exam.py --dump                 # 只存当前 source XML，用来校准解析
    python exam.py --dry                  # 解析+判题，不点选项，但会翻页
    python exam.py                        # 自动答（provider=external 时自己调 API）
    python exam.py --collect              # 只抓题，不答，存 questions.json / .txt
    python exam.py --apply answers.json   # 按外部给的答案逐题点

manual 模式下：先用 --collect 抓题，把 questions.txt 发出去，拿到 answers.json 后
--apply 回填。这条链路不依赖任何模型。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import answer
import stealth
import wda

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT / "scratch"
LEDGER = SCRATCH / "ledger.jsonl"
QFILE = SCRATCH / "questions.json"
QTXTFILE = SCRATCH / "questions.txt"

TEXT_KEYS = ("label", "name", "value")
OPT_RE = re.compile(r"^\s*([A-H])\s*[\.．、\)：:]?\s*(.*)$", re.S)
BARE_LETTER = re.compile(r"^\s*([A-H])\s*$")
BARE_WITH_SPACE = re.compile(r"^\s*([A-H])\s*[\.．、\)：:]\s*$")
PROGRESS_RE = re.compile(r"(\d{1,3})\s*/\s*(\d{1,3})")
NEXT_WORDS = ("下一题", "下一页", "下一頁")
PREV_WORDS = ("上一题", "上一頁", "上一页")
SUBMIT_WORDS = ("交卷", "提交试卷", "提交答卷")
CONFIRM_WORDS = ("确认交卷", "确定", "确认提交", "继续交卷")
TYPE_WORDS = ("单选题", "多选题", "判断题", "填空题", "简答题", "不定项", "论述题")


@dataclass
class Elem:
    i: int
    etype: str
    label: str
    name: str
    value: str
    x: int
    y: int
    w: int
    h: int
    parent: int
    depth: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    @property
    def text(self) -> str:
        for k in TEXT_KEYS:
            v = getattr(self, k)
            if v and v.strip():
                return v.strip()
        return ""


@dataclass
class Screen:
    stem: str = ""
    options: list[str] = field(default_factory=list)
    option_elems: list[Elem] = field(default_factory=list)
    qtype: str = ""
    index: int = 0
    total: int = 0
    next_btn: Elem | None = None
    prev_btn: Elem | None = None
    submit_btn: Elem | None = None
    texts: list[str] = field(default_factory=list)
    width: int = 0
    height: int = 0

    def summary(self) -> str:
        lines = [f"题型={self.qtype or '?'}  进度={self.index}/{self.total}  屏={self.width}x{self.height}",
                 f"题干: {self.stem[:120]}"]
        for i, (o, e) in enumerate(zip(self.options, self.option_elems)):
            lines.append(f"  {chr(65 + i)}. {o[:60]}   @({e.cx},{e.cy}) {e.etype}")
        for label, b in (("下一题", self.next_btn), ("上一题", self.prev_btn), ("交卷", self.submit_btn)):
            if b:
                lines.append(f"  {label}按钮: {b.text!r} @({b.cx},{b.cy})")
        return "\n".join(lines)


# ---------------------------------------------------------------- 解析

def parse(xml: str) -> list[Elem]:
    xml = (xml or "").strip()
    if not xml:
        return []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    out: list[Elem] = []
    stack: list[tuple[ET.Element, int, int]] = [(root, -1, 0)]
    while stack:
        node, parent, depth = stack.pop()
        i = len(out)

        def num(k: str) -> int:
            try:
                return int(float(node.get(k) or 0))
            except ValueError:
                return 0

        if node.tag != "AppiumAUT":
            out.append(Elem(i=i, etype=node.tag,
                            label=node.get("label") or "", name=node.get("name") or "",
                            value=node.get("value") or "",
                            x=num("x"), y=num("y"), w=num("width"), h=num("height"),
                            parent=parent, depth=depth))
        for child in reversed(list(node)):
            stack.append((child, i if node.tag != "AppiumAUT" else -1, depth + 1))
    return out


def _screen_size(elems: list[Elem]) -> tuple[int, int]:
    for want in ("XCUIElementTypeApplication", "XCUIElementTypeWindow"):
        for e in elems:
            if e.etype == want and e.w and e.h:
                return e.w, e.h
    return 0, 0


def _ancestor_tappable(elems: list[Elem], e: Elem, sw: int) -> Elem:
    cur = e
    for _ in range(6):
        if cur.parent < 0:
            break
        p = elems[cur.parent]
        if p.etype in ("XCUIElementTypeApplication", "XCUIElementTypeWindow"):
            break
        wide = sw and p.w >= sw * 0.5
        tall_ok = 20 <= p.h <= max(160, sw * 0.25)
        if wide and tall_ok and p.etype in ("XCUIElementTypeCell", "XCUIElementTypeButton",
                                            "XCUIElementTypeOther"):
            return p
        cur = p
    return e


def _is_noise(t: str) -> bool:
    if not t:
        return True
    if any(w in t for w in TYPE_WORDS) and len(t) <= 12:
        return True
    if PROGRESS_RE.fullmatch(t.replace(" ", "")):
        return True
    if any(w in t for w in NEXT_WORDS + PREV_WORDS + SUBMIT_WORDS) and len(t) <= 10:
        return True
    return False


def build_screen(elems: list[Elem]) -> Screen:
    sw, sh = _screen_size(elems)
    scr = Screen(width=sw, height=sh)
    if not elems:
        return scr

    for e in elems:
        t = e.text
        m = PROGRESS_RE.search(t)
        if m and len(t) <= 12:
            scr.index, scr.total = int(m.group(1)), int(m.group(2))
            break

    for e in elems:
        t = e.text
        if not t or len(t) > 24:
            continue
        for wd in TYPE_WORDS:
            if wd in t:
                scr.qtype = wd
        if len(t) <= 10:
            if any(w in t for w in NEXT_WORDS):
                scr.next_btn = scr.next_btn or e
            if any(w in t for w in PREV_WORDS):
                scr.prev_btn = scr.prev_btn or e
            if any(w in t for w in SUBMIT_WORDS):
                scr.submit_btn = scr.submit_btn or e

    # 选项：整段 'A. xxx'
    whole: list[tuple[str, str, Elem]] = []
    for e in elems:
        t = e.text
        if not t or len(t) > 400:
            continue
        m = OPT_RE.match(t)
        if not m:
            continue
        letter, body = m.group(1), (m.group(2) or "").strip()
        if not body:
            continue
        if letter in [x[0] for x in whole]:
            continue
        whole.append((letter, body, e))

    picked: list[tuple[str, str, Elem]] = []
    if whole and whole[0][0] == "A" and len(whole) >= 2:
        expect = 65
        for letter, body, e in whole:
            if ord(letter) != expect:
                break
            picked.append((letter, body, e))
            expect += 1

    if len(picked) < 2:  # 兜底：裸字母 + 右侧文本
        bare = [e for e in elems if BARE_LETTER.match(e.text) or BARE_WITH_SPACE.match(e.text)]
        if len(bare) >= 2:
            bare.sort(key=lambda e: e.y)
            picked = []
            for e in bare:
                letter = (BARE_LETTER.match(e.text) or BARE_WITH_SPACE.match(e.text)).group(1)
                sibs = [o for o in elems
                        if o is not e and abs(o.y - e.y) <= max(12, e.h)
                        and o.x > e.x and o.w > 0 and len(o.text) <= 300
                        and o.text and not BARE_LETTER.match(o.text)]
                sibs.sort(key=lambda o: o.x)
                picked.append((letter, sibs[0].text, sibs[0]) if sibs else (letter, "", e))

    scr.option_elems = [_ancestor_tappable(elems, e, sw) for _, _, e in picked]
    scr.options = [body for _, body, _ in picked]

    # 题干：第一个选项上方、排除噪声、按 y 拼接
    first_opt_y = min((e.y for e in scr.option_elems), default=sh or 10 ** 6)
    cands = [e for e in elems
             if len(e.text) >= 6 and not _is_noise(e.text)
             and not (OPT_RE.match(e.text) and e.text[:1] in "ABCDEFGH"
                      and len(e.text) < 400 and (e.text[1:2] in ".．、)） " or not e.text[1:2].strip()))
             and (not first_opt_y or e.y < first_opt_y)]
    if cands:
        top = min(c.y for c in cands)
        block = sorted([c for c in cands if c.y >= top - 4], key=lambda c: (c.y, c.x))
        parts, seen = [], set()
        for c in block:
            if c.text not in seen:
                seen.add(c.text)
                parts.append(c.text)
        scr.stem = " ".join(parts).strip()
    scr.texts = [e.text for e in elems if e.text]
    return scr


# ---------------------------------------------------------------- IO

def log(rec: dict) -> None:
    SCRATCH.mkdir(exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_screen(w: wda.WDA) -> tuple[list[Elem], Screen]:
    xml = stealth.retry(w.source, attempts=3, wait=1.2, label="source")
    elems = parse(xml)
    return elems, build_screen(elems)


def tap(w: wda.WDA, pacer: stealth.Pacer, e: Elem) -> None:
    x, y = pacer.jitter(e)
    stealth.retry(lambda: w.tap(x, y), attempts=3, wait=1.0, label="tap")
    pacer.sleep(pacer.between_taps())


# ---------------------------------------------------------------- 三种流程

def run_auto(args) -> int:
    w = wda.WDA()
    if not w.alive():
        print("WDA 没响应。先起 tunnel/runwda，或 python wda.py status 看情况", file=sys.stderr)
        return 1
    pacer = stealth.Pacer(args.pace)
    guard = stealth.Guard(wda_factory=lambda: wda.WDA(), max_wait=args.max_wait)

    seen: set[str] = set()
    stalls = 0
    pending: list[dict] = []

    for step in range(args.max_steps):
        elems, scr = read_screen(w)
        if guard.checkpoint(w, stealth.risk_texts(scr.texts, scr.stem, scr.options),
                            elems, scr.width, scr.height):
            continue  # 刚恢复，重读页面
        print(f"\n--- step {step + 1} ---\n{scr.summary()}")

        if scr.submit_btn and scr.total and scr.index >= scr.total:
            print(">>> 末题，交卷")
            if not args.no_submit:
                tap(w, pacer, scr.submit_btn)
                pacer.sleep(pacer.reaction())
                for e in parse(w.source()):
                    if any(k in e.text for k in CONFIRM_WORDS) and len(e.text) <= 10:
                        tap(w, pacer, e)
                        break
            break

        if not scr.options:
            print(">>> 没识别到选项，可能还在说明页或被守卫拦下；停手等人工")
            break

        pacer.sleep(pacer.read(len(scr.stem)))
        try:
            res = answer.decide(scr.stem, scr.options, hint=scr.qtype)
        except answer.NeedHuman:
            rec = {"n": f"{scr.index}/{scr.total}", "stem": scr.stem[:200],
                   "options": scr.options, "type": scr.qtype, "id": answer.key_of(scr.stem)}
            pending.append(rec)
            print(">>> 没有答案源（manual 模式）。已记入 pending，改用 --collect/--apply")
            break
        except Exception as e:
            print(f">>> 答案源出错: {e}")
            break

        letters = answer.to_letters(res["answer"], scr.options) or ["A"]
        rec = {"ts": time.strftime("%H:%M:%S"), "n": f"{scr.index}/{scr.total}",
               "type": res["type"], "stem": scr.stem[:200], "options": scr.options,
               "answer": res["answer"], "letters": letters, "source": res["source"]}
        print("决策:", json.dumps(rec, ensure_ascii=False)[:400])

        if not args.dry:
            for L in letters:
                idx = ord(L) - 65
                if idx < len(scr.option_elems):
                    pacer.sleep(pacer.reaction())
                    tap(w, pacer, scr.option_elems[idx])
        log(rec)

        key = answer.key_of(scr.stem)
        if key in seen:
            stalls += 1
            if stalls >= 3:
                print(">>> 连续三题没动，停止（翻页按钮可能没定位到）")
                break
        seen.add(key)

        if scr.next_btn:
            if not args.dry:
                pacer.sleep(pacer.reaction())
                tap(w, pacer, scr.next_btn)
            pacer.sleep(pacer.after_page())
        else:
            print(">>> 没有『下一题』，可能已是末题")
            break
        if args.once:
            break

    if pending:
        QFILE.parent.mkdir(exist_ok=True)
        QFILE.write_text(json.dumps({"pending": pending}, ensure_ascii=False, indent=1), "utf-8")
    print(f"\n完成。台账 {LEDGER}")
    return 0


def run_collect(args) -> int:
    """只抓题：逐页记录，不点选项，最后回退到第 1 题。"""
    w = wda.WDA()
    if not w.alive():
        print("WDA 没响应", file=sys.stderr)
        return 1
    pacer = stealth.Pacer(args.pace)
    guard = stealth.Guard(wda_factory=lambda: wda.WDA(), max_wait=args.max_wait)

    items: list[dict] = []
    seen: set[str] = set()
    pages = 0

    while pages < args.max_steps:
        elems, scr = read_screen(w)
        if guard.checkpoint(w, stealth.risk_texts(scr.texts, scr.stem, scr.options),
                            elems, scr.width, scr.height):
            continue
        if not scr.options and not scr.stem:
            print(">>> 空页面，停")
            break
        qid = answer.key_of(scr.stem)
        if qid in seen:
            print(">>> 又回到做过的题，抓取结束")
            break
        seen.add(qid)
        items.append({"id": qid, "n": f"{scr.index}/{scr.total}", "type": scr.qtype,
                      "stem": scr.stem, "options": scr.options})
        print(f"[{scr.index}/{scr.total}] {scr.stem[:60]}")
        pages += 1

        if scr.next_btn and not (scr.total and scr.index >= scr.total):
            pacer.sleep(pacer.reaction())
            tap(w, pacer, scr.next_btn)
            pacer.sleep(pacer.after_page())
        else:
            break

    SCRATCH.mkdir(exist_ok=True)
    QFILE.write_text(json.dumps({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                 "count": len(items), "items": items},
                                ensure_ascii=False, indent=1), "utf-8")
    lines = [f"# 共 {len(items)} 题  ({SCRATCH})", ""]
    for it in items:
        lines.append(f"## {it['n']}  [{it['type']}]  id={it['id']}")
        lines.append(it["stem"])
        for i, o in enumerate(it["options"]):
            lines.append(f"  {chr(65 + i)}. {o}")
        lines.append("")
    QTXTFILE.write_text("\n".join(lines), "utf-8")
    print(f"\n抓了 {len(items)} 题 -> {QFILE}\n可读版 -> {QTXTFILE}")

    if args.rewind and items:
        for _ in range(len(items) + 2):
            elems, scr = read_screen(w)
            if scr.prev_btn and (scr.index <= 1):
                break
            if scr.prev_btn:
                tap(w, pacer, scr.prev_btn)
                pacer.sleep(pacer.after_page())
            else:
                break
        print("已尝试回退到第 1 题")
    return 0


def run_apply(args) -> int:
    """按外部 answers.json 逐题作答。不联网、不调模型。"""
    path = Path(args.apply)
    if not path.exists():
        print(f"找不到 {path}", file=sys.stderr)
        return 2
    data = json.loads(path.read_text("utf-8"))
    answers: dict = data.get("answers", data)

    w = wda.WDA()
    if not w.alive():
        print("WDA 没响应", file=sys.stderr)
        return 1
    pacer = stealth.Pacer(args.pace)
    guard = stealth.Guard(wda_factory=lambda: wda.WDA(), max_wait=args.max_wait)

    done = 0
    miss: list[str] = []
    seen: set[str] = set()

    for step in range(args.max_steps):
        elems, scr = read_screen(w)
        if guard.checkpoint(w, stealth.risk_texts(scr.texts, scr.stem, scr.options),
                            elems, scr.width, scr.height):
            continue
        if not scr.options:
            print(">>> 没选项，停")
            break

        try:
            res = answer.decide_offline(scr.stem, scr.options, answers, hint=scr.qtype)
        except answer.NeedHuman:
            miss.append(scr.stem[:60])
            print(f">>> 缺答案: {scr.stem[:60]}")
            res = None

        if res:
            letters = answer.to_letters(res["answer"], scr.options) or ["A"]
            for L in letters:
                idx = ord(L) - 65
                if idx < len(scr.option_elems):
                    pacer.sleep(pacer.reaction())
                    tap(w, pacer, scr.option_elems[idx])
            done += 1
            log({"ts": time.strftime("%H:%M:%S"), "n": f"{scr.index}/{scr.total}",
                 "stem": scr.stem[:200], "answer": res["answer"], "letters": letters,
                 "source": res["source"]})
            print(f"[{scr.index}/{scr.total}] -> {res['answer']}  ({res['source']})")

        if scr.submit_btn and scr.total and scr.index >= scr.total:
            if not args.no_submit:
                pacer.sleep(pacer.reaction())
                tap(w, pacer, scr.submit_btn)
                pacer.sleep(pacer.reaction())
                for e in parse(w.source()):
                    if any(k in e.text for k in CONFIRM_WORDS) and len(e.text) <= 10:
                        tap(w, pacer, e)
                        break
            break
        if scr.next_btn:
            pacer.sleep(pacer.reaction())
            tap(w, pacer, scr.next_btn)
            pacer.sleep(pacer.after_page())
        else:
            break
        if args.once:
            break

    print(f"\n已答 {done} 题，缺答案 {len(miss)} 题")
    if miss:
        print("缺答案的题:", *miss, sep="\n  ")
    return 0


# ---------------------------------------------------------------- 入口

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="判题但不点选项")
    ap.add_argument("--dump", action="store_true", help="存一份 source XML 后退出")
    ap.add_argument("--once", action="store_true", help="只处理一道题")
    ap.add_argument("--collect", action="store_true", help="只抓题不答")
    ap.add_argument("--apply", metavar="ANSWERS_JSON", help="按外部答案文件作答")
    ap.add_argument("--rewind", action="store_true", help="collect 后回退到第 1 题")
    ap.add_argument("--no-submit", action="store_true", help="到末题不自动交卷")
    ap.add_argument("--pace", choices=("human", "fast"), default="human")
    ap.add_argument("--max-wait", type=float, default=0.0, help="风控暂停最长等待秒数，0=不限")
    ap.add_argument("--delay", type=float, default=0.0, help="已废弃，节奏由 --pace 控制")
    ap.add_argument("--max-steps", type=int, default=300)
    args = ap.parse_args()

    SCRATCH.mkdir(exist_ok=True)
    if args.dump:
        w = wda.WDA()
        xml = w.source()
        p = SCRATCH / f"source-{int(time.time())}.xml"
        p.write_text(xml, "utf-8")
        print(f"已存 {p} ({len(xml)} bytes)")
        return 0
    if args.collect:
        return run_collect(args)
    if args.apply:
        return run_apply(args)
    return run_auto(args)


if __name__ == "__main__":
    raise SystemExit(main())
