# -*- coding: utf-8 -*-
"""
从「查看详情」页把每道题的题干 + 正确答案抓下来，灌进题库。

    python harvest_answers.py            # 从当前页开始抓，边抓边写题库
    python harvest_answers.py --max 50

只在已交卷的详情页用。答题页没有"正确答案"字段，抓不到东西。
"""
from __future__ import annotations

import argparse
import re
import sys
import time

import answer
import cx
import wda

ANS = re.compile(r"正确答案\s*[:：]\s*([A-H]+)", re.S)
MYANS = re.compile(r"我的答案\s*[:：]\s*([A-H]+)", re.S)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=60)
    ap.add_argument("--delay", type=float, default=0.9)
    args = ap.parse_args()

    s = wda.WDA()
    if not s.alive():
        print("WDA 不通", file=sys.stderr)
        return 1

    bank = answer.load_bank()
    added = updated = skipped = 0
    seen: set[str] = set()

    for i in range(args.max):
        try:
            xml = s.source()
        except Exception as e:
            print(f"读屏失败: {e}")
            break
        q = cx.parse_question(xml)

        m = ANS.search(xml)
        right = m.group(1).strip() if m else ""
        my = MYANS.search(xml)

        if not q.stem:
            print("没有题干，停")
            break
        key = answer.key_of(q.stem)
        if key in seen:
            print("题目重复，可能已到末页，停")
            break
        seen.add(key)

        tag = f"[{q.index}/{q.total}]"
        if right and q.options:
            existed = key in bank["items"]
            answer.bank_put(bank, q.stem, q.options, q.qtype or "single", right, src="detail")
            if existed:
                updated += 1
            else:
                added += 1
            print(f"{tag} {q.qtype:6s} 正确答案={right:4s}"
                  f"{'  我的=' + my.group(1) if my else ''}  {q.stem[:44]}")
        else:
            skipped += 1
            print(f"{tag} 跳过（无正确答案字段）{q.stem[:44]}")

        answer.save_bank(bank)

        # 下一题
        if q.next_btn:
            s.tap(q.next_btn.cx, q.next_btn.cy)
            time.sleep(args.delay)
        else:
            print("没有『下一题』，结束")
            break

    answer.save_bank(bank)
    total = len(bank["items"])
    print(f"\n新增 {added} 题，更新 {updated} 题，跳过 {skipped} 题。题库共 {total} 条。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
