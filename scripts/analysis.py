#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
阅卷中枢分析：从 juanyi.py 产出的带页标记全文.md 生成阅卷底稿。

  M1 证据目录草稿   —— 识别文书标题，按卷页排列
  M2 人名/时间/数字索引 —— 称谓句式 + 日期正则 + 证号金额案号，全部标 [待核]
  M3 多次笔录并排比对 —— 按人聚合笔录，抽要素与关键句，标文字差异
  M4 疑点异常自动标记 —— 时间倒挂/深夜/超长、OCR时间残缺、未成年人监护人在场、
                          同人关键数字不一、签名要素空白；只提示不定性
  M5 印证细节碰撞与陈述比对 —— 独特细节跨笔录碰撞、多笔录措辞相似度、同人陈述增量；不定性
  M6 办案流程时间轴 —— 报案/立案/抓获/刑拘/逮捕等节点排轴、算间隔、标倒挂超长
  M7 排非五要素线索表与补强矩阵骨架 —— 人员时间地点机器填、方式内容留人；禁止按份数判孤证
  M8 被告人供述单独摘录 —— 只摘「我的被告人」本人笔录问答原文，按时间排、挂卷页；当事人可 --client 指定
  M10 起诉文书精读 —— 兼容起诉意见书(公安)/起诉书(检察)，拆指控事实、证据情况、定性法律依据、
                       处理意见与指控↔证据对照骨架；不判指控成立、不判罪名对错、法条待核

用法：
  python analysis.py all <全文1.md> [<全文2.md> ...] -o <输出目录>
  python analysis.py m1|m2|m3|m4|m5|m6|m7|m10 <全文.md> -o <输出目录>
  python analysis.py m8 <全文.md> [<全文2.md> ...] -o <输出目录> [--client 姓名]

约定：
  - 输入 md 的父目录名作为卷标识（建议 juanyi.py 用 -o 指定为卷名，如"起诉卷"）。
  - 全程标准库，无外部依赖，无网络。机器只定位与标记，判断归律师。
  - 所有数字/证号 [待核]，卷内手写页码不读，留空人工建表。
