# -*- coding: utf-8 -*-
"""
答题引擎。三路答案源，优先级固定：

    题库 bank  ->  外部 API  ->  人工/会话批答

题库永远先查：命中就不花钱、不联网、答案还稳定。
外部 API 给 key 就能自己答（OpenAI 兼容，DeepSeek/OpenAI/任意中转都行）。
manual 模式不自己答，把题挂起交给 exam.py 的 collect/apply 两趟流程。

配置文件 config.json（缺了就用 bank+manual）:
{
  "provider": "external",          // external | manual | bank
  "api": "openai",                 // openai 兼容（默认）
  "base_url": "https://api.deepseek.com/v1",
  "model": "deepseek-chat",
  "api_key_env": "EXAM_API_KEY",   // 从环境变量取 key，不写进文件
  "timeout": 90
}
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
BANK_PATH = ROOT / "bank" / "bank.json"
CONFIG_PATH = ROOT / "config.json"
SCORE_CUTOFF = 0.92

DEFAULT_CONFIG = {
    "provider": "manual",
    "api": "openai",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key_env": "EXAM_API_KEY",
    "timeout": 90,
}


class NeedHuman(Exception):
    """manual 模式下用来把题交出去。"""

    def __init__(self, stem: str, options: list[str], qtype: str):
        super().__init__(stem[:60])
        self.stem, self.options, self.qtype = stem, options, qtype


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text("utf-8")))
        except json.JSONDecodeError:
            print(f"[warn] {CONFIG_PATH} 不是合法 JSON，按默认配置走", file=sys.stderr)
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")


# ---------------------------------------------------------------- 归一化

_PUNCT = str.maketrans({
    "，": ",", "。": ".", "、": ",", "；": ";", "：": ":",
    "（": "(", "）": ")", "【": "[", "】": "]", "《": "<", "》": ">",
    "“": '"', "”": '"', "‘": "'", "’": "'", "—": "-", "－": "-",
    "　": " ",
})
_LEAD_NO = re.compile(r"^\s*(?:第\s*\d+\s*题|\d+\s*[\.．、\)]|[（(]\s*\d+\s*[)）])\s*")
_OPT = re.compile(r"^\s*([A-H])\s*[\.．、\)：:]\s*(.*)$", re.S)
_TYPE_WORDS = [
    ("single", ("单选", "单项选择")),
    ("multi", ("多选", "多项选择", "不定项")),
    ("judge", ("判断", "对错")),
    ("fill", ("填空",)),
    ("short", ("简答", "论述", "问答", "名词解释", "计算")),
]


def norm(text: str) -> str:
    if not text:
        return ""
    s = str(text).translate(_PUNCT)
    s = _LEAD_NO.sub("", s)
    s = re.sub(r"[（(]\s*\d+(?:\.\d+)?\s*分\s*[)）]", "", s)
    s = re.sub(r"\s+", "", s)
    return s.strip(" .。,;:")


def key_of(stem: str) -> str:
    return hashlib.sha1(norm(stem).encode("utf-8")).hexdigest()[:16]


def split_option(text: str) -> tuple[str, str] | None:
    m = _OPT.match(text or "")
    return (m.group(1).upper(), m.group(2).strip()) if m else None


def guess_type(stem: str, options: list[str], hint: str = "") -> str:
    blob = f"{hint} {stem} " + " ".join(options)
    for t, words in _TYPE_WORDS:
        if any(w in blob for w in words):
            return t
    if not options:
        return "fill"
    if len(options) == 2:
        lo = " ".join(options)
        if all(k in lo for k in ("对", "错")) or all(k in lo for k in ("正确", "错误")):
            return "judge"
        if all(len(o) <= 6 for o in options):
            return "judge"
    return "single"


# ---------------------------------------------------------------- 题库

def load_bank() -> dict:
    if not BANK_PATH.exists():
        return {"version": 1, "items": {}}
    try:
        data = json.loads(BANK_PATH.read_text("utf-8"))
    except json.JSONDecodeError:
        return {"version": 1, "items": {}}
    data.setdefault("version", 1)
    data.setdefault("items", {})
    return data


def save_bank(bank: dict) -> None:
    BANK_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = BANK_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(bank, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(BANK_PATH)


def bank_lookup(bank: dict, stem: str) -> tuple[dict | None, float]:
    k = key_of(stem)
    if k in bank["items"]:
        return bank["items"][k], 1.0
    target = norm(stem)
    if not target:
        return None, 0.0
    best, best_score = None, 0.0
    for item in bank["items"].values():
        cand = norm(item.get("stem", ""))
        if not cand:
            continue
        if cand == target:
            return item, 1.0
        score = difflib.SequenceMatcher(None, target, cand).ratio()
        if score > best_score:
            best, best_score = item, score
    return (best, best_score) if best_score >= SCORE_CUTOFF else (None, best_score)


def bank_put(bank: dict, stem: str, options: list[str], qtype: str,
             answer: str, src: str = "llm") -> dict:
    k = key_of(stem)
    old = bank["items"].get(k, {})
    entry = {
        "stem": stem.strip(),
        "type": qtype or old.get("type") or "single",
        "options": options,
        "answer": answer,
        "src": src,
        "hits": int(old.get("hits", 0)) + 1,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    bank["items"][k] = entry
    return entry


# ---------------------------------------------------------------- 外部 API

SYS_PROMPT = """你是考试答题器。只看题干和选项，直接给出答案。
严格输出一个 JSON 对象，不要解释、不要 markdown 代码块。
{"answer": "A"}        单选/判断：单个大写字母
{"answer": "ABD"}      多选：连续大写字母，按字母序，必须给全，宁多勿漏
{"answer": "文本"}     填空/简答：直接给要填的内容
判断题 A 表示正确、B 表示错误（按实际选项字母）。
不确定也要给一个最可能的答案。"""


def _prompt(stem: str, options: list[str], qtype: str) -> str:
    lines = [f"题型: {qtype}", f"题干: {stem}"]
    for i, o in enumerate(options):
        lines.append(f"选项 {chr(65 + i)}: {o}")
    if not options:
        lines.append("（无选项，填空/简答）")
    return "\n".join(lines)


def external_answer(stem: str, options: list[str], qtype: str, cfg: dict) -> str:
    key = os.environ.get(cfg.get("api_key_env") or "EXAM_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            f"没读到 API key。设置环境变量 {cfg.get('api_key_env')}，"
            f"或改成 manual 模式让我人工答。"
        )
    base = (cfg.get("base_url") or "").rstrip("/")
    body = {
        "model": cfg.get("model"),
        "messages": [
            {"role": "system", "content": SYS_PROMPT},
            {"role": "user", "content": _prompt(stem, options, qtype)},
        ],
        "temperature": 0,
        "stream": False,
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=float(cfg.get("timeout", 90))) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    raw = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "")
    ans = _extract_answer(raw or "", len(options) or 4)
    if not ans:
        raise RuntimeError(f"API 返回无法解析: {raw[:200]!r}")
    return ans


def _extract_answer(raw: str, n_options: int) -> str:
    txt = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        obj = json.loads(txt)
        val = obj.get("answer") if isinstance(obj, dict) else obj
        if val is not None:
            return str(val).strip()
    except json.JSONDecodeError:
        pass
    m = re.search(r'"?answer"?\s*[:=]\s*"?([^",}\n]+)', txt)
    if m:
        return m.group(1).strip().strip('"')
    letters = sorted(set(re.findall(r"\b([A-H])\b", txt.upper())))
    if letters and all(ord(c) - 64 <= max(n_options, 1) for c in letters):
        return "".join(letters)
    return (txt.splitlines()[0].strip() if txt else "")[:60]


# ---------------------------------------------------------------- 对外

def decide(stem: str, options: list[str], hint: str = "") -> dict:
    """返回 dict(answer, source, type, score[, model])。manual 模式抛 NeedHuman。"""
    cfg = config()
    qtype = guess_type(stem, options, hint)

    bank = load_bank()
    item, score = bank_lookup(bank, stem)
    if item and item.get("answer"):
        item["hits"] = int(item.get("hits", 0)) + 1
        save_bank(bank)
        return {"answer": item["answer"], "source": item.get("src", "bank"),
                "type": item.get("type", qtype), "score": round(score, 3)}

    provider = (cfg.get("provider") or "manual").lower()
    if provider in ("external", "openai", "api"):
        ans = external_answer(stem, options, qtype, cfg)
        bank_put(bank, stem, options, qtype, ans, src="api")
        save_bank(bank)
        return {"answer": ans, "source": "api", "type": qtype,
                "score": round(score, 3), "model": cfg.get("model")}

    raise NeedHuman(stem, options, qtype)


def _ans_value(v) -> str:
    """answers.json 的值既可以是 {"stem":..,"answer":..} 也可以是裸字符串。"""
    if isinstance(v, dict):
        return str(v.get("answer", "") or "")
    return str(v or "")


def decide_offline(stem: str, options: list[str], answers: dict, hint: str = "") -> dict:
    """apply 模式：只查题库和给定 answers，绝不联网、绝不抛 NeedHuman。"""
    qtype = guess_type(stem, options, hint)
    bank = load_bank()
    item, score = bank_lookup(bank, stem)
    if item and item.get("answer"):
        return {"answer": item["answer"], "source": "bank",
                "type": item.get("type", qtype), "score": round(score, 3)}
    k = key_of(stem)
    if k in answers:
        return {"answer": _ans_value(answers[k]), "source": "answers",
                "type": qtype, "score": 1.0}
    hit, hscore = None, 0.0
    for ak, av in answers.items():
        ref = av.get("stem", "") if isinstance(av, dict) else ""
        sc = difflib.SequenceMatcher(None, norm(stem), norm(ref)).ratio()
        if sc > hscore:
            hit, hscore = av, sc
    if hit is not None and hscore >= SCORE_CUTOFF:
        return {"answer": _ans_value(hit), "source": "answers-fuzzy",
                "type": qtype, "score": round(hscore, 3)}
    raise NeedHuman(stem, options, qtype)


def to_letters(answer: str, options: list[str]) -> list[str]:
    a = (answer or "").strip().upper()
    n = len(options)
    if not n:
        return []
    valid = {chr(65 + i) for i in range(n)}
    hit = [c for c in dict.fromkeys(re.findall(r"[A-H]", a)) if c in valid]
    if hit and len(a) <= 8:
        return hit
    for i, o in enumerate(options):
        if norm(o) and norm(o) in norm(answer):
            return [chr(65 + i)]
    if len(a) == 1 and a.isalpha():  # 题库里存的是 'A'..'H' 但选项没前缀
        return [a] if a in valid else []
    return []


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
    elif argv[0] == "--config":
        cfg = config()
        cfg.update(json.loads(argv[1]) if len(argv) > 1 else {})
        save_config(cfg)
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
    elif argv[0] == "--json":
        p = json.loads(argv[1])
        print(json.dumps(decide(p["stem"], p.get("options", []), p.get("hint", "")),
                         ensure_ascii=False, indent=2))
    else:
        print(json.dumps(decide(argv[0], argv[1:]), ensure_ascii=False, indent=2))
