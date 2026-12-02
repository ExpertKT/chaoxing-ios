# -*- coding: utf-8 -*-
"""
人类化节奏 + 风控熔断。

两条原则：
  1. 节奏像人：反应时间对数正态、点击点抖动、按题干长度阅读、偶尔长停顿。
     固定 sleep 是最好认的机器人指纹。
  2. 遇到风控先停手，不是退出。暂停期间一个点击都不发；条件消失自动续跑。

"不能失效" 落在 Guard.recover()：任何 WDA 异常（session 被学习通打死、
应用被挂起、隧道抖动）都转成暂停 + 重建 session + 重试，而不是抛出去终止进程。
"""
from __future__ import annotations

import json
import math
import random
import time
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "scratch" / "guard-state.json"

# ---------------------------------------------------------------- 风控信号

# 命中即停手。宁可多停一次，也不能在有人脸校验的页面上乱点。
GUARD_PATTERNS: tuple[str, ...] = (
    # 人脸 / 活体
    "人脸识别", "人脸验证", "人脸采集", "人脸", "活体", "眨眼", "张张嘴", "摇头",
    "正对摄像头", "请正对", "面部", "面容", "请勿遮挡", "光线充足", "识别中",
    "抓拍", "拍照留存", "前置摄像头", "摄像头",
    # 监考 / 防作弊
    "监考", "监考中", "录音", "录像", "录屏", "屏幕共享", "屏幕录制",
    "检测到您", "检测到切屏", "切屏", "离开考试", "离开页面", "返回考试",
    "异常行为", "违规", "作弊", "身份核验", "验证身份", "核验身份",
    # 考试前确认（不该由脚本代点）
    "考试须知", "诚信考试", "承诺书", "开始考试", "确认参加",
)

# 这些词说明是「人在被要求做什么」，脚本必须让位。
HARD_STOP = ("人脸", "活体", "眨眼", "张张嘴", "摇头", "正对", "面容", "核验身份",
             "验证身份", "监考", "录像", "录屏", "抓拍", "摄像头")


@dataclass
class Verdict:
    stop: bool
    hard: bool
    hits: list[str] = field(default_factory=list)
    reason: str = ""

    def __bool__(self) -> bool:
        return self.stop


def scan_texts(texts: list[str]) -> Verdict:
    blob = " ".join(t for t in texts if t)
    hits = [p for p in GUARD_PATTERNS if p in blob]
    if not hits:
        return Verdict(False, False)
    hard = any(h in blob for h in HARD_STOP)
    return Verdict(True, hard, hits, "命中风控关键词: " + "/".join(hits[:6]))


def scan_view(elems, screen_w: int, screen_h: int) -> Verdict:
    """除了文本，还看「有没有明显不是答题页」的形状。

    全屏大图 + 无文本，通常就是相机预览或遮罩页。
    """
    if not elems or not screen_w or not screen_h:
        return Verdict(False, False)
    big_img = [
        e for e in elems
        if e.etype == "XCUIElementTypeImage"
        and e.w >= screen_w * 0.8 and e.h >= screen_h * 0.35
    ]
    texts = [e.text for e in elems if e.text]
    if big_img and len("".join(texts)) < 24:
        return Verdict(True, True, ["全屏图像遮罩"], "疑似相机预览/遮罩页，停手")
    return Verdict(False, False)


def merge(*vs: Verdict) -> Verdict:
    live = [v for v in vs if v and v.stop]
    if not live:
        return Verdict(False, False)
    return Verdict(
        True,
        any(v.hard for v in live),
        [h for v in live for h in v.hits],
        " | ".join(v.reason for v in live),
    )


def risk_texts(texts: list[str], stem: str = "", options: list[str] | None = None) -> list[str]:
    """剔除题干/选项本体后再交给关键词扫描。

    否则「下列关于人脸识别技术的描述正确的是」这种正常考题会被当成风控页，
    保守型不等于无脑停。题目内容已经由解析器认领，风控只看剩下的页面控制文本。
    """
    body = (stem or "") + " " + " ".join(options or [])
    out = []
    for t in texts:
        if not t:
            continue
        if stem and t in stem:
            continue
        if options and t in options:
            continue
        out.append(t)
    return out


# ---------------------------------------------------------------- 节奏

