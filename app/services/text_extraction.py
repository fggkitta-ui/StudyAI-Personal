"""文档文本提取：根据文件类型把已保存的文件解析成纯文本。

解析逻辑独立成 service，路由只负责权限校验、定位文件、调用解析、写库。
"""

from pathlib import Path

from docx import Document as DocxDocument
from docx.table import Table as DocxTable
from pypdf import PdfReader
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.db.enums import FileType


class TextExtractionError(Exception):
    """文档文本提取失败（不支持的类型 / 文件损坏 / 无法解析）。"""


# 与上传扩展名白名单保持一致：允许上传的文件类型都必须可以解析。
SUPPORTED_TYPES = {
    FileType.PDF,
    FileType.PPTX,
    FileType.DOCX,
    FileType.MARKDOWN,
    FileType.TEXT,
}


def extract_text(file_type: FileType, path: Path) -> str:
    """解析文件为纯文本。不支持的类型或解析失败时抛 TextExtractionError。"""
    if file_type not in SUPPORTED_TYPES:
        raise TextExtractionError(f"暂不支持解析该文件类型：{file_type.value}")

    try:
        if file_type == FileType.PDF:
            return _extract_pdf(path)
        if file_type == FileType.PPTX:
            return _extract_pptx(path)
        if file_type == FileType.DOCX:
            return _extract_docx(path)
        return _extract_text_file(path)
    except TextExtractionError:
        raise
    except Exception as exc:
        # 保留原始异常链（from exc），不吞掉异常。
        raise TextExtractionError(f"解析 {file_type.value} 文件失败") from exc


def _extract_pdf(path: Path) -> str:
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_pptx(path: Path) -> str:
    presentation = Presentation(str(path))
    lines: list[str] = []
    for slide in presentation.slides:
        for shape in slide.shapes:
            _collect_pptx_shape_text(shape, lines)
    return "\n".join(lines)


def _collect_table_lines(table, lines: list[str]) -> None:
    """按行收集表格文字，单元格用制表符分隔；空行跳过。"""
    for row in table.rows:
        cells = [cell.text.strip() for cell in row.cells]
        if any(cells):
            lines.append("\t".join(cells))


def _collect_pptx_shape_text(shape, lines: list[str]) -> None:
    """收集文本框和表格文字；组合形状需要继续向下遍历。"""
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for child in shape.shapes:
            _collect_pptx_shape_text(child, lines)
        return

    if shape.has_text_frame:
        text = shape.text_frame.text.strip()
        if text:
            lines.append(text)

    if getattr(shape, "has_table", False):
        _collect_table_lines(shape.table, lines)


def _extract_docx(path: Path) -> str:
    document = DocxDocument(str(path))
    lines: list[str] = []
    # Word 的表格和段落是同级正文块；只遍历 paragraphs 会漏掉全部表格，
    # 并且无法保持“段落 -> 表格 -> 后续段落”的原始顺序。
    for block in document.iter_inner_content():
        if isinstance(block, DocxTable):
            _collect_table_lines(block, lines)
        else:
            lines.append(block.text)
    return "\n".join(lines)


def _extract_text_file(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")
