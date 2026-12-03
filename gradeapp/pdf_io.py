"""PDF 导出蓝图（Excel 导入 + PDF 导出的交付形态）。

- ``/score/courses/<id>/export-pdf``  课程成绩表 PDF（admin 全部 / teacher 仅自授）
- ``/score/my-scores/export-pdf``     学生本人成绩单 PDF（仅本人）

数据口径与 Excel 导出**完全一致**（同一份 ``score_map`` / ``course.weighted_total``）：
- 课程成绩表：序号 / 学号 / 姓名 / 班级 / 平时 / 期中 / 期末 / 总评（三类成绩不齐总评留白）；
- 成绩单：按学期分组的课程 × 考核类型矩阵 + 总评 + 汇总行。

实现要点：
- PDF 生成用 fpdf2（纯 Python）；中文从系统字体目录探测（黑体 / 等线 / 微软雅黑），
  全部缺失时报清晰错误而不是输出乱码；
- ``Content-Disposition`` 的中文文件名按 RFC 5987 编码（同 excel_io，HTTP 头只能 latin-1）；
- 行级校验复用 ``guard_course_access()``。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from urllib.parse import quote

from flask import Blueprint, Response, g
from fpdf import FPDF
from fpdf.fonts import FontFace
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .decorators import guard_course_access, login_required, role_required
from .extensions import db
from .models import EXAM_TYPES, Course, Enrollment, Score
from .score import _transcript_groups_for

bp = Blueprint("pdf", __name__, url_prefix="/score")

#: 系统常见中文字体候选（按优先级探测；均为本机已安装的常规字体）
FONT_CANDIDATES: tuple[str, ...] = (
    r"C:\Windows\Fonts\simhei.ttf",       # 黑体（Windows）
    r"C:\Windows\Fonts\Deng.ttf",         # 等线（Windows）
    r"C:\Windows\Fonts\msyh.ttc",         # 微软雅黑（Windows）
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",   # Linux 常见
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)

BRAND_NAME = "杭电计算机学院学生成绩管理系统"
TOTAL_HINT = "空白表示该项成绩未录入；总评 = 平时×占比 + 期中×占比 + 期末×占比（三类成绩齐全才计算）"


def _cjk_font_path() -> str:
    """探测可用的中文字体；找不到时抛 RuntimeError（避免输出乱码 PDF）。"""
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            return path
    raise RuntimeError(
        "未找到可用的中文字体（已探测 " + "、".join(FONT_CANDIDATES) + "），无法生成 PDF。"
        "请在系统里安装任一候选字体后重试。"
    )


class GradePDF(FPDF):
    """带品牌页眉与页脚的成绩 PDF。"""

    def __init__(self, title: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self._doc_title = title
        self.exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        self.set_margins(15, 16, 15)
        self.set_auto_page_break(auto=True, margin=18)
        self.add_font("CJK", style="", fname=_cjk_font_path())
        self.add_font("CJK", style="B", fname=_cjk_font_path())  # 黑体无独立粗体文件，同字体渲染
        self.set_title(title)

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font("CJK", "", 8.5)
        self.set_text_color(120, 130, 145)
        self.cell(0, 6, f"{BRAND_NAME} · {self._doc_title}", align="L")
        self.ln(8)

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("CJK", "", 8.5)
        self.set_text_color(120, 130, 145)
        self.cell(0, 6, f"{BRAND_NAME} · 导出时间 {self.exported_at}", align="L")
        self.cell(0, 6, f"第 {self.page_no()} / {{nb}} 页", align="R")


def _heading_style() -> FontFace:
    """表头样式：深蓝底 + 白字 + 加粗。"""
    return FontFace(family="CJK", emphasis="BOLD", size_pt=9.5,
                    fill_color=(29, 78, 216), color=(255, 255, 255))


def _pdf_response(data: bytes, filename: str) -> Response:
    """打包 PDF 下载响应。中文文件名按 RFC 5987 编码（HTTP 头只能 latin-1）。"""
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    encoded = quote(f"{filename}_{timestamp}.pdf", safe="")
    return Response(
        data,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=grade-export.pdf; filename*=UTF-8''{encoded}",
        },
    )


def _brand_block(pdf: GradePDF, title: str, meta_lines: list[tuple[str, str]]) -> None:
    """首页标题块：系统品牌 + 文档标题 + 信息行 + 口径说明。"""
    pdf.add_page()
    pdf.set_font("CJK", "B", 16)
    pdf.set_text_color(20, 42, 82)
    pdf.cell(0, 10, BRAND_NAME, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("CJK", "", 13)
    pdf.cell(0, 9, title, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    pdf.set_font("CJK", "", 9.5)
    pdf.set_text_color(68, 79, 94)
    for label, value in meta_lines:
        pdf.cell(0, 6.2, f"{label}：{value}", align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    pdf.set_font("CJK", "", 8.5)
    pdf.set_text_color(120, 130, 145)
    pdf.multi_cell(0, 5, TOTAL_HINT)
    pdf.ln(1.5)


def _fmt_number(value: float | None) -> str:
    """成绩 / 总评单元格：整数去掉小数点，缺值留白。"""
    if value is None:
        return ""
    return f"{value:g}"


# --------------------------------------------------------------------------- #
# 课程成绩表 PDF（admin 全部 / teacher 仅自授）
# --------------------------------------------------------------------------- #
@bp.get("/courses/<int:course_id>/export-pdf")
@role_required("admin", "teacher")
@login_required
def export_course_pdf(course_id: int):
    """导出一门课程的成绩表 PDF（含总评，口径与 Excel 导出一致）。"""
    course = db.get_or_404(Course, course_id)
    if denial := guard_course_access(course):
        return denial

    enrollments = db.session.scalars(
        select(Enrollment)
        .options(selectinload(Enrollment.student))
        .where(Enrollment.course_id == course.id)
        .order_by(Enrollment.student_id)
    ).all()
    score_map = {
        (s.enrollment_id, s.exam_type): s
        for s in db.session.scalars(
            select(Score).join(Enrollment, Score.enrollment_id == Enrollment.id).where(Enrollment.course_id == course.id)
        ).all()
    }

    pdf = GradePDF(title=f"成绩表 · {course.code} {course.name}")
    _brand_block(pdf, f"成绩表：{course.name}（{course.code}）", [
        ("开课学期", course.semester),
        ("授课教师", course.teacher.name if course.teacher else "待安排"),
        ("学分 / 学时", f"{course.credit:g} / {course.hours}"),
        ("选课人数", f"{len(enrollments)} 人"),
        ("导出人", f"{g.user.real_name}（{'管理员' if g.user.role == 'admin' else '教师'}）"),
    ])

    headers = ["序号", "学号", "姓名", "班级", *EXAM_TYPES, "总评"]
    with pdf.table(
        headings_style=_heading_style(),
        line_height=6.4,
        col_widths=[10, 26, 22, 30, 17, 17, 17, 17],
        padding=1.4,
    ) as table:
        head = table.row()
        for text in headers:
            head.cell(text)
        for index, e in enumerate(enrollments, start=1):
            student = e.student
            by_type = {
                exam_type: record.score
                for exam_type in EXAM_TYPES
                if (record := score_map.get((e.id, exam_type))) is not None
            }
            data_row = table.row()
            data_row.cell(str(index))
            data_row.cell(student.sno if student else "")
            data_row.cell(student.name if student else "")
            data_row.cell(student.class_name if student else "")
            for exam_type in EXAM_TYPES:
                record = score_map.get((e.id, exam_type))
                data_row.cell(_fmt_number(record.score) if record else "")
            data_row.cell(_fmt_number(course.weighted_total(by_type)))

    if not enrollments:
        pdf.ln(4)
        pdf.set_font("CJK", "", 10)
        pdf.cell(0, 8, "这门课还没有人选，名单为空。", align="C")

    return _pdf_response(bytes(pdf.output()), f"成绩表_{course.code}_{course.name}")


# --------------------------------------------------------------------------- #
# 学生本人成绩单 PDF（仅本人）
# --------------------------------------------------------------------------- #
@bp.get("/my-scores/export-pdf")
@role_required("student")
@login_required
def export_my_scores_pdf():
    """学生导出本人成绩单 PDF（按学期分组，含总评与汇总）。"""
    from flask import flash, redirect, url_for

    student = g.user.student
    if not student:
        flash("当前账号没有关联的学生档案，无法导出成绩单。", "error")
        return redirect(url_for("score.my_scores"))

    groups = _transcript_groups_for(student.id)
    course_total = sum(len(group["rows"]) for group in groups)
    graded_total = sum(1 for group in groups for row in group["rows"] if row["graded"])

    pdf = GradePDF(title=f"成绩单 · {student.name}")
    _brand_block(pdf, f"学生成绩单：{student.name}", [
        ("学号", student.sno),
        ("班级", student.class_name or "未分班"),
        ("修读情况", f"共 {course_total} 门课程，已出成绩 {graded_total} 门"),
        ("导出人", f"{student.name}（本人）"),
    ])

    headers = ["学期", "课程代码", "课程名称", "授课教师", "学分", *EXAM_TYPES, "总评"]
    with pdf.table(
        headings_style=_heading_style(),
        line_height=6.2,
        col_widths=[24, 22, 40, 22, 12, 14, 14, 14, 14],
        padding=1.3,
    ) as table:
        head = table.row()
        for text in headers:
            head.cell(text)
        for group in groups:
            for row in group["rows"]:
                course = row["course"]
                by_type = {s.exam_type: s.score for s in row["scores"]}
                total = course.weighted_total(by_type)
                data_row = table.row()
                data_row.cell(group["semester"])
                data_row.cell(course.code)
                data_row.cell(course.name)
                data_row.cell(course.teacher.name if course.teacher else "待安排")
                data_row.cell(f"{course.credit:g}")
                for exam_type in EXAM_TYPES:
                    data_row.cell(f"{by_type[exam_type]:g}" if exam_type in by_type else "")
                data_row.cell(f"{total:g}" if total is not None else "")
        if not groups:
            empty = table.row()
            empty.cell("还没有任何选课记录")
            for _ in headers[1:]:
                empty.cell("")

    return _pdf_response(bytes(pdf.output()), f"成绩单_{student.sno}_{student.name}")


__all__ = ["bp"]
