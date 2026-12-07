#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
阅卷工具：PDF 卷宗 -> 逐页索引的全文 Markdown

用法：
    python juanyi.py "D:/案件名/起诉卷.pdf"                  # 默认输出到 PDF 同级 _阅卷/起诉卷/
    python juanyi.py "D:/案件名/证据卷.pdf" -o "D:/案件名/_阅卷/zj"
    python juanyi.py "D:/案件名/证据卷.pdf" --force-ocr        # 强制走 OCR
    python juanyi.py "D:/案件名/起诉卷.pdf" --pages 1-20       # 只处理指定页

行为：
    1. 先探测文字层。若判定为电子卷（可直接复制文字），秒级提取，不跑 OCR。
    2. 若为扫描件（拍照/影印），渲染成 PNG 后调用 Windows OCR 引擎（中文）。
    3. 产出 outdir/全文.md，每页带 "=== 第 N 页 ===" 标记，便于按页引用。
    4. 断点续跑：已存在的 OCR 结果会跳过。
"""
import argparse
import os
import re
import subprocess
import sys
import unicodedata
from collections import Counter

try:
    import pymupdf
except ImportError:
    sys.exit("缺少 PyMuPDF。请用 WorkBuddy 内置 Python："
             "<python可执行文件路径>")

HERE = os.path.dirname(os.path.abspath(__file__))
OCR_PS1 = os.path.join(HERE, "ocr.ps1")

PAGE_MARK = "\n\n=== 第 {n} 页{tag} ===\n\n"


def parse_pages(spec, total):
    """'1-20,25,30-' -> [0..19, 24, 29..]  （返回 0 基下标）"""
    if not spec:
        return list(range(total))
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            s = int(a) if a else 1
            e = int(b) if b else total
            out.extend(range(s - 1, min(e, total)))
        else:
            out.append(int(part) - 1)
    return sorted(set(i for i in out if 0 <= i < total))


def clean(s):
    """统一全角/康熙部首等异形字符，合并被空格打散的纯数字串与中文字符"""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u3000", " ").replace("\ufeff", "")
    # "1 3 0 2 0 3" -> "130203"
    s = re.sub(r"\b(?:\d ){3,}\d\b", lambda m: m.group(0).replace(" ", ""), s)
    # "0 6 - 1 - 7 0 2" -> "06-1-702"；"2026 - 8 - 1 8" -> "2026-8-18"
    s = re.sub(r"(?<=\d) +(?=[\d-])|(?<=-) +(?=\d)", "", s)
    # "1981 年0 8 月2 5 日" -> "1981年08月25日"
    s = re.sub(r"(?<=[\u4e00-\u9fff]) +(?=\d)|(?<=\d) +(?=[\u4e00-\u9fff])", "", s)
    # OCR 常把中文逐字分开："刑 事 侦 查 卷 宗" -> "刑事侦查卷宗"
    s = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", s)
    return s


def drop_watermark(pages_text, ref=None):
    """剔除跨页高频重复行（阅卷水印/页眉），返回 (清洗后, 被剔除的行)

    ref: 用于统计的参考页集合。局部处理时传入全卷样本，避免因样本太少识别不出水印。
    """
    src = ref if ref else pages_text
    total = len(src)
    cnt = Counter()
    for n, t in src.items():
        for l in set(x.strip() for x in t.splitlines() if x.strip()):
            cnt[l] += 1
    thresh = max(3, int(total * 0.5))
    bad = {l for l, c in cnt.items() if c >= thresh and len(l) <= 30}
    out = {}
    for n, t in pages_text.items():
        ls = [l.strip() for l in t.splitlines() if l.strip()]
        out[n] = "\n".join(l for l in ls if l not in bad)
    return out, bad


def best_embedded_image(doc, page):
    """页面内嵌的最大一张原图（拍照件即原始分辨率，远优于重新渲染）"""
    best = None
    for img in page.get_images(full=True):
        xref = img[0]
        try:
            info = doc.extract_image(xref)
        except Exception:
            continue
        w, h = info.get("width", 0), info.get("height", 0)
        if w * h < 200000:          # 图标、印章等小图跳过
            continue
        if best is None or w * h > best[0]:
            best = (w * h, info)
    return best


def render_pages(doc, idxs, pagedir, dpi, total):
    """优先抽原图，抽不到再按 dpi 渲染；返回 [(页码, 路径)]"""
    os.makedirs(pagedir, exist_ok=True)
    out = []
    n_img = n_render = 0
    for k, i in enumerate(idxs, 1):
        page = doc[i]
        # 已有结果则跳过
        existing = [f for f in os.listdir(pagedir) if f.startswith("P%04d." % (i + 1))]
        if existing:
            out.append((i + 1, os.path.join(pagedir, existing[0])))
            continue
        best = best_embedded_image(doc, page)
        if best:
            info = best[1]
            ext = info.get("ext", "png")
            ext = "jpg" if ext in ("jpeg", "jpg") else ext
            p = os.path.join(pagedir, "P%04d.%s" % (i + 1, ext))
            with open(p, "wb") as f:
                f.write(info["image"])
            n_img += 1
        else:
            p = os.path.join(pagedir, "P%04d.png" % (i + 1))
            page.get_pixmap(dpi=dpi).save(p)
            n_render += 1
        out.append((i + 1, p))
        if k % 20 == 0 or k == len(idxs):
            print("  出图 %d/%d" % (k, len(idxs)), flush=True)
    if n_img or n_render:
        print("  原图 %d 页，渲染 %d 页" % (n_img, n_render))
    return out


def run_ocr(pagedir, textdir, only=None):
    """调用 Windows OCR，按页产出 txt；only 为限定页的 BaseName 列表"""
    os.makedirs(textdir, exist_ok=True)
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", OCR_PS1, "-InDir", pagedir, "-OutDir", textdir]
    if only:
        cmd += ["-Only", ",".join(only)]
    print("  调用 Windows OCR 引擎（中文）…", flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [l for l in (r.stdout or "").strip().splitlines() if l.strip()][-3:]
    for l in tail:
        print("  " + l)
    if r.returncode != 0:
        print("  [警告] OCR 进程返回 %s" % r.returncode)
        if r.stderr:
            print("  " + r.stderr.strip()[:500])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", help="PDF 文件路径")
    ap.add_argument("-o", "--outdir", default=None, help="输出目录，默认 <PDF目录>/_阅卷/<PDF名>")
    ap.add_argument("--dpi", type=int, default=200, help="渲染 DPI，默认 200")
    ap.add_argument("--pages", default=None, help="页码范围，如 1-20,25")
    ap.add_argument("--force-ocr", action="store_true", help="无视文字层，强制 OCR")
    ap.add_argument("--force-text", action="store_true", help="强制按电子卷提取文字")
    ap.add_argument("--images", action="store_true",
                    help="导出全部页原图（默认不导出，只为 OCR 页出图，省空间）")
    args = ap.parse_args()

    pdf = os.path.abspath(args.pdf)
    if not os.path.exists(pdf):
        sys.exit("文件不存在：%s" % pdf)

    # 传目录：处理该目录下全部 PDF（一个案件多本卷时省事）
    if os.path.isdir(pdf):
        pdfs = [os.path.join(pdf, n) for n in sorted(os.listdir(pdf))
                if n.lower().endswith(".pdf")]
        if not pdfs:
            sys.exit("该目录下没有 PDF：%s" % pdf)
        print("目录内共 %d 个 PDF，逐一处理\n" % len(pdfs))
        rc = 0
        for p in pdfs:
            cmd = [sys.executable, os.path.abspath(__file__), p, "--dpi", str(args.dpi)]
            for flag, on in (("--force-ocr", args.force_ocr), ("--force-text", args.force_text),
                             ("--images", args.images)):
                if on:
                    cmd.append(flag)
            if args.pages:
                cmd += ["--pages", args.pages]
            print("=" * 62)
            r = subprocess.run(cmd)
            rc = rc or r.returncode
        sys.exit(rc)

    stem = os.path.splitext(os.path.basename(pdf))[0]
    if args.outdir:
        outdir = os.path.abspath(args.outdir)
    else:
        outdir = os.path.join(os.path.dirname(pdf), "_阅卷", stem)
    os.makedirs(outdir, exist_ok=True)

    doc = pymupdf.open(pdf)
    total = doc.page_count
    idxs = parse_pages(args.pages, total)
    print("《%s》共 %d 页，本次处理 %d 页" % (stem, total, len(idxs)))

    # ---- 1) 先把各页文字层抽出来（几乎零成本，先试） ----
    text_pages = {}
    if not args.force_ocr:
        for i in idxs:
            text_pages[i + 1] = clean(doc[i].get_text("text")).strip()
        # 局部处理时借全卷样本统计水印，否则样本太少认不出来
        ref = None
        if len(idxs) < 10 and total > len(idxs):
            ref = {i + 1: clean(doc[i].get_text("text")).strip() for i in range(total)}
            ref = {k: v for k, v in ref.items() if v}
        text_pages, bad = drop_watermark(text_pages, ref)
        if bad:
            print("  剔除跨页重复行 %d 种（阅卷水印/页眉），如：%s"
                  % (len(bad), "；".join(sorted(bad, key=len, reverse=True)[:3])))
    else:
        text_pages = {i + 1: "" for i in idxs}

    # ---- 2) 逐页判断：文字够用就留，不够的交给 OCR ----
    pages_text = {}
    need = []
    for n in sorted(text_pages):
        if len(re.sub(r"\s+", "", text_pages[n])) >= 30 or args.force_text:
            pages_text[n] = text_pages[n]
        else:
            need.append(n - 1)

    if pages_text:
        print("→ 文字层直接可用 %d 页（不跑 OCR）" % len(pages_text))
    pagedir = os.path.join(outdir, "pages")
    textdir = os.path.join(outdir, "pages_txt")
    # 默认不出图：全文只有百余 KB，便于携带；需要核对某页时用 --images 或 --pages N --images
    if args.images:
        render_pages(doc, idxs, pagedir, args.dpi, total)
    if need:
        print("→ 文字层不足 %d 页，转 OCR：%s%s"
              % (len(need), ",".join(str(x + 1) for x in need[:15]),
                 " …" if len(need) > 15 else ""))
        if not args.images:
            render_pages(doc, need, pagedir, args.dpi, total)
        run_ocr(pagedir, textdir, only=["P%04d" % (i + 1) for i in need])
        ocr_txt = {}
        for i in need:
            p = os.path.join(textdir, "P%04d.txt" % (i + 1))
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    ocr_txt[i + 1] = clean(f.read()).strip()
            else:
                ocr_txt[i + 1] = ""
        ocr_txt, bad2 = drop_watermark(ocr_txt)
        if bad2:
            print("  剔除 OCR 页重复行 %d 种（水印/页眉）" % len(bad2))
        pages_text.update(ocr_txt)

    mode = "文字层" if not need else ("OCR" if not text_pages or args.force_ocr else "文字层+OCR 混合")

    doc.close()

    md_name = "全文.md"
    if args.pages:      # 只处理部分页时不覆盖整卷全文
        md_name = "全文_%s.md" % args.pages.replace(",", "_").replace("-", "~")
    md_path = os.path.join(outdir, md_name)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("# %s\n\n" % stem)
        f.write("> 共 %d 页；提取方式：%s\n" % (total, mode))
        if need:
            f.write("> 标注 [OCR] 的页为图像识别，引用前须核对原页图像（pages/ 目录）。\n")
        for n in sorted(pages_text):
            f.write(PAGE_MARK.format(n=n, tag=" [OCR]" if (n - 1) in need else ""))
            f.write(pages_text[n] or "（本页无可识别文字）")
            f.write("\n")

    empty = [n for n, v in pages_text.items() if not v.strip()]
    print("\n完成：%s" % md_path)
    print("总字数约 %d 字" % sum(len(v) for v in pages_text.values()))
    if empty:
        print("空白页 %d 页：%s" % (len(empty), ",".join(map(str, empty[:30]))))
    if args.images or need:
        print("原页图像：%s" % pagedir)


if __name__ == "__main__":
    main()
