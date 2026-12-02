# -*- coding: utf-8 -*-
"""
学习通接口客户端 —— 脱离浏览器，只用导出的 cookie。

cookie 来源: node cdp.mjs cookies -> scratch/cookies.json

    python api.py probe 1253758832        # 看一个知识点的 cards 返回
    python api.py chapters                # 拉章节树
"""
from __future__ import annotations

import os
import pathlib
import sys

import requests

ROOT = pathlib.Path(__file__).resolve().parent
COOKIE_FILE = ROOT / "scratch" / "cookies.json"

# 课程参数从环境变量读；仓库里只留占位符，真实值放本地 .env
COURSE = {
    "courseid": os.environ.get("CX_COURSEID", "<COURSEID>"),
    "clazzid": os.environ.get("CX_CLAZZID", "<CLAZZID>"),
    "cpi": os.environ.get("CX_CPI", "<CPI>"),
}
USERID = os.environ.get("CX_USERID", "<USERID>")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0")

BASE = "https://mooc2-ans.chaoxing.com"
REF = (f"{BASE}/mooc2-ans/mycourse/studentcourse?courseid={COURSE['courseid']}"
       f"&clazzid={COURSE['clazzid']}&cpi={COURSE['cpi']}&ut=s")


def session() -> requests.Session:
    raw = json.loads(COOKIE_FILE.read_text("utf-8"))
    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    # 按 cookie 自己的 domain/path 写，别摊平成一根 Cookie 头
    for c in raw:
        dom = c.get("domain") or ""
        if not dom:
            continue
        s.cookies.set(
            c["name"], c["value"],
            domain=dom, path=c.get("path") or "/",
            secure=bool(c.get("secure")),
        )
    return s


def warmup(s: requests.Session) -> None:
    """先跟 mooc1 握一次手，让服务端把 route/JSESSIONID 之类补回来。"""
    for u in ("https://mooc1.chaoxing.com/",
              "https://mooc1.chaoxing.com/mycourse/studentstudy"):
        try:
            s.get(u, timeout=20, allow_redirects=False)
        except requests.RequestException:
            pass


def cards(s: requests.Session, knowledgeid: str) -> requests.Response:
    return s.get(f"{BASE}/knowledge/cards", params={
        **COURSE,
        "knowledgeid": knowledgeid,
        "num": "0",
        "ut": "s",
        "v": "20160407-3",
        "mooc2": "1",
    }, timeout=30)


def chapter_list(s: requests.Session) -> requests.Response:
    return s.get(f"{BASE}/mooc2-ans/mycourse/studentcourse", params={
        **COURSE, "ut": "s", "userId": USERID,
    }, timeout=30)


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "probe"
    s = session()
    if cmd == "probe":
        kid = sys.argv[2] if len(sys.argv) > 2 else "1253758832"
        r = cards(s, kid)
        print(f"HTTP {r.status_code}  {len(r.text)} bytes  ct={r.headers.get('Content-Type')}")
        print("-" * 60)
        print(r.text[:1200])
    elif cmd == "chapters":
        r = chapter_list(s)
        print(f"HTTP {r.status_code}  {len(r.text)} bytes")
        txt = r.text
        print(txt[:800])
        out = ROOT / "scratch" / "chapters.html"
        out.write_text(txt, "utf-8")
        print(f"\n已存 {out}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
