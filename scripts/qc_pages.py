# -*- coding: utf-8 -*-
"""
qc_pages.py —— 页级数字化质检（阅卷SKILL v1.8 新增）

用途：转全文之后、跑 M1-M10 之前，先盘一遍"每一页到底读到了什么"。
把「反向抽查／验 negatives」从一句口号变成可执行的页清单：
 - 声明页数 vs 实得页标记是否对得上（缺页/重页/乱序）
 - 哪些页 OCR 出来是空白或极短（可能藏着印章、捺印、照片、手写、签名、分隔页）
 - 哪些页是 OCR 件（检索件，非定案依据）

设计原则：机器只标"这页可能没读到内容"，**不判这页有没有证据**。
空白/短页一律列成「须回原图核」清单，交律师逐页定性（机器穷举、律师判断）。

输入是 juanyi.py 产出的「全文.md」，页标记为 `=== 第 N 页 [OCR] ===`。

用法：
  python qc_pages.py <卷1>/全文.md [<卷2>/全文.md ...] -o <输出目录> [--threshold 20]

输出：<输出目录>/10_页级质检.md
"""
import argparse
import os
import re

VERSION = "1.8.3"

# 页标记：兼容 "=== 第 1 页 [OCR] ===" / "=== 第 1 页 ===" / 带全角空格
PAGE_RE = re.compile(r"^={2,}\s*第\s*(\d+)\s*页([^=\n]*)={2,}\s*$", re.M)
DECLARED_RE = re.compile(r"共\s*(\d+)\s*页")
# OCR 引擎自标的空白页提示
BLANK_HINT_RE = re.compile(r"无可识别文字|无文字|本页空白|图像页|空白页")


def label_of(path):
    """卷标识：优先取全文.md 的父目录名（与 analysis.py 一致）。"""
    d = os.path.basename(os.path.dirname(os.path.abspath(path)))
    return d or os.path.basename(path)


def scan_volume(path, threshold):
    t = open(path, encoding="utf-8").read()
    label = label_of(path)

    md = DECLARED_RE.search(t)
    declared = int(md.group(1)) if md else None

    marks = [(int(m.group(1)), m.start(), m.end(), m.group(2)) for m in PAGE_RE.finditer(t)]
    nums = [n for n, _, _, _ in marks]

    ocr_pages = 0
    pages = []
    for i, (n, s, e, tag) in enumerate(marks):
        end = marks[i + 1][1] if i + 1 < len(marks) else len(t)
        body = t[e:end].strip()
        # 去掉可能残留的分隔线，留纯正文长度
        n_chars = len(re.sub(r"\s", "", body))
        is_ocr = "[OCR]" in tag or "OCR" in tag
        if is_ocr:
            ocr_pages += 1
        pages.append({
            "no": n,
            "chars": n_chars,
            "hint_blank": bool(BLANK_HINT_RE.search(body)),
            "preview": re.sub(r"\s+", " ", body)[:40],
            "is_ocr": is_ocr,
        })

    # 序号完整性
    missing, dup, out_of_order = [], [], []
    if nums:
        s = set(nums)
        if declared:
            missing = [x for x in range(1, declared + 1) if x not in s]
        seen = set()
        for x in nums:
            if x in seen:
                dup.append(x)
            seen.add(x)
        out_of_order = [nums[i] for i in range(1, len(nums)) if nums[i] <= nums[i - 1]]

    blank = [p for p in pages if p["chars"] == 0 or p["hint_blank"]]
    short = [p for p in pages if p not in blank and p["chars"] < threshold]

    return {
        "label": label,
        "path": path,
        "declared": declared,
        "got": len(pages),
        "ocr_pages": ocr_pages,
        "missing": missing,
        "dup": sorted(set(dup)),
        "out_of_order": out_of_order,
        "blank": blank,
        "short": short,
        "threshold": threshold,
        "total": len(pages),
    }