class Pacer:
    """保守型节奏。pace=fast 只是缩小系数，不取消随机性。"""

    def __init__(self, pace: str = "human", seed: int | None = None):
        self.fast = pace == "fast"
        self.rng = random.Random(seed)
        self.n = 0

    def _ln(self, median: float, sigma: float = 0.38) -> float:
        """对数正态：中位数 median，长尾但不会真的等太久。"""
        v = self.rng.lognormvariate(0.0, sigma)
        lo, hi = median * 0.45, median * 2.0
        return max(lo, min(hi, median * v))

    def scale(self, x: float) -> float:
        return x * (0.45 if self.fast else 1.0)

    # 看完一屏到动手
    def reaction(self) -> float:
        return self.scale(self._ln(0.55))

    # 按题干字数估算阅读时间：中文约 6 字/秒，封顶 8s
    def read(self, chars: int) -> float:
        sec = min(6.0, max(0.35, chars / 6.0))
        return min(8.0, self.scale(self._ln(sec, 0.3)))

    # 两次点击之间
    def between_taps(self) -> float:
        return self.scale(self._ln(0.42, 0.45))

    # 翻题之后
    def after_page(self) -> float:
        self.n += 1
        base = self._ln(1.0, 0.4)
        if not self.fast and self.n % self.rng.randint(4, 7) == 0:
            base += self.rng.uniform(1.5, 4.0)  # 偶尔走神
        return self.scale(base)

    def sleep(self, sec: float) -> None:
        time.sleep(max(0.05, sec))

    # 点击点抖动：保持在元素内部，别永远正中
    def jitter(self, e, margin: int = 3) -> tuple[int, int]:
        mx = max(1, min(margin, e.w // 4))
        my = max(1, min(margin, e.h // 4))
        x = e.x + self.rng.randint(mx, max(mx, e.w - mx))
        y = e.y + self.rng.randint(my, max(my, e.h - my))
        return int(x), int(y)

    # 逐字符输入，模拟打字
    def type_human(self, w, text: str) -> None:
        if not text:
            return
        w.type_text(text)
        self.sleep(self.scale(self._ln(0.25 + len(text) * 0.035, 0.25)))


# ---------------------------------------------------------------- 熔断

class Guard:
    def __init__(self, wda_factory=None, on_pause=None, max_wait: float = 0.0):
        """
        wda_factory: 无参可调用，返回一个已可用的 WDA（用于重建 session）
        on_pause:    (verdict, seconds) -> None 外部通知钩子
        max_wait:    0 = 无限等；>0 超时也继续等，只降频
        """
        self.wda_factory = wda_factory
        self.on_pause = on_pause
        self.max_wait = max_wait
        self.paused = False

    # -- 状态落盘，方便人盯着看
    def _write(self, **kw) -> None:
        STATE.parent.mkdir(exist_ok=True)
        kw["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(kw, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(STATE)

    def _alert(self, reason: str) -> None:
        print(f"\n[GUARD] 暂停：{reason}\n[GUARD] 已停手，等人脸/监考校验过去。恢复后自动继续。\n")
        try:
            import winsound
            winsound.Beep(880, 220)
            winsound.Beep(660, 220)
        except Exception:
            print("\a", end="", flush=True)

    # -- 主入口
    def checkpoint(self, w, collect_texts, collect_elems, screen_w, screen_h) -> bool:
        """返回 True 表示刚刚发生过暂停并已恢复（调用方应重读页面）。"""
        verdict = merge(
            scan_texts(collect_texts() if callable(collect_texts) else collect_texts),
            scan_view(collect_elems() if callable(collect_elems) else collect_elems,
                      screen_w, screen_h),
        )
        if not verdict.stop:
            if self.paused:
                self.paused = False
                self._write(paused=False, reason="")
                print("[GUARD] 风险特征消失，继续。")
            return False
        self.pause_and_wait(w, verdict)
        return True

    def pause_and_wait(self, w, verdict: Verdict) -> None:
        self.paused = True
        self._alert(verdict.reason)
        self._write(paused=True, reason=verdict.reason, hard=verdict.hard,
                    hits=verdict.hits, waiting=True)
        started = time.time()
        interval = 2.0
        rebuilt = False
        while True:
            time.sleep(interval)
            elapsed = time.time() - started
            if self.on_pause:
                try:
                    self.on_pause(verdict, elapsed)
                except Exception:
                    pass
            # 慢慢拉长轮询，别把 WDA 打爆
            interval = min(8.0, interval + 0.5)

            try:
                texts, elems, sw, sh = _probe(w)
            except Exception as e:  # WDA 挂了 = 更要等，不是退出
                print(f"[GUARD] 探测失败({type(e).__name__})，{interval:.0f}s 后重试")
                w = self._rebuild(w) if not rebuilt else w
                rebuilt = True
                continue

            still = merge(scan_texts(texts), scan_view(elems, sw, sh))
            if not still.stop:
                self.paused = False
                self._write(paused=False, reason="", waited_s=round(elapsed, 1))
                print(f"[GUARD] 等了 {elapsed:.0f}s，风险消失，继续答题。")
                return
            print(f"[GUARD] 仍在风险页（{still.hits[:3]}），已等 {elapsed:.0f}s，继续等…")

    def _rebuild(self, w):
        if not self.wda_factory:
            return w
        try:
            nw = self.wda_factory()
            if hasattr(w, "close"):
                try:
                    w.close()
                except Exception:
                    pass
            print("[GUARD] 已重建 WDA session")
            return nw
        except Exception as e:
            print(f"[GUARD] 重建 session 失败: {e}")
            return w


def _probe(w):
    """读一屏，返回 (risk_texts, elems, w, h)。延迟 import 避免循环依赖。"""
    import exam
    elems = exam.parse(w.source())
    scr = exam.build_screen(elems)
    return risk_texts(scr.texts, scr.stem, scr.options), elems, scr.width, scr.height


def retry(fn, attempts: int = 3, wait: float = 1.5, label: str = ""):
    """给所有 WDA 调用套一层重试。最后一次仍失败才抛。"""
    last = None
    for i in range(attempts):
        try:
            return fn()
        except (urllib.error.URLError, OSError, RuntimeError, ValueError) as e:
            last = e
            if i < attempts - 1:
                print(f"[retry] {label or fn.__name__} 第 {i + 1} 次失败({type(e).__name__})，重试")
                time.sleep(wait * (i + 1))
    raise last
