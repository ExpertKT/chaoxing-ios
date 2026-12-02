# -*- coding: utf-8 -*-
"""
学习通 iOS 考试主循环（抗打断版）。

设计目标：一个进程从头跑到尾，绝不因为单次失败退出。
  * 读屏失败 -> 重建 session 重读
  * 解析不到题 -> 重读（最多若干次）
  * 点选项失败 -> 重试 3 次
  * 翻页失败 -> 重试，并校验题号是否前进
  * 任何异常 -> 记录后继续，不抛到顶层

    python exam_ios.py                    正常答
    python exam_ios.py --pace fast        更快（默认）
    python exam_ios.py --dry              只判题不点
    python exam_ios.py --no-submit        末题不交卷
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import answer
import cx
import stealth
import wda

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT / "scratch"
LEDGER = SCRATCH / "exam-ios.jsonl"


def log(rec: dict) -> None:
    SCRATCH.mkdir(exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_question(s: wda.WDA, tries: int = 4) -> cx.Question | None:
    for i in range(tries):
        try:
            return cx.parse_question(s.source())
        except Exception as e:
            print(f"  读屏失败({type(e).__name__}) {i+1}/{tries}", flush=True)
            s.sid = None
            time.sleep(1.0)
    return None


def tap_point(s: wda.WDA, x: int, y: int, label: str = "", tries: int = 3) -> bool:
    for i in range(tries):
        try:
            s.tap(x, y)
            return True
        except Exception as e:
            print(f"  点{label}失败({type(e).__name__}) {i+1}/{tries}", flush=True)
            s.sid = None
            time.sleep(0.7)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--no-submit", action="store_true")
    ap.add_argument("--pace", choices=("human", "fast"), default="fast")
    ap.add_argument("--max", type=int, default=400)
    args = ap.parse_args()

    s = wda.WDA()
    if not s.alive():
        print("WDA 不通，先 python boot_wda.py", file=sys.stderr)
        return 1

    pacer = stealth.Pacer(args.pace)
    done = 0
    stalls = 0
    last_idx = -1

    for step in range(args.max):
        q = read_question(s)
        if q is None:
            print("连续读屏失败，停", flush=True)
            break

        if not q.stem or not q.options:
            # 可能是填空题 / 交卷页 / 末页
            print(f"\n[跳过] {q.index}/{q.total} 题干={q.stem[:30]!r} 选项={len(q.options)}", flush=True)
            if q.submit_btn and not args.no_submit and not args.dry:
                print(">>> 交卷", flush=True)
                tap_point(s, q.submit_btn.cx, q.submit_btn.cy, "交卷")
                break
            if q.next_btn and not args.dry:
                if not tap_point(s, q.next_btn.cx, q.next_btn.cy, "下一题"):
                    break
                time.sleep(1.2)
                continue
            break

        print(f"\n--- {q.index}/{q.total} {q.qtype} ---", flush=True)
        print(f"  题干: {q.stem[:80]}", flush=True)

        try:
            res = answer.decide(q.stem, q.options, hint=q.qtype)
        except answer.NeedHuman:
            print("  无答案源，停", flush=True)
            break
        except Exception as e:
            print(f"  判题失败({type(e).__name__}): {e}", flush=True)
            res = None

        if res is None:
            letters = [q.letters[0]] if q.letters else []
            src = "fallback"
            ans = letters[0] if letters else ""
        else:
            letters = answer.to_letters(res["answer"], q.options)
            if q.need_text:
                letters = []
            if not letters and not q.need_text and q.letters:
                letters = [q.letters[0]]
            src = res["source"]
            ans = res["answer"]

        print(f"  -> {ans} {letters} ({src})", flush=True)

        if not args.dry:
            for L in letters:
                if L not in q.letters:
                    continue
                e = q.elems[q.letters.index(L)]
                tap_point(s, e.cx, e.cy, L)
                time.sleep(0.25)

        log({"ts": time.strftime("%H:%M:%S"), "n": f"{q.index}/{q.total}",
             "type": q.qtype, "stem": q.stem[:180], "options": q.options,
             "answer": ans, "letters": letters, "source": src, "dry": args.dry})

        done += 1

        # 翻页 + 校验前进
        if q.next_btn:
            if not args.dry:
                ok = tap_point(s, q.next_btn.cx, q.next_btn.cy, "下一题")
                if not ok:
                    print("  翻页彻底失败，停", flush=True)
                    break
            time.sleep(1.1)
        else:
            print(">>> 没有下一题，可能末题", flush=True)
            if q.submit_btn and not args.no_submit and not args.dry:
                tap_point(s, q.submit_btn.cx, q.submit_btn.cy, "交卷")
            break

        # 前进校验
        q2 = read_question(s)
        if q2 is not None:
            if q2.index <= q.index and q.index > 0:
                stalls += 1
                print(f"  题号没前进（{q.index}->{q2.index}）stall={stalls}", flush=True)
                if stalls >= 4:
                    print("连续卡住，停", flush=True)
                    break
                time.sleep(1.2)
            else:
                stalls = 0

    print(f"\n完成 {done} 题", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())