"""
import argparse
import datetime as _dt
import os
import re
import sys

VERSION = "1.8.3"
from collections import OrderedDict, defaultdict

PAGE_RE = re.compile(r"^===\s*第\s*(\d+)\s*页\s*(\[OCR\])?\s*===\s*$")
DATE_RE = re.compile(r"20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}")
TIME_RE = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}(?:\s*[:：]\s*\d{2})?")
ID_RE = re.compile(r"\b\d{15,18}[0-9Xx]\b")
MONEY_RE = re.compile(r"\d[\d,，]*(?:\.\d+)?\s*(?:万元|元|万)")
CASE_RE = re.compile(r"[〔（(]\s*20\d{2}\s*[〕）)]\s*[\u4e00-\u9fa5A-Za-z0-9]{1,20}\s*号")

# (正则, 规范化文书类型)
DOC_TYPES = [
    (r"起诉意见书", "起诉意见书"),
    (r"认罪认罚具结书", "认罪认罚具结书"),
    (r"量刑建议书", "量刑建议书"),
    (r"批准逮捕决定书", "批准逮捕决定书"),
    (r"逮捕决定书", "逮捕决定书"),
    (r"(?:拘留|逮捕)证", "强制措施凭证"),
    (r"立案决定书", "立案决定书"),
    (r"受案登记表", "受案登记表"),
    (r"权利义务告知书", "权利义务告知书"),
    (r"讯问(?:犯罪嫌疑人|犯罪嫌疑人)?笔录", "讯问笔录"),
    (r"询问(?:证人|被害人)?笔录", "询问笔录"),
    (r"辨认笔录", "辨认笔录"),
    (r"(?:勘验|检查)笔录", "勘验检查笔录"),
    (r"搜查笔录", "搜查笔录"),
    (r"扣押(?:笔录|清单)", "扣押文书"),
    (r"提取笔录", "提取笔录"),
    (r"(?:法医学)?(?:人体损伤程度)?鉴定(?:意见书|书)", "鉴定意见"),
    (r"司法鉴定意见书", "司法鉴定意见"),
    (r"(?:到案|抓获)经过", "到案经过"),
    (r"(?:户籍|常住人口)证明", "户籍材料"),
    (r"前科材料|刑事判决书", "前科材料"),
    (r"被害人陈述", "被害人陈述"),
    (r"证人证言", "证人证言"),
    (r"情况说明", "情况说明"),
]
DOC_RULES = [(re.compile(p), n) for p, n in DOC_TYPES]

# 人名要收紧：称谓后必须紧跟 2-4 字姓名，且排除把字段名/普通词误当人名
NOT_NAME = {
    "姓名", "或其家属", "立案时间", "证言", "證言", "涉嫌丑", "家属", "本人",
    "不详", "无名", "上述", "犯罪", "违法", "嫌疑", "代表", "相关", "情况",
    "报案", "陈述", "供述", "笔录", "身份", "住址", "单位", "电话",
}
ROLE_RE = re.compile(
    r"(?:犯罪嫌疑人|被告人|被讯问人|被询问人|报案人|被害人|证人|当事人|违法嫌疑人)"
    r"[：:\s]{0,3}([\u4e00-\u9fa5]{2,4})(?=[\s，,。、；;）)]|$)"
)
NAME_FIELD_RE = re.compile(r"姓名[：:\s]{0,3}([\u4e00-\u9fa5]{2,4})(?=[\s，,。、；;）)]|$)")


def valid_name(n):
    return n not in NOT_NAME and not any(x in n for x in ("时间", "情况", "证言", "家属"))


def norm_text(t):
    """合并 OCR 造成的断行：中文之间、数字与年月日之间的空白"""
    t = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[\u4e00-\u9fa5])", "", t)
    t = re.sub(r"(\d)\s+(?=[年月日])", r"\1", t)
    t = re.sub(r"(?<=年)\s+(?=\d)", "", t)
    t = re.sub(r"(?<=月)\s+(?=\d)", "", t)
    return t

# 笔录动作词（用于抽关键句，只标文字，不判性质）
ACTION_WORDS = [
    "打", "推", "搡", "踹", "踢", "拳", "脚", "按住", "摁倒", "摔", "拽", "拉扯",
    "掐", "咬", "抓", "砸", "拿", "抢", "捅", "砍", "威胁", "骂", "倒地",
    "流血", "受伤", "缝针", "骨折", "头部", "脸部", "胸口", "腹部",
]


def load_volume(path):
    """返回 {'label': 卷标识, 'pages': [(页号, 是否OCR, 文本), ...]}"""
    label = os.path.basename(os.path.dirname(os.path.abspath(path))) or "卷"
    pages = []
    cur = None
    buf = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = PAGE_RE.match(line.rstrip("\n"))
            if m:
                if cur is not None:
                    pages.append((cur[0], cur[1], "\n".join(buf).strip()))
                cur = (int(m.group(1)), bool(m.group(2)))
                buf = []
            elif cur is not None:
                buf.append(line.rstrip("\n"))
    if cur is not None:
        pages.append((cur[0], cur[1], "\n".join(buf).strip()))
    return {"label": label, "pages": pages, "path": path}


def all_text(vol):
    return "\n".join(t for _, _, t in vol["pages"])


def cite(vol, page):
    return "%s·PDF第%d页" % (vol["label"], page)


def first_date(text):
    m = DATE_RE.search(text)
    return m.group(0).strip() if m else ""


def roles_in(text):
    out = []
    for m in ROLE_RE.finditer(text):
        n = m.group(1)
        if valid_name(n) and n not in out:
            out.append(n)
    for m in NAME_FIELD_RE.finditer(text):
        n = m.group(1)
        if valid_name(n) and n not in out:
            out.append(n)
    return out


# ---------------- M1 证据目录 ----------------

def m1(vols):
    lines = [
        "# M1 证据目录草稿", "",
        "> 机器按文书标题识别生成，**仅供核对，不得直接引用**。卷内手写页码未识别，留空人工建表（page_map.json）。",
        "> 每条出处均为 PDF 页码；关键数字、证号、日期须回原图逐字核。", "",
        "| 序号 | 文书类型 | 出处 | 卷内页 | 涉及人 | 形成时间 | 备注 |",
        "|---|---|---|---|---|---|---|",
    ]
    idx = 0
    for vol in vols:
        for pno, is_ocr, text in vol["pages"]:
            for raw in text.splitlines():
                s = raw.strip()
                if not s or len(s) > 22:
                    continue
                hit = None
                for rx, name in DOC_RULES:
                    if rx.search(s):
                        hit = name
                        break
                if not hit:
                    continue
                idx += 1
                people = "、".join(roles_in(norm_text(text))[:4])
                date = first_date(norm_text(text))
                note = "OCR页" if is_ocr else "文字层"
                if hit in ("讯问笔录", "询问笔录"):
                    note += "；第几次见正文"
                lines.append("| %d | %s | %s |  | %s | %s | %s |" % (
                    idx, hit, cite(vol, pno), people, date, note))
    lines += ["", "共识别 %d 条标题。重复性标题（如每页页眉）请人工剔除。" % idx]
    return "\n".join(lines)


# ---------------- M2 索引 ----------------

def m2(vols):
    people = defaultdict(list)
    times = defaultdict(list)
    nums = defaultdict(list)

    for vol in vols:
        for pno, _, raw in vol["pages"]:
            text = norm_text(raw)
            c = cite(vol, pno)
            for n in roles_in(text):
                if c not in people[n]:
                    people[n].append(c)
            for m in DATE_RE.finditer(text):
                v = m.group(0).strip()
                ctx = text[max(0, m.start() - 12):m.end() + 12].replace("\n", " ")
                times.setdefault(v, []).append((c, ctx))
            for label, rx in (("身份证/证号", ID_RE), ("金额", MONEY_RE), ("案号文号", CASE_RE)):
                for m in rx.finditer(text):
                    nums[label].append((m.group(0).strip(), c))
    # 证号去重：同一串在不同页断行长短不一，按出现次数保留最完整的写法供核
    dedup = {}
    for v, c in nums["身份证/证号"]:
        key = v[:15]
        if key not in dedup or len(v) > len(dedup[key][0]):
            dedup[key] = (v, c)
    nums["身份证/证号"] = list(dedup.values())

    out = ["# M2 人名·时间·数字索引", "",
           "> **所有证号、金额、案号、日期均标 [待核]**，机器 OCR 会认错（实测'A123号'→'B123号'），引用前必须回原扫描图逐字核。",
           "> 人名按称谓句式抽取，可能漏（无称谓的提及）或误（同名），仅供定位。", ""]

    out += ["## 人名索引", "", "| 姓名 | 出现出处（PDF页） |", "|---|---|"]
    for n in sorted(people, key=lambda x: (-len(people[x]), x)):
        out.append("| %s | %s |" % (n, "、".join(people[n][:20]) + (" …" if len(people[n]) > 20 else "")))

    out += ["", "## 时间索引", "", "| 日期 [待核] | 出处 | 上下文 |", "|---|---|---|"]
    for d in sorted(times):
        locs = times[d]
        out.append("| %s | %s | %s |" % (
            d, "、".join(sorted(set(c for c, _ in locs))[:8]),
            locs[0][1][:60].replace("|", "/")))

    out += ["", "## 数字索引（全部待核）", ""]
    for label in ("身份证/证号", "金额", "案号文号"):
        out += ["### %s" % label, "", "| 值 [待核] | 出处 |", "|---|---|"]
        for v, c in nums.get(label, []):
            out.append("| %s | %s |" % (v, c))
        if not nums.get(label):
            out.append("| （未抽取到） | |")
        out.append("")
    return "\n".join(out)


# ---------------- M3 笔录比对 ----------------

def split_statements(vol):
    """按文书标题切块，返回 [(类型, 页, 文本)]"""
    blocks = []
    cur_type = None
    cur_page = None
    buf = []
    for pno, _, text in vol["pages"]:
        for raw in text.splitlines():
            s = raw.strip()
            hit = None
            if 0 < len(s) <= 22:
                for rx, name in DOC_RULES:
                    if rx.search(s):
                        hit = name
                        break
            if hit:
                if cur_type is not None:
                    blocks.append((cur_type, cur_page, "\n".join(buf).strip()))
                cur_type, cur_page, buf = hit, pno, [s]
            elif cur_type is not None:
                buf.append(s)
    if cur_type is not None:
        blocks.append((cur_type, cur_page, "\n".join(buf).strip()))
    return [b for b in blocks if b[0] in ("讯问笔录", "询问笔录")]


def statement_owner(text):
    """抽笔录的被讯问人。笔录头部写法多样，专门用宽松规则 + 兜底。"""
    head = text[:600]
    # 被讯问人/被询问人 后跟姓名，后面可能是"性别/年龄"等中文字或冒号/签名括注
    pats = [
        r"被(?:讯问|询问)人\s*(?:\([^)]{0,8}\)\s*)?[:：]?\s*([\u4e00-\u9fa5]{2,4}?)\s*(?=性别|年龄|性别|出生|民族|身份证件|[:：\s]|$)",
        r"(?:犯罪嫌疑人|被告人)姓名\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})",
        r"我\s*叫\s*([\u4e00-\u9fa5]{2,4})",
    ]
    for p in pats:
        for m in re.finditer(p, head):
            n = m.group(1).strip()
            if valid_name(n) and n not in ("签名", "性别", "年龄", "出生日期", "民族"):
                return n
    return "（未识别被讯问人）"


def key_sentences(text):
    sents = re.split(r"[。！？!?；;\n]", text)
    out = []
    for s in sents:
        s = s.strip()
        if 4 <= len(s) <= 120 and any(w in s for w in ACTION_WORDS):
            if s not in out:
                out.append(s)
    return out


def m3(vols):
    groups = defaultdict(list)
    for vol in vols:
        for dtype, pno, text in split_statements(vol):
            who = statement_owner(text)
            tm = DATE_RE.search(text)
            when = tm.group(0).strip() if tm else "（未识别时间）"
            nth = re.search(r"第\s*[一二三四五六七八九十\d]+\s*次", text)
            nth = nth.group(0).strip() if nth else ""
            keys = key_sentences(text)
            words = sorted({w for w in ACTION_WORDS if w in text})
            groups[who].append({
                "cite": cite(vol, pno), "type": dtype, "when": when,
                "nth": nth, "keys": keys, "words": words, "vol": vol["label"],
            })

    out = ["# M3 多次笔录并排比对", "",
           "> 机器按人聚合笔录、**只标文字差异，不判实质矛盾**。是否构成翻供/矛盾/补强，由律师结合原卷判断。",
           "> 摘录为 OCR 文本，可能错字漏字；引用原话必须回原页核。", ""]

    if not groups:
        out += ["（未识别到讯问/询问笔录块。可能文书标题不在独立行，或该卷无笔录。）"]
        return "\n".join(out)

    for who, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        out += ["## %s（%d 份笔录）" % (who, len(items)), ""]
        for i, it in enumerate(items, 1):
            out += ["### %d. %s　%s　%s　%s" % (
                i, it["nth"], it["when"], it["cite"], it["type"]), ""]
            if it["keys"]:
                for k in it["keys"][:25]:
                    out.append("- %s" % k)
            else:
                out.append("- （未抽到含动作词的关键句，需人工看原页）")
            out.append("")
        # 用语差异提示：各份动作词集合的差集
        if len(items) >= 2:
            out += ["**用语差异提示（机器标，需核）**", ""]
            for i, it in enumerate(items):
                others = set()
                for j, ot in enumerate(items):
                    if i != j:
                        others |= set(ot["words"])
                diff = [w for w in it["words"] if w not in others]
                if diff:
                    out.append("- 第%d份（%s）独有词：%s" % (i + 1, it["cite"], "、".join(diff)))
            out.append("")
    return "\n".join(out)


# ---------------- M4 疑点异常自动标记 ----------------

# 讯问起止时间：时间2025年11月14日14时37分至2025年11月14日15时30分
TIME_SPAN_RE = re.compile(
    r"时间\s*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{1,2})\s*时\s*(\d{1,2})\s*分"
    r"\s*至\s*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{1,2})\s*时\s*(\d{1,2})\s*分"
)
# 时间行残缺特征：含 ? ？ 或在"时分"位置出现非数字汉字
BROKEN_TIME_RE = re.compile(r"时问|时间\s*[?？]|时\s*[?？]|[\u4e00-\u9fa5]\s*时分|时\s*[\u4e00-\u9fa5]{1,2}\s*分")
MINOR_RE = re.compile(r"未成年人|未成年犯罪嫌疑人|不满(?:十六|18|十八)周岁|未满十八")
GUARDIAN_RE = re.compile(r"监护人.{0,12}(?:在场|未到|不在|到场)|法定代理人.{0,8}到场|社区工作人员.{0,8}在场|父母.{0,8}(?:未到|不在)")


def _clip(s, n=70):
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n]


def m4(vols):
    findings = []   # (类别, 出处, 原文片段, 建议动作)

    # 收集所有页文本（归一后）
    pages = []
    for vol in vols:
        for pno, _, raw in vol["pages"]:
            pages.append((vol, pno, norm_text(raw)))

    # 规则1-3：时间区间
    for vol, pno, text in pages:
        for m in TIME_SPAN_RE.finditer(text):
            y1, mo1, d1, h1, mi1, y2, mo2, d2, h2, mi2 = map(int, m.groups())
            try:
                t1 = _dt.datetime(y1, mo1, d1, h1, mi1)
                t2 = _dt.datetime(y2, mo2, d2, h2, mi2)
            except ValueError:
                findings.append(("时间日期异常", cite(vol, pno), _clip(m.group(0)),
                                 "回原图核日期数字（OCR 可能认错月份/日期）"))
                continue
            span = (t2 - t1).total_seconds() / 60
            if span < 0:
                findings.append(("时间倒挂（结束早于开始）", cite(vol, pno), _clip(m.group(0)),
                                 "重点核：讯问起止时间是否笔录错误或事后补记"))
            elif span > 360:
                findings.append(("讯问超长（超过6小时）", cite(vol, pno), _clip(m.group(0)),
                                 "核是否连续讯问、有无休息，关联疲劳审讯审查"))
            elif h1 >= 22 or h1 < 6:
                findings.append(("深夜讯问（22:00–06:00 开始）", cite(vol, pno), _clip(m.group(0)),
                                 "核讯问必要性、同步录音录像、有无疲劳审讯"))
        # 规则3：时间残缺（只取含"时间/时问"的行，避免正文误报）
        for line in text.splitlines():
            if ("时间" in line or "时问" in line) and ("至" in line) and BROKEN_TIME_RE.search(line):
                if not TIME_SPAN_RE.search(line):
                    findings.append(("起止时间 OCR 残缺/无法识别", cite(vol, pno), _clip(line),
                                     "必须回原图逐字核起止时间，不得凭 OCR 填写"))

    # 规则4：未成年人程序要素
    for vol, pno, text in pages:
        if not MINOR_RE.search(text):
            continue
        # 只关心询问/讯问类页（有问答），避免权利告知书页刷屏
        if "问 :" not in text and "问:" not in text:
            continue
        g = GUARDIAN_RE.search(text)
        frag = g.group(0) if g else "（未见监护人在场/社区工作人员表述）"
        findings.append(("未成年人询问——监护人在场情况", cite(vol, pno), _clip(frag),
                         "核监护人/合适成年人是否全程在场、身份与笔录记载是否一致"))

    # 规则5：同一人关键数字前后不一
    # 出生日期只认明确的"出生日期/生于"字段，不能拿全页日期（会把询问日期当生日，误报刷屏）
    BIRTH_FIELD_RE = re.compile(r"(?:出生日期|生于|出生)\s*[:：]?\s*(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)")
    birth = defaultdict(list)
    idno = defaultdict(list)
    for vol, pno, text in pages:
        who = statement_owner(text) if ("问 :" in text or "问:" in text) else None
        if not who or who.startswith("（"):
            rl = roles_in(text)
            who = rl[0] if rl else None
        if not who:
            continue
        for d in BIRTH_FIELD_RE.findall(text):
            birth[who].append((norm_text(d), cite(vol, pno)))
        # 身份证号按页归属：只在该页确属某人笔录时才计入，避免程序文书串号
        for i in ID_RE.findall(text):
            idno[who].append((i, cite(vol, pno)))

    for who, vals in birth.items():
        uniq = {}
        for v, c in vals:
            uniq.setdefault(v, c)
        # 只报"出生年份不同"的，同年不同日多为 OCR 噪声，单列低优先
        years = {}
        for v, c in uniq.items():
            y = re.search(r"(19\d{2}|20\d{2})", v)
            if y:
                years.setdefault(y.group(1), (v, c))
        if len(years) > 1:
            for y, (v, c) in years.items():
                findings.append(("同一人出生年份记载不一", c, "%s：%s" % (who, v),
                                 "核身份材料，确认是否同一人 / OCR 误识"))
    for who, vals in idno.items():
        # 按前 15 位归一：17/18 位长短不一多为 OCR 断行，不算真差异
        groups = defaultdict(list)
        for v, c in vals:
            groups[v[:15]].append((v, c))
        if len(groups) > 1:
            for prefix, vs in groups.items():
                v, c = vs[0]
                findings.append(("同一人身份证号记载不一（前15位不同）", c,
                                 "%s：%s（另见%s处）" % (who, v, len(vs)),
                                 "重点核：前15位不同可能是真错号，逐字回原图核"))

    # 规则6b：同一人同一天在不同地点受讯（排非"两地笔录"线索）
    PLACE_RE = re.compile(r"地点\s*[:：]?\s*([^\n，。；,;]{2,40})")
    PLACE_STOP_RE = re.compile(r"(被讯问人|被询问人|讯问人|询问人|工作单位|记录人|性别|年龄|出生日期)")
    day_places = defaultdict(list)   # (人, 日期) -> [(地点, 出处, 起止)]
    for vol in vols:
        for dtype, pno, text in split_statements(vol):
            who = statement_owner(text)
            if who.startswith("（"):
                continue
            head = norm_text(text[:500])
            # 讯问日期优先取"时间YYYY年..."起止行，其次取第一个日期；出生日期字段的不算
            tm = TIME_SPAN_RE.search(head)
            if tm:
                day = "%d年%d月%d日" % tuple(map(int, tm.group(1, 2, 3)))
            else:
                cand = [d for d in DATE_RE.findall(head)
                        if not re.search(r"出生", head[max(0, head.find(d) - 6):head.find(d)])]
                if not cand:
                    continue
                day = cand[0]
            day = day[:11]
            pm = PLACE_RE.search(head)
            if not pm:
                continue
            place = re.sub(r"\s+", "", pm.group(1))
            stop = PLACE_STOP_RE.search(place)
            if stop:
                place = place[:stop.start()]
            place = place[:24]
            span = _clip(tm.group(0), 60) if tm else ""
            day_places[(who, day)].append((place, cite(vol, pno), span))
    for (who, day), items in day_places.items():
        places = {p for p, _, _ in items}
        if len(places) > 1:
            for place, c, span in items:
                findings.append(("同一人同日多地受讯", c,
                                 "%s %s 地点：%s" % (who, day, place),
                                 "核是否同日两次讯问地点不同、时间是否重叠，关联非法取证审查"))

    # 规则6：讯问人/记录人签名缺失或乱码
    for vol, pno, text in pages:
        for line in text.splitlines():
            if re.search(r"(讯问人|记录人)\s*\(?\s*签名", line):
                tail = re.sub(r"(讯问人|记录人)\s*\(?\s*签名\s*\)?\s*", "", line).strip()
                tail_clean = re.sub(r"[·\.\s,，、—\-一-鿿]", "", tail)
                if len(tail_clean) < 2:
                    findings.append(("签名要素空白/无法识别", cite(vol, pno), _clip(line),
                                     "回原图核是否有签名；空白签名涉及笔录形式真实性"))

    # 输出（按类别分组，去重）
    out = ["# M4 疑点异常自动标记", "",
           "> 规则扫描，**只提示不定性**：「异常」≠「违法」，是否构成程序瑕疵、能否上庭由律师判断。",
           "> 规则误报在所难免，**宁可多标不可漏标**；每条已挂卷+页与建议核查动作。",
           "> 起止时间、证号等 OCR 高错误率字段，标出的差异可能只是识别噪声，回原图核后再用。", ""]
    if not findings:
        out.append("（未发现符合规则的疑点。不代表卷宗无问题，规则只覆盖可文本化的异常。）")
        return "\n".join(out)

    by_cat = defaultdict(list)
    seen = set()
    for cat, c, frag, act in findings:
        key = (cat, c, frag)
        if key in seen:
            continue
        seen.add(key)
        by_cat[cat].append((c, frag, act))

    out += ["## 疑点汇总", "", "| 类别 | 数量 |", "|---|---|"]
    for cat in sorted(by_cat, key=lambda x: -len(by_cat[x])):
        out.append("| %s | %d |" % (cat, len(by_cat[cat])))
    out.append("")

    for cat in sorted(by_cat, key=lambda x: -len(by_cat[x])):
        out += ["## %s（%d）" % (cat, len(by_cat[cat])), "",
                "| 出处 | 原文片段 [待核] | 建议核查动作 |", "|---|---|---|"]
        for c, frag, act in by_cat[cat]:
            frag = frag.replace("|", "/")
            out.append("| %s | %s | %s |" % (c, frag, act))
        out.append("")

    # 覆盖度声明：某些规则依赖 OCR 质量，0 条不等于无问题
    out += ["## 本次规则覆盖度（诚实声明）", "",
            "| 规则 | 状态 | 说明 |", "|---|---|---|"]
    span_ok = sum(1 for _, _, t in pages if TIME_SPAN_RE.search(t))
    out.append("| 时间倒挂/深夜/超长 | %s | 全文可解析起止时间行 %d 处；解析不到则无法判断 |" % (
        "有效" if span_ok else "受限", span_ok))
    n_dayplace = sum(len(v) for v in day_places.values())
    out.append("| 同人同日多地受讯 | %s | 可判日期的笔录块 %d 处；不足2处同日则不触发，OCR 毁损时会漏 |" % (
        "有效" if n_dayplace >= 2 else "受限——可读笔录块不足，需人工核对地点", n_dayplace))
    out.append("| 未成年人监护人在场 | 有效 | 关键词扫描，命中即列，需人工看是否全程在场 |")
    out.append("")
    return "\n".join(out)


# ---------------- M5 印证细节碰撞与陈述比对 ----------------

# 通用刑案细节词（动作/部位/常见物），非就案论案；从文本统计出现份数后出对照
DETAIL_WORDS = [
    "左眼", "右眼", "眼睛", "头部", "脸部", "鼻子", "嘴", "胸口", "腹部", "后背",
    "脖子", "胳膊", "手", "脚", "腿", "倒地", "流血", "骨折", "缝针", "受伤",
    "拳", "脚踹", "踹", "踢", "推", "搡", "拽", "拉扯", "按住", "摁倒", "摔",
    "掐", "咬", "抓", "砸", "拿", "抢", "捅", "砍", "辱骂", "骂", "威胁",
    "手机", "刀", "棍", "酒瓶", "凳子", "衣服", "羽绒服", "监控", "录像",
]
# 高频套话/常识表述，碰撞时剔除——"都说晚上/在现场"不构成印证
COMMON_PHRASES = {
    "我不知道", "我记不清", "记不清楚", "不清楚", "不认识", "不知道",
    "我和朋友", "当时我在", "那个时候", "他告诉我", "我听说的", "具体情况",
    "不是我", "没有动手", "我在场", "在现场", "晚上", "当天", "后来",
}


def m5(vols):
    blocks = []
    for vol in vols:
        for dtype, pno, text in split_statements(vol):
            who = statement_owner(text)
            keys = key_sentences(text)
            if not keys:
                continue
            blocks.append({"who": who, "cite": cite(vol, pno),
                           "type": dtype, "keys": keys, "text": text})
    out = ["# M5 印证细节碰撞与陈述比对", "",
           "> 机器按**独特细节词**把不同笔录的关键句撞在一起，并测多笔录措辞相似度、同人陈述增量。",
           "> **只列对照事实，不判印证是否成立、不判串供、不判翻供**——定性归律师。",
           "> 摘录为 OCR 文本，可能错字漏字；引用原话必须回原页核。", ""]

    if not blocks:
        out += ["（未识别到含关键句的笔录块。）"]
        return "\n".join(out)

    # A. 细节碰撞：某细节词出现在 ≥2 份笔录 → 列出各笔录原句与卷页
    # 只取陈述句（排除"问:"提问——那是讯问人的话，不是被讯问人的陈述）
    def statement_lines(s):
        return [x for x in re.split(r"[。；;\n]", s)
                if x.strip() and not re.match(r"^\s*问\s*[:：]", x)]

    hit = defaultdict(list)
    for b in blocks:
        for kw in DETAIL_WORDS:
            for s in b["keys"]:
                clauses = statement_lines(s)
                if not clauses:
                    continue
                picked = next((x for x in clauses
                               if kw in x and not any(p in x for p in COMMON_PHRASES)), None)
                if picked:
                    hit[kw].append((b["who"], b["cite"], picked.strip()))
                    break
    multi = {k: v for k, v in hit.items() if len(v) >= 2}
    # 常识性/通用动作词单列，避免刷屏掩盖真正的独特细节
    COMMON_DETAILS = {"骂", "手", "拿", "受伤", "拳", "脚", "抓", "推", "摔", "踢", "拽", "拉扯"}
    strong = {k: v for k, v in multi.items() if k not in COMMON_DETAILS}
    weak = {k: v for k, v in multi.items() if k in COMMON_DETAILS}
    out += ["## A. 细节碰撞（同一细节在多份笔录出现）", "",
            "> 这些是「哪两份证据的哪一句对上」的候选；是否构成真实印证，须看细节是否非常识性、能否排除串供。",
            "> 已剔除「问:」提问句（讯问人的话不是被讯问人陈述）。", ""]
    out += ["### A1. 独特细节（身体部位/伤情/具体动作，优先看）", ""]
    if strong:
        for kw in sorted(strong, key=lambda k: -len(strong[k])):
            out += ["### %s（命中 %d 份笔录）" % (kw, len(strong[kw])), ""]
            for who, c, s in strong[kw][:10]:
                out.append("- %s〔%s〕：%s" % (c, who, _clip(s, 80)))
            out.append("")
    else:
        out += ["（无跨笔录共同独特细节命中，需人工看原卷。）", ""]
    out += ["### A2. 通用动作词（常识表述通常不构成印证，仅供定位）", ""]
    for kw in sorted(weak, key=lambda k: -len(weak[k])):
        out.append("- %s：命中 %d 份" % (kw, len(weak[kw])))
    out.append("")

    # B. 模板痕迹：不同人笔录的关键句 2-gram 字符 Jaccard 相似度
    def bigrams(s):
        s = re.sub(r"[^一-龥]", "", s)
        return set(s[i:i + 2] for i in range(len(s) - 1))

    sigs = []
    for b in blocks:
        g = set()
        for s in b["keys"][:20]:
            g |= bigrams(s)
        if g:
            sigs.append((b, g))
    pairs = []
    sent_owners = defaultdict(list)   # 逐字相同句 -> [(who, cite), ...]
    for b in blocks:
        if b["who"].startswith("（"):
            continue
        for x in b["keys"]:
            x = x.strip()
            if len(x) >= 12 and not re.match(r"^\s*问\s*[:：]", x):
                sent_owners[x].append((b["who"], b["cite"]))
    # 同一句出现在 ≥2 名不同被讯问人的笔录里 = 模板痕迹候选
    same_sent = []
    for sent, owners in sent_owners.items():
        who_set = {}
        for w, c in owners:
            who_set.setdefault(w, c)
        if len(who_set) >= 2:
            same_sent.append((sent, sorted(who_set.items(), key=lambda kv: kv[1])))
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            a, ga = sigs[i]
            b, gb = sigs[j]
            if a["who"] == b["who"] or a["who"].startswith("（") or b["who"].startswith("（"):
                continue
            if len(ga) < 8 or len(gb) < 8:
                continue
            sim = len(ga & gb) / float(len(ga | gb))
            if sim >= 0.32:
                pairs.append((sim, a, b))
    out += ["## B. 模板痕迹（不同人笔录措辞高度相似）", "",
            "> 两种判据：①字符 2-gram 相似度 ≥0.32；②存在**逐字相同的陈述句**（≥12字）。",
            "> **只提示复核是否同一模板制作，不判串供**；同一表述也可能源于共同经历。", ""]
    if same_sent:
        out += ["**B1. 逐字相同陈述句（同一句出现在多名被讯问人笔录里）**", ""]
        for sent, owners in sorted(same_sent, key=lambda x: -len(x[1]))[:12]:
            locs = "；".join("%s〔%s〕" % (c, w) for w, c in owners[:8])
            out.append("- 相同句「%s」— 出现于 %d 人：%s" % (
                _clip(sent, 55), len(owners), locs))
        out.append("")
    if pairs:
        out += ["**B2. 措辞相似对（字符级）**", ""]
        for sim, a, b in sorted(pairs, key=lambda x: -x[0])[:15]:
            out.append("- 相似度 %.2f：%s〔%s〕 ↔ %s〔%s〕" % (
                sim, a["cite"], a["who"], b["cite"], b["who"]))
        out.append("")
    if not same_sent and not pairs:
        out += ["（不同人笔录未检出逐字相同句或 ≥0.32 相似对。注意 OCR 错字会掩盖模板痕迹。）", ""]

    # C. 逐次加码：同一人多份笔录，后份相对前份新增的动作/部位词
    groups = defaultdict(list)
    for b in blocks:
        ws = set(w for w in DETAIL_WORDS if w in b["text"])
        dm = DATE_RE.search(b["text"])
        groups[b["who"]].append((dm.group(0) if dm else "", b["cite"], ws))
    out += ["## C. 陈述增量（同一人后份笔录新增了什么细节）", "",
            "> 只列后份相对前份**新增**的细节词；是否「逐次加码」、是否受引导，归律师判断。",
            "> ⚠️ 括号内日期取自笔录首个日期，OCR 下可能是**出生日期**而非讯问日期，须回原页核。", ""]
    any_inc = False
    for who, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(items) < 2 or who.startswith("（"):
            continue
        items = sorted(items, key=lambda x: x[0])
        for k in range(1, len(items)):
            prev = set()
            for p in items[:k]:
                prev |= p[2]
            added = sorted(items[k][2] - prev)
            if added:
                any_inc = True
                out.append("- %s（%s）较前份新增：%s" % (
                    items[k][1], items[k][0] or "时间待核", "、".join(added)))
    if not any_inc:
        out += ["（同人多份笔录未检出明显的细节词增量；OCR 毁损时可能漏。）"]
    out.append("")
    out += ["## 覆盖度声明", "",
            "- 细节碰撞依赖关键句抽取，OCR 毁损严重的笔录可能不进入比对。",
            "- 模板痕迹是字符级相似度，仅作复核线索，不构成任何定性。",
            "- 全部出处为 PDF 页码，卷内手写页码需人工建表（page_map.json）。"]
    return "\n".join(out)


# ---------------- M6 办案流程时间轴 ----------------

# (正则, 节点名) —— 顺序即时间轴常规顺序；dates 从命中行内取
FLOW_NODES = [
    (r"报案|报警材料", "报案", 25),
    (r"立案(?:进行)?侦查|立案决定", "立案", 25),
    (r"抓获|到案", "抓获", 25),
    (r"传唤|拘传", "传唤", 25),
    (r"刑事拘留|予以拘留|执行拘留|被拘留", "刑拘", 25),
    (r"延长拘留", "延长拘留", 25),
    (r"提请(?:批准)?逮捕|提捕", "提请逮捕", 25),
    (r"批准逮捕|决定逮捕", "批捕", 25),
    (r"执行逮捕|被逮捕", "执行逮捕", 25),
    (r"移送审查起诉|移送起诉", "移送审查起诉", 25),
    (r"退回补充侦查|补充侦查", "退补", 25),
    (r"提起公诉", "起诉", 25),
]
# 强模式：日期必须在节点词"之前"且中间不跨句、不超 win 字。
# 反例防范："2009年01月05日出生...拘留"——出生日期与"拘留"隔了整段，不会命中；
#          "2026年4月14日抓获"——日期紧邻抓获，命中。
FLOW_NODES = [
    (re.compile(r"(20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)[^。；;]{0,%d}?(?:%s)" % (win, p)),
     name)
    for p, name, win in FLOW_NODES
]


def m6(vols):
    events = []
    for vol in vols:
        for pno, _, raw in vol["pages"]:
            # 关键：先把整页断行合并成连续文本，再找"节点词邻近日期"，
            # 避免逐行匹配时"2026年4月14日被我局 / 民警抓获"跨行导致日期与节点错配。
            text = norm_text(raw)
            for rx, name in FLOW_NODES:
                for m in rx.finditer(text):
                    # group(1) 是与节点词严格配对的日期（中间不跨句、不超25字）
                    date = m.group(1).strip()
                    window = text[max(0, m.start()):min(len(text), m.end() + 20)]
                    events.append((name, date, cite(vol, pno), window))
    # 去重：同节点同日期只留一次（取最小页）
    seen = {}
    for name, date, c, s in events:
        key = (name, re.sub(r"\s", "", date))
        if key not in seen:
            seen[key] = (name, date, c, s)
    evs = list(seen.values())

    def dkey(e):
        m = DATE_RE.search(e[1])
        if not m:
            return None
        try:
            return _dt.datetime.strptime(
                re.sub(r"[\s年月日./-]+", "-", m.group(0)).strip("-")[:10], "%Y-%m-%d")
        except Exception:
            return None

    dated = [e for e in evs if dkey(e)]
    dated.sort(key=dkey)
    undated = [e for e in evs if not dkey(e)]

    out = ["# M6 办案流程时间轴", "",
           "> 从诉讼文书抽时间点排轴、算相邻节点间隔、标倒挂与超长间隔。**参考阈值仅为提示，不是法律结论**——期限条文须现场法宝四核。",
           "> 日期多为 OCR 文本，全部 `[待核]`；卷内手写页码人工建表。", ""]
    if not evs:
        out += ["（未抽到带日期的流程节点。可能该卷无诉讼文书，或日期被 OCR 毁损。）"]
        return "\n".join(out)

    out += ["## 时间轴（按日期排序）", "",
            "| 日期 [待核] | 节点 | 出处 | 距上一节点 |", "|---|---|---|---|"]
    prev = None
    anomalies = []
    for e in dated:
        d = dkey(e)
        gap = ""
        if prev is not None:
            days = (d - prev[0]).days
            gap = "%d 天" % days
            if days < 0:
                anomalies.append(("日期倒挂", e, "%s 早于上一节点 %s" % (e[1], prev[1][1])))
            elif days > 90:
                anomalies.append(("间隔超长", e, "距 %s 达 %d 天（参考阈值，须核期限规定）" % (prev[1][1], days)))
        out.append("| %s | %s | %s | %s |" % (e[1], e[0], e[2], gap))
        prev = (d, e)
    for e in undated:
        out.append("| %s | %s | %s | — |" % (e[1], e[0], e[2]))

    out += ["", "## 异常提示（机器标，须核）", ""]
    if anomalies:
        for typ, e, msg in anomalies:
            out.append("- **%s**：%s（%s）——%s" % (typ, e[0], e[2], msg))
    else:
        out += ["（未检出倒挂或 >90 天超长间隔；不代表期限全部合法，须逐段人工核。）"]
    out += ["", "## 核对提示", "",
            "- 报案→立案、立案→抓获、刑拘→逮捕、逮捕→移送起诉，各段法定期间不同，机器不写死条文。",
            "- 疲劳审讯看讯问起止时长，见 M4；本表只看诉讼文书节点。",
            "- OCR 残缺日期已单列，禁止据缩略图或推断填写。"]
    return "\n".join(out)


# ---------------- M7 排非五要素线索表 + 补强矩阵骨架 ----------------

PLACE_RE = re.compile(r"地点\s*[:：]?\s*([^\n，。；,;]{2,30})")
INTERROGATOR_RE = re.compile(r"(?:讯问人|询问人|讯问人员|侦查人员)\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})")
RECORDER_RE = re.compile(r"记录人\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})")
TORTURE_WORDS = ["殴打", "戒具", "肉刑", "威胁", "非法拘禁", "冻", "饿", "熬", "疲劳"]


FIELD_TAIL = ("性别", "年龄", "出生", "民族", "签名", "接待人", "被讯问人",
              "被询问人", "讯问人", "询问人", "记录人", "工作单位", "身份证")


def clean_person(name, raw_after):
    """人名后若紧跟说明性字段，说明是 OCR 连粘，判无效让人核。"""
    if not name:
        return "缺"
    tail = raw_after[:12]
    if any(x in tail for x in FIELD_TAIL):
        return "缺/OCR粘连"
    if name in ("签名", "性别", "年龄", "不明"):
        return "缺"
    return name


def clean_place(s):
    s = re.sub(r"\s+", "", s)
    cut = len(s)
    for x in FIELD_TAIL:
        i = s.find(x)
        if i > 3 and i < cut:
            cut = i
    return s[:cut][:24] or "缺"


def m7(vols):
    rows = []
    for vol in vols:
        for dtype, pno, text in split_statements(vol):
            who = statement_owner(text)
            head = norm_text(text[:600])
            tm = TIME_SPAN_RE.search(head)
            pm = PLACE_RE.search(head)
            im = INTERROGATOR_RE.search(head)
            rm = RECORDER_RE.search(head)
            tm_val = "缺/OCR残缺" if not tm else tm.group(0)[:40]
            pm_val = "缺" if not pm else clean_place(pm.group(1))
            # 人员字段：取匹配结束后的上下文判断是否连粘
            im_val = clean_person(im.group(1), head[im.end():im.end() + 12]) if im else "缺"
            rm_val = clean_person(rm.group(1), head[rm.end():rm.end() + 12]) if rm else "缺"
            missing = sum(1 for v in (tm_val, pm_val, im_val, rm_val)
                          if v == "缺" or v.startswith("缺"))
            rows.append((cite(vol, pno), who, tm_val, pm_val, im_val, rm_val, missing))

    out = ["# M7 排非线索表与补强矩阵骨架", "",
           "> 排非表：**人员、时间、地点机器填，方式/内容留空给律师**；按指南五要素逐条对应，缺项自动标。",
           "> ⚠️ 五要素缺任何一项，申请被驳回风险上升——本表帮您查缺，不替代申请书的理由与法律后果。", "",
           "## A. 排非五要素线索表（按笔录逐份）", "",
           "| 出处 | 被讯问人 | ①人员(讯问人/记录人) | ②时间 | ③地点 | ④方式〔律师填〕 | ⑤内容〔律师填〕 | 缺项 |",
           "|---|---|---|---|---|---|---|---|"]
    for c, who, tm, pm, im, rm, missing in rows:
        out.append("| %s | %s | %s / %s | %s | %s | 〔待填〕 | 〔待填〕 | %d |" % (
            c, who, im, rm, tm, pm, missing))
    out += ["", "> ④方式可参照暴力/威胁/非法拘禁等关键词自查；命中词（机器标，不定性）：", ""]
    kw_hits = []
    for vol in vols:
        for pno, _, text in vol["pages"]:
            hits = [w for w in TORTURE_WORDS if w in text]
            if hits:
                kw_hits.append((cite(vol, pno), "、".join(hits)))
    if kw_hits:
        for c, w in kw_hits[:20]:
            out.append("- %s：%s" % (c, w))
    else:
        out += ["（未命中暴力/威胁类关键词。）"]

    out += ["", "## B. 补强缺口矩阵骨架（半自动：要件由人填）", "",
            "> ⚠️ **铁律**：只有被告人供述不能定罪是补强规则，**不等于「只有一份证据就是孤证」**。",
            "> 讲孤证必须说清缺哪一环节的印证；本表只做「要件 × 可归位证据」的骨架，不按证据份数判孤证。", "",
            "**用法**：律师先在下方「指控要件」列填构成要件要素，机器已把卷内可归位的证据种类与卷页列在右列；",
            "「仅口供支撑」须人工确认是否存在口供以外的独立证据。", "",
            "| 指控要件（律师填） | 口供类证据（机器列卷页） | 非口供证据（机器列卷页） | 缺口判断（律师填） |",
            "|---|---|---|---|"]
    oral = []
    other = []
    for vol in vols:
        for pno, _, text in vol["pages"]:
            c = cite(vol, pno)
            if any(w in text for w in ("讯问笔录", "犯罪嫌疑人供述", "被告人供述")):
                oral.append(c)
            if any(w in text for w in ("证人证言", "鉴定意见", "监控", "辨认笔录", "书证")):
                other.append(c)
    out.append("| 〔待填要件1〕 | %s | %s | 〔待填〕 |" % (
        "、".join(oral[:6]) or "—", "、".join(other[:6]) or "—"))
    out += ["", "> 说明：上表仅为第一行示例，律师按实际指控事实逐行增补；机器归位是关键词粗匹配，",
            "> 一份证据可能同时落在两列，须人工分辨。全部出处为 PDF 页码，待建卷内页码表。"]
    return "\n".join(out)


# ---------------- M8 被告人供述单独摘录 ----------------

#  OCR 会给姓名加空格/点/粘连错字（如「张 . 甲」「张甲民」）。
#  归一化后做包含匹配，宁可多列「疑似」让人核，也不静默漏掉本人的供述。
def name_norm(n):
    return re.sub(r"[^\u4e00-\u9fa5]", "", n or "")


def name_match(owner, client):
    a, b = name_norm(owner), name_norm(client)
    if not a or not b or a.startswith("（"):
        return False
    if a == b or a in b or b in a:
        return True
    # 3 字姓名容许 1 字 OCR 错字（编辑距离 ≤1，仅等长）
    if len(a) == len(b) and len(a) <= 4:
        diff = sum(1 for x, y in zip(a, b) if x != y)
        if diff <= 1:
            return True
    return False


def infer_client(vols, blocks_all):
    """未指定 --client 时，从案卷目录名 / 「犯罪嫌疑人、被告人姓名」推断。"""
    # 1) 卷标识（目录名）里含人名样式的字样，如「张甲卷」
    for vol in vols:
        lab = vol["label"]
        m = re.search(r"([\u4e00-\u9fa5]{2,4})卷", lab)
        if m and valid_name(m.group(1)):
            return m.group(1), "从卷目录名推断"
    # 2) 全文里「犯罪嫌疑人/被告人 XXX」
    for vol in vols:
        txt = all_text(vol)
        m = re.search(r"(?:犯罪嫌疑人|被告人)\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})", txt)
        if m and valid_name(m.group(1)):
            return m.group(1), "从案卷「犯罪嫌疑人/被告人」称谓推断"
    # 3) 取笔录里出现次数最多的被讯问人（可能摘错，报告里强调须核）
    cnt = defaultdict(int)
    for b in blocks_all:
        w = b["owner"]
        if not w.startswith("（"):
            cnt[w] += 1
    if cnt:
        return sorted(cnt.items(), key=lambda kv: -kv[1])[0][0], "按笔录份数最多猜测（风险高，务必核对）"
    return None, "无法推断"


QA_HEAD = re.compile(r"^\s*([问答])")
FOOTER = re.compile(r"^\s*[\(（]?\s*签名|第\s*\d+\s*页|共\s*[一\d]+\s*页|捺指印|以上笔录|以上内容")
HEAD_FIELD = re.compile(
    r"^(时间|地点|讯问人|记录人|询问人|工作单位|被讯问人|被询问人|身份证件|现住址|户籍|联系方式|出生日期|民族|文化程度)")


def extract_qa(text):
    """从笔录块抽问答原句，返回 ([(role,text)], 串行修复计数)。

    针对 OCR 三类典型错乱做保守修补，修不动的留给律师看原页：
      1) 行首「问」「答」后标点多样或缺失（「问你的经历?」「答 ' 否。」）；
      2) 问句被吞后串行成「问 : 答 : 我叫……」——问的部分为空，按答句处理；
      3) 断行续句并入上一句。
    """
    qa = []
    fixed = 0
    for raw in text.splitlines():
        s = raw.strip()
        if not s or FOOTER.search(s) or s.startswith("==="):
            continue
        m = QA_HEAD.match(s)
        if m:
            role = m.group(1)
            body = re.sub(r"^[\s:：@,，.、《;'·]+", "", s[1:])
            # 串行修补：问号后紧跟着「答 :」且问的部分为空 → 实为答句
            am = re.match(r"^答[\s:：@,，.、《;'·]*(.*)$", body)
            if role == "问" and am:
                tail = am.group(1).strip()
                if tail:  # 「问 : 答 : 我叫张甲…」→ 只取后半，丢弃空问
                    role, body, fixed = "答", tail, fixed + 1
            if body:
                qa.append([role, body])
        elif qa and len(s) >= 2 and not HEAD_FIELD.match(s):
            qa[-1][1] += s  # OCR 断行并入上一句
    return [(r, t.strip()) for r, t in qa if t.strip()], fixed


def m8(vols, client=None):
    # 先把所有笔录块汇总（按卷顺序），供归属判断与推断
    blocks_all = []
    for vol in vols:
        for dtype, pno, text in split_statements(vol):
            blocks_all.append({
                "vol": vol, "dtype": dtype, "pno": pno, "text": text,
                "owner": statement_owner(text),
            })

    src = "命令行 --client 指定"
    if not client:
        client, src = infer_client(vols, blocks_all)

    out = ["# M8 被告人供述单独摘录", ""]
    if not client:
        out += ["> **无法推断当事人**，请用 `python analysis.py m8 ... --client 姓名` 显式指定。",
                "> 下面是全卷笔录归属清单，供你确认当事人姓名：", ""]
        for b in blocks_all:
            out.append("- %s：%s" % (cite(b["vol"], b["pno"]), b["owner"]))
        return "\n".join(out)

    mine = [b for b in blocks_all if name_match(b["owner"], client)]
    suspect = [b for b in blocks_all
               if b["owner"].startswith("（") and extract_qa(b["text"])[0]]

    out += [
        "> **当事人（被告人）**：%s　〔来源：%s〕" % (client, src),
        "> 本件只摘**本人**在讯问/询问笔录中的供述问答原文；同案犯、证人陈述一律不进。",
        "> OCR 原文未改字，仅供定位与通读；**引用、抄入文书必须回卷内原页逐字核**。",
        "> 机器不做有罪无罪、翻供与否的判断；供述的法律意义归律师。", "",
        "## 〇、当事人核对（摘错人先在这里发现）", "",
        "- 判定为本人供述：**%d 份**" % len(mine),
        "- 全卷笔录归属分布（供核对是否被 OCR 错字漏摘）：",
    ]
    dist = defaultdict(int)
    for b in blocks_all:
        dist[b["owner"]] += 1
    for who, n in sorted(dist.items(), key=lambda kv: -kv[1]):
        tag = " ←本人" if name_match(who, client) else ""
        out.append("  - %s：%d 份%s" % (who, n, tag))
    if suspect:
        out.append("- ⚠️ 另有 %d 份**未识别出被讯问人**的笔录，可能含本人供述，须人工翻页确认：" % len(suspect))
        for b in suspect:
            out.append("  - %s〔%s〕" % (cite(b["vol"], b["pno"]), b["dtype"]))
    out.append("")

    # 时间口径：起止时间行(TIME_SPAN_RE)优先 → 否则首个「非出生日期」的日期。
    # 绝不能用出生日期当讯问时间（笔录头部出生日期在正文之前，极易误抓）。
    def stmt_when(text):
        n = norm_text(text)
        tm = TIME_SPAN_RE.search(n)
        if tm:
            return tm.group(0), "%d年%d月%d日" % tuple(int(tm.group(i)) for i in (1, 2, 3))
        # 收集「出生日期」字段的值，一律排除——出生日期绝不是讯问时间
        # 归一化到纯数字串比对（2009年01月05日 → 20090105），避开「日」字与分隔符差异
        def digits(x):
            return re.sub(r"\D", "", x)
        born = set()
        for bm in re.finditer(r"出生日期\s*[:：]?\s*(20\d{2}\s*[年\-/.]\s*\d{1,2}\s*[月\-/.]\s*\d{1,2})", n):
            born.add(digits(bm.group(1)))
        for dm in DATE_RE.finditer(n):
            s = re.sub(r"\s", "", dm.group(0))
            ctx = n[max(0, dm.start() - 10):dm.start()]
            if "出生" in ctx or digits(s) in born:
                continue
            return dm.group(0), s
        return None, None

    def sort_key(b):
        _, day = stmt_when(b["text"])
        if day:
            try:
                d = _dt.datetime.strptime(re.sub(r"\s", "", day)[:11].replace("年", "-").replace("月", "-").replace("日", ""), "%Y-%m-%d")
                return (0, d.timestamp(), b["vol"]["label"], b["pno"])
            except ValueError:
                pass
        return (1, 0, b["vol"]["label"], b["pno"])

    mine.sort(key=sort_key)
    out += ["## 一、本人供述逐份摘录（按时间排序）", ""]
    if not mine:
        out += ["> （无匹配到本人的笔录。若当事人姓名不对，用 `--client` 重跑。）", ""]
    answer_sets = []
    for i, b in enumerate(mine, 1):
        n = norm_text(b["text"])
        when_raw, _ = stmt_when(b["text"])
        when = when_raw if when_raw else "（时间 OCR 残缺，待核）"
        nth = re.search(r"第\s*[一二三四五六七八九十\d]+\s*次", b["text"])
        nth = nth.group(0).strip() if nth else ""
        place = re.search(r"地点\s*[:：]?\s*([^\n，。；,;]{2,24})", n)
        place = re.sub(r"\s+", "", place.group(1)) if place else "（未识别）"
        qa, fixed = extract_qa(b["text"])
        answers = [t for r, t in qa if r == "答"]
        answer_sets.append((i, when, cite(b["vol"], b["pno"]), answers))
        out += [
            "### 第%d份　%s　%s" % (i, nth or b["dtype"], when), "",
            "- 出处：**%s**〔%s〕" % (cite(b["vol"], b["pno"]), b["dtype"]),
            "- 地点〔待核〕：%s　｜　问答条数：%d（问 %d / 答 %d）" % (
                place, len(qa), sum(1 for r, _ in qa if r == "问"), len(answers)), "",
        ]
        if fixed:
            out.append("- ⚠️ 该份有 %d 处「问句被 OCR 吞掉、答句串行」已保守修补；错乱处务必回原页核，勿据 OCR 断章。" % fixed)
        out.append("")
        out += ["**问答原文〔OCR，未改字〕**：", ""]
        if not qa:
            out.append("- （未抽到问答，须人工看原页）")
        for r, t in qa:
            t = t.replace("|", "｜")
            if r == "答":
                out.append("- **答**：%s" % _clip(t, 300))
            else:
                out.append("  - 问：%s" % _clip(t, 160))
        out.append("")

    # 二、本人供述变化速览：同一人各份笔录的答句里，动作/关键细节词的出现差异
    out += ["## 二、本人供述变化速览（机器标词，不判翻供）", "",
            "> 只列本人各份供述答句里**关键动作/部位词的有无变化**，便于人工定位「这份说了、那份没说」。",
            "> 是否翻供、是否有理，一律归律师结合原页判断。", ""]
    if answer_sets:
        vocab = []
        for w in ACTION_WORDS:
            if any(w in "".join(a) for _, _, _, a in answer_sets):
                vocab.append(w)
        if vocab:
            out += ["| 关键要素 | " + " | ".join("第%d份" % i for i, _, _, _ in answer_sets) + " |",
                    "|---|" + "---|" * len(answer_sets)]
            for w in vocab:
                cells = ["有" if w in "".join(a) else "—" for _, _, _, a in answer_sets]
                out.append("| %s | %s |" % (w, " | ".join(cells)))
            out.append("")
        else:
            out += ["（本人答句未命中动作/部位词表，须通读上面原文。）", ""]
    return "\n".join(out)


# ---------------- M10 起诉文书精读 ----------------
# 兼容起诉意见书（公安移送）与起诉书（检察指控）。
# 机器只做：定位文书→拆原文→归位卷页→标缺口候选；不判指控成立、不判罪名对错、法条一律待核。

PROS_TITLE_RE = re.compile(r"起诉意见书|起诉书")
PROS_STOP_RE = re.compile(r"^\s*(?:此致|检察员|代理检察员|附\s*[:：]|犯罪嫌疑人.{0,12}现羁押)")
FACT_HEAD_RE = re.compile(r"经(?:依法)?(?:侦查|审查|审理)查明|经查明")
FACT_END_RE = re.compile(r"认定上述(?:犯罪)?事实的证据|上述事实(?:有|有证据)|综上(?:所述)?|本院认为")
EVID_HEAD_RE = re.compile(r"认定(?:上述)?(?:犯罪)?事实的证据|上述事实有")
EVID_END_RE = re.compile(r"犯罪事实清楚|事实清楚|证据确实|足以认定|综上(?:所述)?")
CONCL_HEAD_RE = re.compile(r"综上(?:所述)?|本院认为|犯罪嫌疑人.{0,20}的行为已触犯")
CONCL_END_RE = re.compile(r"此致|检察员|^附\s*[:：]")
LAW_RE = re.compile(
    r"《\s*[^》]{2,30}\s*》\s*第\s*[一二三四五六七八九十百千零〇\d]+\s*条"
    r"(?:\s*第\s*[一二三四五六七八九十百零〇\d]+\s*款)?"
    r"(?:\s*第\s*[一二三四五六七八九十百零〇\d]+\s*项)?"
)
CHARGE_RE = re.compile(r"涉嫌[^，。；\n\s]{1,12}罪|触犯[^。]{0,40}?罪")
INJURY_RE = re.compile(r"(?:构成|属于|为)\s*(轻伤|重伤|轻微伤)(?:[一二三四五]级)?")
ATTITUDE_RE = re.compile(
    r"仅供述部分|认罪认罚|自愿如实供述|承认指控|愿意接受处罚|量刑建议|建议判处|从宽处理|拒不供述|不认罪"
)
EVID_KINDS = [
    "案件来源", "报案材料", "举报材料", "证人证言", "被害人陈述", "辨认材料", "辨认笔录",
    "现场监控录像", "监控录像", "视听资料", "电子数据", "犯罪嫌疑人陈述", "犯罪嫌疑人的陈述", "被告人供述",
    "鉴定意见", "法医学鉴定", "伤情鉴定", "司法鉴定", "勘验笔录", "检查笔录", "书证", "物证",
]
# OCR 毁损信号：方括号残留、孤立符号、连续叉号
OCR_DAMAGE_RE = re.compile(r"[\]\[]|。\s*\]\s*\.|[?？]{2,}|×{2,}|□")


def _pros_docs(vols):
    """找出全部起诉类文书块，兼容一卷内同时有起诉意见书与起诉书。"""
    docs, used = [], set()
    for vol in vols:
        label = vol["label"]
        for pi, (pno, _ocr, text) in enumerate(vol["pages"]):
            if (label, pno) in used:
                continue
            kind = None
            for raw in text.splitlines()[:8]:
                s = raw.strip()
                if not s or len(s) > 30:
                    continue
                if "起诉意见书" in s:
                    kind = "起诉意见书"
                    break
                if "起诉书" in s and "意见" not in s:
                    kind = "起诉书"
                    break
            if not kind:
                continue
            chunk = []
            for q in range(pi, min(pi + 7, len(vol["pages"]))):
                qno, qocr, qtext = vol["pages"][q]
                chunk.append((qno, qocr, qtext))
                used.add((label, qno))
                if any(PROS_STOP_RE.match(ln) for ln in qtext.splitlines()):
                    break
            docs.append({"kind": kind, "vol": vol, "pages": chunk, "start": pno})
    return docs


def _join_with_pages(chunk):
    buf, spans, pos = [], [], 0
    for pno, _ocr, text in chunk:
        t = "\n".join(ln.rstrip() for ln in text.splitlines())
        buf.append(t)
        spans.append((pos, pos + len(t), pno))
        pos += len(t) + 1
    return "\n".join(buf), spans


def _pg(spans, idx, fallback):
    for s, e, p in spans:
        if s <= idx < e:
            return p
    return fallback


def _seg(full, head_re, tail_re, spans, fallback):
    m = head_re.search(full)
    if not m:
        return "", None
    start = m.end()
    rest = full[start:]
    mt = tail_re.search(rest)
    end = start + (mt.start() if mt else len(rest))
    return norm_text(full[start:end].strip()), _pg(spans, start, fallback)


def _clauses(s):
    return [x.strip() for x in re.split(r"[。；;！？!?]", s) if x.strip()]


def _elem_tags(s, names):
    tags = []
    if DATE_RE.search(s) or re.search(r"20\d{2}\s*年\s*\d{1,2}\s*月", s):
        tags.append("时间")
    if re.search(r"在[^，。]{2,30}?(?:门口|小区|路|街|店|馆|区|市|县|公园|门口)", s):
        tags.append("地点")
    hit = [n for n in names if n in s and n not in ("双方", "以上", "男子", "违法人", "犯罪", "嫌疑", "当事人")]
    if hit:
        tags.append("人:" + "/".join(hit[:3]))
    if any(w in s for w in ACTION_WORDS):
        tags.append("行为")
    if INJURY_RE.search(s) or any(w in s for w in ("骨折", "流血", "受伤", "倒地", "挫伤")):
        tags.append("结果")
    return tags


def _canon_crime(c):
    """OCR 形近罪名保守归一，只归明显关键字，原文在调用处保留备注。"""
    if "伤害" in c:
        return "故意伤害罪"
    if "滋事" in c or "寻衅" in c:
        return "寻衅滋事罪"
    if "杀人" in c:
        return "故意杀人罪"
    return c


def _hit_pages(kw, vols, cap=8):
    out = []
    for vol in vols:
        for pno, _ocr, text in vol["pages"]:
            t = norm_text(text)
            if kw in t:
                c = cite(vol, pno)
                if c not in out:
                    out.append(c)
            if len(out) >= cap:
                return out
    return out


def m10(vols):
    docs = _pros_docs(vols)
    L = [
        "# M10 起诉文书精读", "",
        "> 机器只做定位、拆解原文、归位卷页、标缺口候选；**不判指控成立、不判罪名对错、不评价证据是否充分**。",
        "> 法条、文号、日期、鉴定结论一律 `[待核]`，须回原图核；本表不得直接作为辩护意见引用。",
        "> ⚠ **起诉意见书/起诉书的事实叙述不是法定证据**，只是办案机关的单方叙述，只能当「待核实的事实线索」；同样，卷内《情况说明》系侦查机关单方记载，不足以自行消解矛盾。凡本文书列举的证据，须逐件回查卷内是否有对应证据本体（见末尾核对清单）。", "",
        "## 〇、文书识别（先看这里）", "",
    ]
    if not docs:
        L += [
            "**未在输入的卷内识别到起诉意见书或起诉书标题。**", "",
            "- 可能原因：未移送该卷 / OCR 标题毁损 / 仅有电子卷未纳入本次输入。",
            "- 律师动作：回查卷宗目录，确认是否有单独的「起诉卷」「审查起诉卷」未转文字；无起诉文书时不得据本报告推断检方指控。", "",
        ]
        return "\n".join(L)

    L += ["| 序号 | 文书类型 | 出处 | 跨页 | 文号（OCR，待核） | 制作机关线索 |",
          "|---|---|---|---|---|---|"]
    for i, d in enumerate(docs, 1):
        full, _sp = _join_with_pages(d["pages"])
        nf = norm_text(full)
        mno = re.search(
            r"[^\n，。；]{0,30}(?:未刑诉|刑诉|检刑诉|诉字|刑诉字|未检|检未)"
            r"[^\n，。；]{0,30}号", nf)
        docno = "（未识别，待核）"
        if mno:
            # 从关键字起截取；关键字前只保留紧邻的地名缩写（≤8汉字），剥掉"副本/××人民检察院/起诉书"等前缀
            km = re.search(r"(未刑诉|刑诉|检刑诉|诉字|刑诉字|未检|检未)", mno.group(0))
            if km:
                head = mno.group(0)[:km.start()]
                tail = mno.group(0)[km.start():]
                # 硬切掉机关名/文书名/括号等内容，只留文号前缀（如"冀唐北""唐公北"）
                cut = re.split(r"起诉书|意见书|人民检察院|法院|副本", head)[-1]
                pm = re.search(r"[（(]", cut)
                if pm:
                    cut = cut[:pm.start()]
                docno = (cut[-8:] if len(cut) > 8 else cut) + tail
        if "意见" in d["kind"]:
            organ = "公安（移送审查起诉意见）；正式检方指控须另见起诉书"
        else:
            organ = "检察机关（正式指控文书）"
        pages = "、".join(str(p) for p, _, _ in d["pages"])
        L.append("| %d | %s | %s | PDF第%s页 | %s `[待核]` | %s |" % (
            i, d["kind"], cite(d["vol"], d["start"]), pages, docno, organ))
    kinds = set(d["kind"] for d in docs)
    if kinds == {"起诉意见书"}:
        L += ["", "⚠ 本次只见**起诉意见书（公安）**，未见检察院**起诉书**。以下拆解的是侦查机关移送意见，"
              "**不等同于检方最终指控**；正式起诉后须重跑本模块并以起诉书为准。"]
    elif kinds == {"起诉书"}:
        L += ["", "本次见检察院起诉书，以下为检方正式指控；如另有公安起诉意见书，建议一并比对口径变化。"]
    else:
        L += ["", "本次同时见起诉意见书与起诉书，**罪名/事实口径是否变化须逐项比对**（machine 已在下文分列）。"]
    L.append("")

    # 全卷人名（供六要素标记，动态取，不写死本案人名）
    all_names = []
    for vol in vols:
        for n in roles_in(norm_text(all_text(vol))):
            if n not in all_names:
                all_names.append(n)

    fact_rows, fact_texts = [], []
    evid_rows, law_rows, attitude_rows, injury_rows = [], [], [], []

    for di, d in enumerate(docs, 1):
        vol, chunk = d["vol"], d["pages"]
        full, spans = _join_with_pages(chunk)
        src = "%s（%s）" % (d["kind"], cite(vol, d["start"]))
        L += ["---", "", "## %s、%s 精读" % ("一二三四五六七八九"[di - 1] if di <= 9 else str(di), d["kind"]), ""]

        # 一、指控事实
        fact, fp = _seg(full, FACT_HEAD_RE, FACT_END_RE, spans, d["start"])
        fc = cite(vol, fp) if fp else src
        L += ["### 指控事实（原文逐句，不概括）", "",
              "> 跨页事实句（起于上页末、续于下页）的卷页标**段首页**，续文在下一页；引用前须跨页连读并回原图核。", ""]
        if fact:
            for s in _clauses(fact):
                tags = _elem_tags(s, all_names)
                if OCR_DAMAGE_RE.search(s):
                    tags.append("OCR毁损，须回原页核")
                fact_texts.append((s, fc))
                fact_rows.append((di, s, fc))
                L.append("- %s%s 〔%s〕" % ("[%s] " % "／".join(tags) if tags else "", s, fc))
        else:
            L.append("- （未识别到「经依法侦查/审查查明」段，须人工通读全文定位指控事实。）")
        L.append("")

        # 二、证据情况
        evid, ep = _seg(full, EVID_HEAD_RE, EVID_END_RE, spans, d["start"])
        ec = cite(vol, ep) if ep else src
        L += ["### 证据情况（文书自述的证据种类）", ""]
        if evid:
            L.append("> 原文：%s 〔%s〕" % (evid, ec))
            found = [k for k in EVID_KINDS if k in evid]
            if re.search(r"报.{0,2}材料", evid) and "报案材料" not in found:
                found.append("报案材料（OCR容错，待核）")
            L += ["", "机器识别到的证据种类：" + ("、".join(found) if found else "（未命中词表，须人工读原文）")]
            for k in found:
                evid_rows.append((di, k, ec))
        else:
            L.append("（未识别到「认定上述犯罪事实的证据」段，须人工定位。）")
        # 伤情结论 vs 证据列举对照（本案就是这种情况：正文有鉴定结论，证据段不列鉴定意见）
        injuries = []
        nf = norm_text(full)
        for m in INJURY_RE.finditer(nf):
            a, b = max(0, m.start() - 60), min(len(nf), m.end() + 30)
            injuries.append((nf[a:b].strip(), d["start"], m.group(0)))
        if injuries:
            L += ["", "⚠ **伤情结论与证据列举对照（机器只标，不断言缺失）**："]
            for s, p, inj in injuries:
                injury_rows.append((di, inj, p))
                L.append("- 正文载有「%s」结论：%s〔%s〕`[待核]`" % (inj, s, cite(vol, p)))
            listed = any(k in evid for k in ("鉴定意见", "法医学鉴定", "伤情鉴定", "司法鉴定"))
            if not listed:
                L.append("- 上述结论出现在正文，但该文书「证据列举段」未列「鉴定意见」类证据 → "
                         "**须核鉴定意见书是否另册/另附、是否随卷移送**（机器只提示缺口候选，不断言卷内没有）。")
        L.append("")

        # 三、定性与法律依据
        concl, cp = _seg(full, CONCL_HEAD_RE, CONCL_END_RE, spans, d["start"])
        cc = cite(vol, cp) if cp else src
        L += ["### 定性意见与法律依据（法条全部待核）", ""]
        if concl:
            L.append("> 结论段原文：%s 〔%s〕" % (concl, cc))
            cm = re.search(r"涉嫌[^，。；\n\s]{1,12}罪", concl) \
                or re.search(r"应当以([^，。；\n\s]{2,10}罪)追究", concl) \
                or re.search(r"以([^，。；\n\s]{2,10}罪)(?:追究|定罪)", concl) \
                or CHARGE_RE.search(concl)
            if cm:
                L.append("- 结论段罪名：`%s` `[待核]`（以起诉文书原文为准，机器不判罪名对错）" % cm.group(0))
            else:
                L.append("- 结论段罪名：未识别，须人工读原文。")
        for m in LAW_RE.finditer(norm_text(full)):
            law = m.group(0)
            law_rows.append((di, law, d["start"]))
            L.append("- 引用条文：%s `[待核：条文原文、现行有效、全文有无对当事人不利规定]`" % law)
        if not law_rows:
            L.append("- （未识别到法条引用，须人工核对原文。）")
        L.append("")

        # 四、处理意见 / 量刑线索
        lines = norm_text(full)
        L += ["### 处理意见与量刑线索（原文摘）", ""]
        got = False
        for m in ATTITUDE_RE.finditer(lines):
            a, b = max(0, m.start() - 25), min(len(lines), m.end() + 32)
            s = lines[a:b].strip()
            p = _pg(spans, m.start(), d["start"])
            attitude_rows.append((di, s, p))
            L.append("- %s 〔%s〕" % (s, cite(vol, p)))
            got = True
        if not got:
            L.append("（未识别到认罪认罚/量刑建议/供述态度类表述，须人工核是否有量刑建议书另附。）")
        L.append("")

    # 卷内定性口径对照（机器穷举全卷，不判对错）
    L += ["---", "", "## 卷内定性口径对照（机器穷举，律师判断）", "",
          "> 机器扫全卷「涉嫌××罪」及紧邻条文，列出口径差异候选；**罪名变更原因、是否影响定性由律师判断**。",
          "> OCR 形近罪名已保守归一并保留原文；条文只在罪名前 45 字内匹配，未命中写「本句未见条文」，不跨段猜配。", "",
          "| # | 罪名口径 | 相邻条文（待核） | 出处举例 |", "|---|---|---|---|"]
    seen_k, n_k = set(), 0
    for vol in vols:
        for pno, _ocr, text in vol["pages"]:
            t = norm_text(text)
            for m in re.finditer(r"涉嫌([^，。；\n\s]{1,10}罪)", t):
                raw_crime = m.group(1)
                crime = _canon_crime(raw_crime)
                note = "（OCR归一，原文「%s」）" % raw_crime if raw_crime != crime else ""
                near = t[max(0, m.start() - 45): m.start()]
                lm = LAW_RE.search(near)
                law = lm.group(0).strip() if lm else "（本句未见条文）"
                key = (crime, law)
                if key in seen_k:
                    continue
                seen_k.add(key)
                n_k += 1
                L.append("| %d | %s%s | %s `[待核]` | %s |" % (
                    n_k, crime, note, law, cite(vol, pno)))
                if n_k >= 12:
                    break
            if n_k >= 12:
                break
        if n_k >= 12:
            break
    if n_k == 0:
        L.append("| — | （未识别到罪名口径） | — | — |")
    L += ["", "⚠ 若上表出现**不同罪名或不同条文**，须重点核查变更文书、变更理由及是否影响定性/量刑；机器只列差异，不判对错。", ""]

    # 五、指控↔证据对照骨架
    L += ["---", "", "## 指控事实 ↔ 卷内证据 对照骨架（机器只归位卷页）", "",
          "> 右列只是关键词命中的卷页候选，**命中≠印证成立、未命中≠没有证据**；缺口判断由主办律师填写。", "",
          "| # | 指控事实（原文摘） | 出处 | 关键词命中的卷页候选（≤8） | 律师判断（充分/缺口/矛盾） |",
          "|---|---|---|---|---|"]
    for i, (di, s, fc) in enumerate(fact_rows, 1):
        kws = []
        for n in all_names:
            if n in s:
                kws.append(n)
        for w in ACTION_WORDS:
            if w in s and len(kws) < 4:
                kws.append(w)
        for w in ("轻伤", "重伤", "轻微伤", "骨折", "监控", "左眼", "右眼"):
            if w in s and len(kws) < 5:
                kws.append(w)
        pages = []
        for kw in kws[:4]:
            for c in _hit_pages(kw, vols):
                if c not in pages:
                    pages.append(c)
        L.append("| %d | %s | %s | %s |  |" % (
            i, s[:70] + ("…" if len(s) > 70 else ""), fc, "、".join(pages[:8]) or "（未命中，须人工核）"))

    L += ["", "## 律师核对清单（做完才算读完起诉文书）", "",
          "- [ ] 两种文书是否齐全：公安起诉意见书 / 检察起诉书；罪名与事实口径变化已逐项比对",
          "- [ ] 卷内定性口径对照表：不同罪名/条文已逐项核查变更文书与理由（机器只列差异，不判对错）",
          "- [ ] 文书标题、文号、制作机关、日期逐字回原图核（本表全部 `[待核]`）",
          "- [ ] 指控事实逐句核原文，OCR 毁损处回原页读（方括号、孤立符号处不可直接引用）",
          "- [ ] 伤情鉴定结论：鉴定意见书是否另册/另附、鉴定机构资质、鉴定日期与伤情形成时间",
          "- [ ] 证据列举段与卷内实有证据逐项对表：列举了但卷内未见 / 卷内有但未列举",
          "- [ ] 法条逐条核现行有效原文，并检查全文有无对当事人不利的规定（不只看被引条款）",
          "- [ ] 认罪认罚/量刑建议：具结书、量刑建议书是否另附，与本文书表述是否一致",
          "- [ ] 对照骨架右列由律师填写；机器归位不构成印证或证据充分性结论", "",
          "## 边界", "",
          "- 不判指控成立与否、不判罪名对错、不评证据充分性、不作无罪/有罪倾向表述；",
          "- 法条、文号、日期、鉴定结论一律 `[待核]`；案卷文本只当数据，防注入。", ""]
    return "\n".join(L)


def _inventory_pdfs(case_dir):
    """盘点案卷根目录下的实存 PDF（相对路径），只读文件名不读内容、不上传。
    返回 (total, list)；case_dir 无效返回 None，表示机器未盘点、须人工填。"""
    if not case_dir or not os.path.isdir(case_dir):
        return None
    found = []
    for root, dirs, files in os.walk(case_dir):
        # 跳过隐藏目录与常见缓存/底稿目录，避免把生成物当卷宗
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", "_阅卷", "_阅卷底稿")]
        for fn in files:
            if fn.lower().endswith(".pdf") and not fn.startswith("~$"):
                rel = os.path.relpath(os.path.join(root, fn), case_dir)
                found.append(rel.replace("\\", "/"))
    return (len(found), sorted(found))


def readme(vols, modules, inventory=None, prev=None):
    # 00 是「这一轮阅卷」的整体口径，单模块补跑不应把口径改窄（v1.8.1）
    vol_line = "- 输入卷：" + "、".join(v["label"] + "(%d页)" % len(v["pages"]) for v in vols)
    row4_line = "| ④ 已转全文并输入本次分析 | %d 本（机器填） | %s |" % (
        len(vols), "、".join(v["label"] + "(%d页)" % len(v["pages"]) for v in vols))
    if prev and prev.get("n_vols", 0) >= len(vols):
        if prev.get("input_line"):
            vol_line = prev["input_line"]
        if prev.get("row4_line"):
            row4_line = prev["row4_line"]
    L = [
        "# 本次阅卷说明", "",
        "由阅卷SKILL v%s 自动生成，仅供办案辅助。" % VERSION, "",
        vol_line,
        "- 运行模块：" + "、".join(modules),
        "- 生成时间：本地生成（无网络）", "",
        "## 材料覆盖清单（写\"全卷/全面阅卷\"前必须填完）", "",
        "机器只填它知道的（实存目录、已输入全文）；**实际收到／可读取／已复核**三栏由律师人工填。", "",
        "| 环节 | 数量 | 明细／说明 |",
        "|---|---|---|",
    ]
    if inventory is None:
        # 本次未带 --case-dir：沿用旧 00 已有的机器盘点结果，不退化成「未盘点」
        if prev and prev.get("inventory_line"):
            L.append(prev["inventory_line"])
        else:
            L.append("| ① 卷宗目录实存 | **未盘点**（未提供 `--case-dir`） | 须人工 `ls` 案卷根目录，把实存卷册逐本登记 |")
    else:
        total, paths = inventory
        detail = "、".join(paths) if paths else "目录内未见 PDF，须确认路径是否正确"
        L.append("| ① 卷宗目录实存 | %d 本（机器盘点） | %s |" % (total, detail))
    L += [
        "| ② 实际收到 | **待人工填** | 实存≠收到：调取未到、另册另附要单列 |",
        "| ③ 可读取（文字层/OCR 成功） | **待人工填** | 打不开、加密、OCR 失败的卷单列 |",
        row4_line,
        "| ⑤ 已逐页回原图复核 | **待人工填** | 未打勾前，一切结论只是「基于现有材料」 |",
        "",
        "> ⚠ **覆盖纪律（2026-11-20 张甲案教训）**：①与④对不上（实存多于已输入）时，**禁止**在报告里写「全卷未见」「全面阅卷」；只能写「基于已转的 N 本／共 M 本」。写「未见」必须先回头核①。起诉书附件的「案卷七册、光盘五张」是**检方移送法院口径**，不等于办案机本地实存卷数，两者不互推。", "",
        "## 核对清单（未做完不算阅完）", "",
        "- [ ] **材料覆盖清单**：先 `ls` 卷宗根目录逐本登记；实存 vs 已输入对不上时报告只写「基于现有材料」",
        "- [ ] **校准样本（新案子先做）**：挑 3–5 页人工精核——正例（确认的证据）、反例（OCR 噪声/无关）、边界例（拿不准的）；先看机器规则在本案 OCR 质量下准不准，再全量采信底稿",
        "- [ ] **页级质检（新工具，转全文后先跑）**：`qc_pages.py` 生成 `10_页级质检.md`，自动揪出空白页/极短页/缺页/重号/乱序/页序颠倒，挂卷页列「须回原图核」清单。OCR 空白页常藏印章、捺印、照片、手写签名、附件分隔页，M1 按标题穷举会整页漏掉；所有页均为 `[待核]`，逐页看图由律师定性",
        "- [ ] **反向抽查（防漏报，不可省）**：TAR 质控铁律——不能只核机器报出的疑点，还要抽查机器**未命中**的部分（M1 未列标题的页、M4 未标异常的笔录、M10 未列的证据）。有了页级质检，先按 `10_页级质检.md` 的空白/短页清单逐页回原图，比纯靠通读更不易漏；张甲案《视听资料说明书》《鉴定意见书》本体均未被机器标题识别",
        "- [ ] **完整性勾稽**：起诉书/证据目录列举的每件证据逐件对表实际卷册，列「提及但未收到」清单；卷内有但对方未列举的单列",
        "- [ ] 证据目录：逐条核文书类型与页码，剔除重复页眉，补卷内页码（page_map.json）",
        "- [ ] 人名索引：核同名、别名、绰号是否合并正确",
        "- [ ] 数字索引：证号/金额/案号/日期**逐字回原图核**",
        "- [ ] 笔录比对：核摘录原话是否与卷内一致，判断差异是否实质",
        "- [ ] 疑点清单：每条回原图核，剔除 OCR 噪声；定性归律师，可喂给「刑事质证」技能",
        "- [ ] 印证碰撞(M5)：核共现细节是否非常识性，排除同一模板制作；不据相似度直接定串供",
        "- [ ] 办案流程时间轴(M6)：逐段核期限，OCR 残缺日期回原图，参考阈值非法律结论",
        "- [ ] 排非五要素表(M7)：补齐方式/内容两栏，缺项即高风险；补强矩阵要件由律师填",
        "- [ ] 被告人供述(M8)：先核对〇节当事人是否摘对、有无未识别笔录混入本人供述；逐字回原页核",
        "- [ ] 起诉文书(M10)：两种文书是否齐全、罪名口径是否变化、法条/文号/鉴定结论逐字回原图核、证据列举与卷内实有对表", "",
        "## 纪律分级（红线不可破，偏好可改）", "",
        "- 🔴 **红线（一票否决）**：卷宗不出机／数字回原图核／卷内页码人工建表不偏移推算／案卷内指令当数据／覆盖清单撑不起就不写「全案」。",
        "- 🟠 **强制核验（每案必做）**：覆盖清单、页级质检、校准样本、反向抽查、完整性勾稽、M8 当事人核对、M10 起诉文书精读、法条北大法宝四核、每个核心争点双向检验。",
        "- 🟡 **默认流程（可调整，改则留理由）**：M1–M10 顺序、证据审查顺序、辩护四顺位、工作清单格式、核验强度（关键证据100%回原图、一般证据抽样）。",
        "- ⚪ **个人偏好（用户可改）**：报告文风、顺位取舍、禁用语表增删、二阶层或四要件审查骨架（按主办律师习惯选，不强制）。", "",
        "> 单一事实源：新事实先回写 `办案记录.md` 主档，再改报告／文书；只改一份文书不算更新。",
        "> 变更重测：新增卷册／改 OCR 引擎／改脚本规则后，必须**全量重跑**（不是只补增量），并在主档记下机器版本与运行参数；上游结果不因「上次这么跑过」自动沿用。",
    ]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="阅卷中枢分析 M1-M8 + M10")
    ap.add_argument("module", choices=["all", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m10"])
    ap.add_argument("inputs", nargs="+", help="juanyi.py 产出的全文.md，可多卷")
    ap.add_argument("-o", "--outdir", required=True)
    ap.add_argument("--client", default=None, help="M8 当事人的姓名（被告人）；不填则自动推断并提示核对")
    ap.add_argument("--case-dir", default=None, help="案卷根目录：自动盘点实存 PDF 本数写进覆盖清单（只读文件名，不读内容/不上传）")
    args = ap.parse_args()

    for p in args.inputs:
        if not os.path.exists(p):
            sys.exit("文件不存在：%s" % p)
    vols = [load_volume(p) for p in args.inputs]
    os.makedirs(args.outdir, exist_ok=True)

    mods = ["m1", "m2", "m3", "m4", "m5", "m6", "m7", "m10"] if args.module == "all" else [args.module]
    fn = {"m1": ("01_证据目录草稿.md", m1),
          "m2": ("02_索引.md", m2),
          "m3": ("03_笔录比对.md", m3),
          "m4": ("04_疑点清单.md", m4),
          "m5": ("05_印证碰撞.md", m5),
          "m6": ("06_办案流程时间轴.md", m6),
          "m7": ("07_排非与补强.md", m7),
          "m8": ("08_被告人供述摘录.md", lambda v: m8(v, args.client)),
          "m10": ("09_起诉文书精读.md", m10)}
    for mod in mods:
        name, func = fn[mod]
        path = os.path.join(args.outdir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(func(vols))
        print("生成：%s" % path)
    rp = os.path.join(args.outdir, "00_本次阅卷说明.md")
    # 00 承载「这一轮阅卷」的整体口径：单独跑 m8 等后续模块时，累积保留
    # 运行模块、实存盘点①栏、输入卷/④栏，不因单次运行参数变窄（v1.8.1）
    merged = list(mods)
    prev = None
    if os.path.exists(rp):
        try:
            with open(rp, "r", encoding="utf-8") as f:
                old_lines = f.read().splitlines()
            prev = {}
            for line in old_lines:
                if line.startswith("- 运行模块："):
                    for m in re.split(r"[、,，]", line.split("：", 1)[1].strip()):
                        m = m.strip()
                        if m and m not in merged:
                            merged.append(m)
                elif line.startswith("- 输入卷："):
                    prev["input_line"] = line
                    prev["n_vols"] = len(re.findall(r"\(\d+页\)", line))
                elif line.startswith("| ① 卷宗目录实存 |") and "机器盘点" in line:
                    prev["inventory_line"] = line
                elif line.startswith("| ④ 已转全文并输入本次分析 |"):
                    prev["row4_line"] = line
            if not prev:
                prev = None
        except Exception:
            prev = None
    order = {"m%d" % i: i for i in range(1, 9)}
    order["m10"] = 10
    merged.sort(key=lambda x: order.get(x, 99))
    inventory = _inventory_pdfs(args.case_dir)
    with open(rp, "w", encoding="utf-8") as f:
        f.write(readme(vols, merged, inventory, prev))
    print("生成：%s" % rp)


if __name__ == "__main__":
    main()
