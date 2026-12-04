"""Portable human-readable reports. Text cells never execute formulas or URLs."""

import json, os, textwrap
from io import BytesIO
from pathlib import Path
from itertools import zip_longest
import xlsxwriter
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.cidfonts import UnicodeCIDFont


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def sections(r):
    comp = r["kind"] == "comparison"
    sides = [("基线", r["left"]), ("候选", r["right"])] if comp else [("任务", r)]
    if comp:
        yield (
            "实验对比",
            ["项目", "结果"],
            [
                (k, dump(r[k]))
                for k in ("baseline", "candidate", "checks", "warnings", "attributable")
            ],
        )
        yield (
            "逐条对比",
            ["用例 ID", "质量转移", "两侧状态"],
            [(v["key"], v["transition"], dump(v["states"])) for v in r["rows"]],
        )
    for name, d in sides:
        yield (
            name + "总览",
            ["项目", "结果"],
            [(k, dump(v)) for k, v in d["run"].items()]
            + [(k, v) for k, v in d["stats"].items()]
            + [
                ("执行分布", dump(d["execution"])),
                ("评分分布", dump(d.get("assessments", {}))),
                ("失败类型（可多选）", dump(d["failure_types"])),
            ],
        )
        yield (
            name + "指标",
            ["版本", "规则", "有效数", "平均分", "状态"],
            [
                (k, v["kind"], v["n"], v["mean"], dump(v["states"]))
                for k, v in d["metrics"].items()
            ],
        )
        yield (
            name + "用例",
            [
                "名称",
                "用例结果 ID",
                "执行",
                "评分",
                "轮次",
                "问题",
                "预期",
                "实际",
                "评分理由 / 分数",
                "Trace / Span",
                "轮次执行及错误",
            ],
            case_rows(d),
        )
        yield (
            name + "快照",
            ["字段", "值"],
            [(k, dump(v)) for k, v in d["snapshot"].items()],
        )


def case_rows(d):
    for c in d["cases"]:
        plan = c["plan"]
        turns = {t["turn_id"]: t for t in c["turns"]}
        qs = plan.get("turns", [])
        refs = plan.get("references") or []
        for i in sorted(set(turns) | set(range(1, len(qs) + 1))) or [1]:
            t = turns.get(i, {})
            yield [
                plan.get("name"),
                c["id"],
                c["execution"],
                c["assessment"],
                i,
                qs[i - 1] if 0 < i <= len(qs) else None,
                refs[i - 1] if 0 < i <= len(refs) else None,
                t.get("output"),
                dump(t.get("scores", [])),
                dump(t.get("trace")),
                dump(
                    {
                        k: t.get(k)
                        for k in ("execution", "error", "evidence", "duration_ms")
                    }
                ),
            ]


def excel(r):
    out = BytesIO()
    book = xlsxwriter.Workbook(
        out, {"in_memory": True, "strings_to_urls": False, "strings_to_formulas": False}
    )
    h = book.add_format({"bg_color": "#244C50", "font_color": "white", "bold": True})
    for title, cols, items in sections(r):
        sh = book.add_worksheet(title)
        sh.freeze_panes(1, 1)
        sh.set_column(0, len(cols) - 1, 26)
        sh.write_row(0, 0, cols, h)
        row = 1
        for values in items:
            parts = [
                [v[j : j + 15000] for j in range(0, len(v), 15000)]
                if isinstance(v, str) and len(v) > 15000
                else [v]
                for v in values
            ]
            for record in zip_longest(*parts):
                for i, v in enumerate(record):
                    if isinstance(v, str):
                        sh.write_string(row, i, v)
                    elif v is not None:
                        sh.write(row, i, v)
                row += 1
        sh.autofilter(0, 0, max(1, row - 1), len(cols) - 1)
    book.close()
    return out.getvalue()


def pdf(r):
    out = BytesIO()
    c = Canvas(out, pagesize=(595, 842))
    font = "ReportCJK"
    path = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/simhei.ttf"
    if font not in pdfmetrics.getRegisteredFontNames():
        if path.is_file():
            pdfmetrics.registerFont(TTFont(font, str(path)))
        else:
            font = "STSong-Light"
            pdfmetrics.registerFont(UnicodeCIDFont(font))
    title = "实验对比报告" if r["kind"] == "comparison" else "任务评测报告"
    c.setTitle(title)
    y = 0

    def page():
        nonlocal y
        if y != 0:
            c.showPage()
        c.setFillColorRGB(0.14, 0.29, 0.31)
        c.setFont(font, 17)
        c.drawString(40, 795, title)
        c.setFont(font, 9)
        c.drawRightString(550, 795, "AI 评测中台  /  " + str(c.getPageNumber()))
        y = 763

    page()
    overview = r["left"] if r["kind"] == "comparison" else r

    def rate(value):
        return "—" if value is None else f"{value:.1%}"

    st = overview["stats"]
    c.setFont(font, 11)
    for line in [
        f"{'基线' if r['kind'] == 'comparison' else '任务'}：{overview['snapshot'].get('target', {}).get('name', '未知对象')}  /  {overview['run']['source']}",
        f"有效通过率 {rate(st['pass_rate'])}     有效覆盖率 {rate(st['coverage'])}     质量失败 {st['failed']} / 计划 {st['planned']}",
    ]:
        c.drawString(40, y, line)
        y -= 20
    if r["kind"] == "comparison":
        st = r["right"]["stats"]
        c.drawString(
            40,
            y,
            f"候选：有效通过率 {rate(st['pass_rate'])}     有效覆盖率 {rate(st['coverage'])}",
        )
        y -= 20
    y -= 10
    for section, cols, items in sections(r):
        if y < 100:
            page()
        c.setFont(font, 13)
        c.drawString(40, y, section)
        y -= 20
        for values in items:
            for key, v in (
                [(values[0], values[1])]
                if cols in (["项目", "结果"], ["字段", "值"])
                else zip(cols, values)
            ):
                if v is None:
                    v = "—"
                lines = (key + "：" + str(v)).splitlines() or [""]
                c.setFont(font, 9)
                for line in lines:
                    for chunk in textwrap.wrap(
                        line, 52, replace_whitespace=False, drop_whitespace=False
                    ) or [""]:
                        if y < 45:
                            page()
                            c.setFont(font, 9)
                        c.drawString(44, y, chunk)
                        y -= 13
            y -= 5
        y -= 12
    c.save()
    return out.getvalue()