def render(results):
    tot_pages = sum(r["total"] for r in results)
    tot_blank = sum(len(r["blank"]) for r in results)
    tot_short = sum(len(r["short"]) for r in results)
    tot_qc = tot_blank + tot_short

    L = [
        "# 页级数字化质检（转全文之后、分析之前）",
        "",
        "由阅卷SKILL v%s 的 `qc_pages.py` 自动生成，仅供办案辅助。" % VERSION,
        "",
        "> **机器只标「这页可能没读到内容」，不判这页有没有证据。**",
        "> 空白/极短页可能藏着印章、捺印、照片、手写签名、附件分隔页，也可能只是空白衬页——",
        "> **一律逐页回原图核，由律师定性**。来源：litigation scanning 两阶段 QC（人工页像对照＋统计校验缺页/重页/空白页）。",
        "> OCR 输出不等于图像完整可读，图像才是权威件；本表所有页均为 `[待核]`。",
        "",
        "## 总览",
        "",
        "| 卷 | 声明页数 | 实得页标记 | OCR件页 | 空白/自标空白 | 极短页(<阈值) | 页序异常 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        seq = "、".join(filter(None, [
            ("缺号" + ",".join(map(str, r["missing"])) if r["missing"] else ""),
            ("重号" + ",".join(map(str, r["dup"])) if r["dup"] else ""),
            ("乱序" if r["out_of_order"] else ""),
        ])) or "无"
        dcl = str(r["declared"]) if r["declared"] is not None else "未声明"
        L.append("| %s | %s | %d | %d | %d | %d | %s |" % (
            r["label"], dcl, r["got"], r["ocr_pages"],
            len(r["blank"]), len(r["short"]), seq))

    L += [
        "",
        "合计 **%d 页**，其中须回原图核的空白/极短页 **%d 页**（空白/自标空白 %d、极短 %d，占 %.1f%%）。" % (
            tot_pages, tot_qc, tot_blank, tot_short, (100.0 * tot_qc / tot_pages) if tot_pages else 0),
        "",
        "> 声明页数与实得页标记对不上、或页序出现缺号/重号/乱序，须先回查转文字环节（断点缓存、页序颠倒、漏页），再跑 M1–M10。",
        "",
        "---",
        "",
    ]

    for r in results:
        L += ["## %s · 须回原图核清单" % r["label"], ""]
        if r["missing"]:
            L.append("- ⚠ **缺号**：%s（声明 %s 页，未见这些页标记）" % (
                "、".join(map(str, r["missing"])), r["declared"]))
        if r["dup"]:
            L.append("- ⚠ **重号**：%s" % "、".join(map(str, r["dup"])))
        if r["out_of_order"]:
            L.append("- ⚠ **序号非递增**（疑似页序颠倒／重排）：%s" % "、".join(map(str, r["out_of_order"])))

        if not r["blank"] and not r["short"]:
            L.append("- 本卷未检出空白/极短页（不等于每页都完整，仍按抽样回原图核）。")
        else:
            L += ["", "| 页 | 类型 | 字数 | OCR原文预览 | 处置 |",
                  "|---|---|---|---|---|"]
            for p in sorted(r["blank"], key=lambda x: x["no"]):
                L.append("| %s·PDF第%d页 | 空白/自标空白 | %d | %s | **须回原图核** |" % (
                    r["label"], p["no"], p["chars"], p["preview"] or "（空）"))
            for p in sorted(r["short"], key=lambda x: x["no"]):
                L.append("| %s·PDF第%d页 | 极短(<%d字) | %d | %s | **须回原图核** |" % (
                    r["label"], p["no"], r["threshold"], p["chars"], p["preview"]))
            L += ["", "> 分隔页（「材料」「件」等竖排单字）与真空白页机器不区分，统一列出；逐页看图后在本表标注「已核·分隔页／已核·空白／已核·有内容待补 OCR」。"]

        L += ["", "---", ""]

    L += [
        "## 与其余底稿的衔接",
        "",
        "- 本表是第4步「反向抽查」的**可执行抓手**：M1 按标题穷举会整页漏掉标题不规范的说明/附件/照片页，本表把「机器没读到内容的页」补全。",
        "- 回原图核出的新证据，先回写 `办案记录.md` 主档 §二事实流水，再更新证据目录与报告。",
        "- 页序异常须先修转文字（换全新输出目录避开 pages_txt 缓存），再按「变更重测」全量重跑，不补增量。",
        "",
        "## 边界",
        "",
        "1. 只统计本技能 `全文.md` 的页标记与字数，不打开原始 PDF、不改字、不判证据有无。",
        "2. 阈值是经验值（默认 20 字），不同案子可按校准样本调整；宁可多列不可漏。",
        "3. 页序完整性基于 `=== 第 N 页 ===` 标记；若转文字环节已重排页序，标记会连续但内容仍可能错位——须配合校准样本与页脚页码核。",
    ]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="阅卷SKILL 页级数字化质检 v%s" % VERSION)
    ap.add_argument("vols", nargs="+", help="各卷 全文.md")
    ap.add_argument("-o", "--outdir", required=True)
    ap.add_argument("--threshold", type=int, default=20, help="极短页字数阈值（默认20）")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    results = [scan_volume(p, args.threshold) for p in args.vols]

    out = os.path.join(args.outdir, "10_页级质检.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(render(results))
    print("生成：%s" % out)
    for r in results:
        print("  %s: %d页, 空白%d, 极短%d, 缺号%d, 重号%d, 乱序%d" % (
            r["label"], r["total"], len(r["blank"]), len(r["short"]),
            len(r["missing"]), len(r["dup"]), len(r["out_of_order"])))


if __name__ == "__main__":
    main()
