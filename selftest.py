# -*- coding: utf-8 -*-
"""
无设备自检：用伪造的 WDA source XML 跑通 解析 -> 判题 -> 选项定位 全链路。
不联网、不碰 iPhone、不调 LLM。

    python selftest.py
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET

import answer
import exam
import stealth

FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    mark = "ok  " if cond else "FAIL"
    print(f"[{mark}] {name}" + (f"  <- {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def el(tag: str, x=0, y=0, w=0, h=0, **kw) -> str:
    attrs = " ".join(f'{k}="{v}"' for k, v in kw.items())
    return (f'<XCUIElementType{tag} type="XCUIElementType{tag}" '
            f'x="{x}" y="{y}" width="{w}" height="{h}" {attrs}/>')


def wrap(inner: str, sw=390, sh=844) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<AppiumAUT>\n'
        f'<XCUIElementTypeApplication type="XCUIElementTypeApplication" name="学习通" '
        f'label="学习通" x="0" y="0" width="{sw}" height="{sh}">\n'
        f'<XCUIElementTypeWindow type="XCUIElementTypeWindow" x="0" y="0" width="{sw}" height="{sh}">\n'
        f'<XCUIElementTypeOther type="XCUIElementTypeOther" x="0" y="0" width="{sw}" height="{sh}">\n'
        f"{inner}\n"
        "</XCUIElementTypeOther></XCUIElementTypeWindow></XCUIElementTypeApplication>\n</AppiumAUT>"
    )


def page_single() -> str:
    opts = ["A. 网络层负责端到端通信", "B. 传输层负责路由选择",
            "C. 应用层提供可靠传输", "D. 数据链路层实现比特传输"]
    inner = (
        el("StaticText", 330, 60, 44, 20, value="1/50", label="1/50")
        + el("StaticText", 16, 100, 60, 22, value="单选题", label="单选题")
        + el("StaticText", 16, 130, 358, 60,
             value="1. 下列关于计算机网络的说法正确的是（ ）",
             label="1. 下列关于计算机网络的说法正确的是（ ）")
    )
    y = 210
    for o in opts:
        inner += (f'<XCUIElementTypeCell type="XCUIElementTypeCell" x="16" y="{y}" '
                  f'width="358" height="48">'
                  + el("Button", 16, y, 358, 48, label=o)
                  + "</XCUIElementTypeCell>")
        y += 56
    inner += el("Button", 250, 760, 120, 44, label="下一题")
    return wrap(inner)


def page_multi() -> str:
    opts = ["A. 甲", "B. 乙", "C. 丙", "D. 丁", "E. 戊"]
    inner = (
        el("StaticText", 330, 60, 44, 20, value="7/50", label="7/50")
        + el("StaticText", 16, 100, 80, 22, value="多选题", label="多选题")
        + el("StaticText", 16, 130, 358, 50,
             value="7. 下列属于操作系统的有（ ）", label="7. 下列属于操作系统的有（ ）")
    )
    y = 200
    for o in opts:
        inner += (f'<XCUIElementTypeCell type="XCUIElementTypeCell" x="16" y="{y}" '
                  f'width="358" height="44">'
                  + el("Button", 16, y, 358, 44, label=o)
                  + "</XCUIElementTypeCell>")
        y += 50
    inner += el("Button", 250, 760, 120, 44, label="下一题")
    return wrap(inner)


def page_judge_last() -> str:
    inner = (
        el("StaticText", 320, 60, 54, 20, value="50/50", label="50/50")
        + el("StaticText", 16, 100, 80, 22, value="判断题", label="判断题")
        + el("StaticText", 16, 130, 358, 50,
             value="50. 光纤的传输速率高于双绞线。（ ）",
             label="50. 光纤的传输速率高于双绞线。（ ）")
        + f'<XCUIElementTypeCell type="XCUIElementTypeCell" x="16" y="200" width="358" height="48">'
        + el("Button", 16, 200, 358, 48, label="A. 正确") + "</XCUIElementTypeCell>"
        + f'<XCUIElementTypeCell type="XCUIElementTypeCell" x="16" y="256" width="358" height="48">'
        + el("Button", 16, 256, 358, 48, label="B. 错误") + "</XCUIElementTypeCell>"
        + el("Button", 40, 760, 110, 44, label="上一题")
        + el("Button", 240, 760, 110, 44, label="交卷")
    )
    return wrap(inner)


def page_split_letters() -> str:
    """选项用独立字母 + 右侧文本（另一种常见实现）。"""
    rows = [("A", "上海"), ("B", "北京"), ("C", "广州")]
    inner = (
        el("StaticText", 330, 60, 44, 20, value="3/20", label="3/20")
        + el("StaticText", 16, 100, 60, 22, value="单选题", label="单选题")
        + el("StaticText", 16, 130, 358, 40, value="3. 中国的首都是（ ）",
             label="3. 中国的首都是（ ）")
    )
    y = 200
    for L, txt in rows:
        inner += el("StaticText", 20, y, 24, 24, label=L)
        inner += el("StaticText", 60, y, 300, 24, label=txt)
        y += 48
    inner += el("Button", 250, 760, 120, 44, label="下一题")
    return wrap(inner)


def page_blank() -> str:
    inner = (
        el("StaticText", 330, 60, 44, 20, value="12/20", label="12/20")
        + el("StaticText", 16, 100, 60, 22, value="填空题", label="填空题")
        + el("StaticText", 16, 130, 358, 50,
             value="12. OSI 参考模型共分为 ______ 层。",
             label="12. OSI 参考模型共分为 ______ 层。")
        + el("TextField", 16, 200, 200, 36, label="请输入答案")
        + el("Button", 250, 760, 120, 44, label="下一题")
    )
    return wrap(inner)


# ---------------------------------------------------------------- 用例

def t_parse_single() -> None:
    scr = exam.build_screen(exam.parse(page_single()))
    check("单选: 屏尺寸", (scr.width, scr.height) == (390, 844), str((scr.width, scr.height)))
    check("单选: 进度 1/50", (scr.index, scr.total) == (1, 50), f"{scr.index}/{scr.total}")
    check("单选: 题型", scr.qtype == "单选题", scr.qtype)
    check("单选: 4 个选项", len(scr.options) == 4, str(scr.options))
    check("单选: 选项文本去前缀", scr.options[0] == "网络层负责端到端通信", scr.options[0])
    check("单选: 题干含关键词", "计算机网络" in scr.stem, scr.stem)
    check("单选: 题干不含题号前缀以外的噪声", "1/50" not in scr.stem, scr.stem)
    check("单选: 有下一题按钮", scr.next_btn is not None and "下一题" in scr.next_btn.text)
    check("单选: 点击目标为 Cell", scr.option_elems[0].etype == "XCUIElementTypeCell",
          scr.option_elems[0].etype)
    check("单选: 首选项点击点落在屏内",
          0 < scr.option_elems[0].cx < 390 and 0 < scr.option_elems[0].cy < 844,
          f"{scr.option_elems[0].cx},{scr.option_elems[0].cy}")


def t_parse_multi() -> None:
    scr = exam.build_screen(exam.parse(page_multi()))
    check("多选: 5 个选项", len(scr.options) == 5, str(scr.options))
    check("多选: 题型", scr.qtype == "多选题", scr.qtype)
    check("多选: 题干", "操作系统的有" in scr.stem, scr.stem)
    check("多选: 进度 7/50", (scr.index, scr.total) == (7, 50), f"{scr.index}/{scr.total}")


def t_parse_judge_last() -> None:
    scr = exam.build_screen(exam.parse(page_judge_last()))
    check("判断: 2 个选项", len(scr.options) == 2, str(scr.options))
    check("判断: 题型", scr.qtype == "判断题", scr.qtype)
    check("判断: 末题 50/50", (scr.index, scr.total) == (50, 50), f"{scr.index}/{scr.total}")
    check("判断: 有交卷按钮", scr.submit_btn is not None and "交卷" in scr.submit_btn.text)
    check("判断: 交卷不是下一题", scr.next_btn is None, str(scr.next_btn))


def t_parse_split_letters() -> None:
    scr = exam.build_screen(exam.parse(page_split_letters()))
    check("裸字母: 3 个选项", len(scr.options) == 3, str(scr.options))
    check("裸字母: 内容配对", scr.options[1] == "北京", str(scr.options))


def t_parse_blank() -> None:
    scr = exam.build_screen(exam.parse(page_blank()))
    check("填空: 题干", "OSI" in scr.stem, scr.stem)
    check("填空: 无字母选项", len(scr.options) == 0, str(scr.options))
    check("填空: 有下一题", scr.next_btn is not None)


def t_norm_and_bank() -> None:
    a = answer.norm("1. 下列关于计算机网络的说法正确的是（ ）")
    b = answer.norm("下列关于计算机网络的说法正确的是( )")
    check("归一化: 题号+全半角等价", a == b, f"{a!r} != {b!r}")
    check("归一化: 空白折叠", answer.norm("  甲  乙 ") == "甲乙")
    check("题干 key 稳定", answer.key_of("1. 甲题") != answer.key_of("2. 乙题"))

    bank = {"version": 1, "items": {}}
    answer.bank_put(bank, "1. 下列关于计算机网络的说法正确的是（ ）",
                    ["网络层负责端到端通信"], "single", "A", src="manual")
    hit, score = answer.bank_lookup(bank, "下列关于计算机网络的说法正确的是( )")
    check("题库: 归一化命中", hit is not None and score == 1.0, f"score={score}")

    near, nscore = answer.bank_lookup(bank, "下列关于计算机网络的说法正确是（ ）")
    check("题库: 模糊命中(漏字)", near is not None, f"score={nscore}")

    miss, mscore = answer.bank_lookup(bank, "今天天气不错适合出门散步")
    check("题库: 无关题不误命中", miss is None, f"score={mscore}")


def t_letters() -> None:
    opts = ["甲", "乙", "丙", "丁"]
    check("答案转换: 单字母", answer.to_letters("B", opts) == ["B"])
    check("答案转换: 多字母", answer.to_letters("ABD", opts) == ["A", "B", "D"])
    check("答案转换: 越界字母被丢", answer.to_letters("ACEF", opts) == ["A", "C"],
          str(answer.to_letters("ACEF", opts)))
    check("答案转换: 小写", answer.to_letters("c", opts) == ["C"])
    check("答案转换: 文本回退", "C" in answer.to_letters("答案是 丙", opts))


def t_type_guess() -> None:
    check("题型: 判断题两选项", answer.guess_type("光纤比双绞线快", ["正确", "错误"]) == "judge")
    check("题型: 单选题四选项", answer.guess_type("下列哪个是", ["a", "b", "c", "d"]) == "single")
    check("题型: 无选项即填空", answer.guess_type("OSI 有几层 ____", []) == "fill")
    check("题型: 简答关键词", answer.guess_type("简述 TCP 三次握手（10分）", [], "简答题") == "short")
    check("题型: 多选关键词", answer.guess_type("下列属于 x 的有", ["a", "b"], "多选题") == "multi")


def t_parse_robust() -> None:
    check("空输入不炸", exam.parse("") == [])
    check("坏 XML 不炸", exam.parse("<not-closed>") == [])
    scr = exam.build_screen([])
    check("空元素表给出空 Screen", scr.stem == "" and scr.options == [])
    check("畸形 XML 不抛异常", isinstance(exam.parse("<?xml?><a><b/>"), list))


def t_guard_texts() -> None:
    v = stealth.scan_texts(["请正对摄像头完成人脸识别", "下一题"])
    check("守卫: 人脸页触发停止", v.stop and v.hard, str(v))
    check("守卫: 记录命中词", "人脸识别" in v.hits, str(v.hits))

    v2 = stealth.scan_texts(["监考中", "剩余 40 分钟"])
    check("守卫: 监考页触发", v2.stop, str(v2))

    v3 = stealth.scan_texts(["单选题", "下一题", "1/50"])
    check("守卫: 正常答题页不误报", not v3.stop, str(v3))

    # 题目本体含关键词时不能误停 —— risk_texts 要把它剔掉
    stem = "下列关于人脸识别技术的描述正确的是（ ）"
    texts = ["人脸识别", stem, "下一题"]
    filtered = stealth.risk_texts(texts, stem, ["A. 需要活体检测"])
    check("守卫: 题干命中词被剔除", "人脸识别" not in filtered, str(filtered))
    check("守卫: 题干不触发停止", not stealth.scan_texts(filtered).stop, str(filtered))

    only_option = stealth.risk_texts(["A. 需要活体检测"], "", ["A. 需要活体检测"])
    check("守卫: 选项文本被剔除", only_option == [], str(only_option))


def t_guard_view() -> None:
    big = exam.Elem(0, "XCUIElementTypeImage", "", "", "", 0, 0, 390, 700, -1, 0)
    v = stealth.scan_view([big], 390, 844)
    check("守卫: 全屏图判为可疑", v.stop and v.hard, str(v))

    small = exam.Elem(0, "XCUIElementTypeImage", "", "", "", 10, 10, 40, 40, -1, 0)
    check("守卫: 小图标不触发", not stealth.scan_view([small], 390, 844).stop)

    m = stealth.merge(stealth.Verdict(False, False), stealth.Verdict(True, True, ["x"], "y"))
    check("守卫: merge 取并集", m.stop and m.hard and m.hits == ["x"], str(m))


def t_pacer() -> None:
    p = stealth.Pacer("human", seed=7)
    rs = [p.reaction() for _ in range(300)]
    check("节奏: reaction 恒正", all(r > 0 for r in rs))
    check("节奏: reaction 有随机性", max(rs) - min(rs) > 0.05, f"{min(rs):.2f}..{max(rs):.2f}")
    check("节奏: reaction 不超上限", max(rs) < 3.0, f"max={max(rs):.2f}")

    f = stealth.Pacer("fast", seed=7)
    fmax, hmax = max(f.reaction() for _ in range(200)), max(rs)
    check("节奏: fast 明显更快", fmax < hmax, f"{fmax:.2f} vs {hmax:.2f}")

    check("节奏: 阅读时长随字数增加", p.read(600) >= p.read(20), "600字应不短于20字")
    check("节奏: 阅读时长有上限", max(p.read(9999) for _ in range(50)) <= 8.0)
    check("节奏: after_page 会偶尔变长",
          len({round(p.after_page(), 1) for _ in range(40)}) > 5)


def t_jitter() -> None:
    e = exam.Elem(0, "XCUIElementTypeCell", "", "", "", 100, 200, 300, 50, -1, 0)
    p = stealth.Pacer(seed=3)
    pts = [p.jitter(e) for _ in range(200)]
    check("抖动: x 落在元素内", all(100 <= x <= 400 for x, _ in pts),
          f"{min(x for x,_ in pts)}..{max(x for x,_ in pts)}")
    check("抖动: y 落在元素内", all(200 <= y <= 250 for _, y in pts),
          f"{min(y for _,y in pts)}..{max(y for _,y in pts)}")
    check("抖动: 不是永远正中", len(set(pts)) > 20, str(len(set(pts))))

    tiny = exam.Elem(0, "XCUIElementTypeStaticText", "", "", "", 10, 10, 2, 2, -1, 0)
    x, y = p.jitter(tiny)
    check("抖动: 极小元素不越界", 10 <= x <= 12 and 10 <= y <= 12, f"{x},{y}")


def t_answer_sources() -> None:
    stem = "9Z7 测试专用题干 mk3 不会撞题库"
    opts = ["甲", "乙", "丙", "丁"]
    k = answer.key_of(stem)
    got = answer.decide_offline(stem, opts, {k: {"stem": stem, "answer": "BC"}})
    check("答案源: answers 精确命中", got["answer"] == "BC", str(got))
    check("答案源: letters 正确", answer.to_letters(got["answer"], opts) == ["B", "C"])

    near = answer.decide_offline(stem + "（ ）", opts, {k: {"stem": stem, "answer": "A"}})
    check("答案源: answers 模糊命中", near["source"].startswith("answers"), str(near))

    try:
        answer.decide_offline("完全没答案的题目 QXZ9", opts, {})
        check("答案源: 缺答案抛 NeedHuman", False, "没抛")
    except answer.NeedHuman:
        check("答案源: 缺答案抛 NeedHuman", True)

    cfg = answer.config()
    check("配置: 可读且字段齐全",
          all(k2 in cfg for k2 in ("provider", "base_url", "model", "api_key_env")), str(cfg))


def t_exam_modes() -> None:
    import inspect
    src = inspect.getsource(exam.main)
    for flag in ("--collect", "--apply", "--dry", "--pace", "--max-wait"):
        check(f"入口: 有 {flag}", flag in src)


def main() -> int:
    for fn in (t_parse_single, t_parse_multi, t_parse_judge_last, t_parse_split_letters,
               t_parse_blank, t_norm_and_bank, t_letters, t_type_guess, t_parse_robust,
               t_guard_texts, t_guard_view, t_pacer, t_jitter, t_answer_sources,
               t_exam_modes):
        print(f"\n=== {fn.__name__} ===")
        fn()
    print("\n" + "=" * 50)
    if FAILED:
        print(f"{len(FAILED)} 项失败: {FAILED}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
