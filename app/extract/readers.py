"""在服务器上读客户文件：PDF 先读文字层，读不到再文字识别（OCR）；图片走 OCR；Excel 按栏名；DXF 读文字和尺寸标注；
DWG 先用免费的 ODA File Converter 转成 DXF 副本。原件只读，截图和转换结果都另存在 derived 目录。
PDF 和图片每页读完后再做一次尺寸线配对（单独的「6400mm」按位置当作屏宽 / 屏高候选，见 dimensions.py）。"""
import math
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from .dimensions import bracket_px, image_rects, pair
from .fields import find_in_text, label_field, parse_value, to_mm

MAX_PAGES = 30  # 文字层最多读前 30 页
MAX_OCR_PAGES = 5  # 扫描件最多识别前 5 页（CPU 上较慢）
MAX_SIDE_PX = 3000  # 送去识别的图片最长边

# PDF 页面渲染（pdfplumber 的 to_image 用的是 PDFium）不能在几个线程里同时跑：后台读上传的文件、资料库扫描、
# 标注页渲染页面同时进行时，服务器进程会崩溃（段错误）。所有页面渲染都排队过这一把锁。
RENDER_LOCK = threading.Lock()


def render_page(page, resolution: float):
    """把 PDF 页面（或裁剪后的一块）渲染成图片。"""
    with RENDER_LOCK:
        return page.to_image(resolution=resolution).original


_ocr = None


def ocr_lines(img) -> list[tuple[str, tuple[float, float, float, float]]]:
    """图片里的文字行：(文字, 外框)。识别模型第一次用时才加载。"""
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    import numpy as np
    result, _ = _ocr(np.array(img.convert("RGB")))
    lines = []
    for box, text, _score in result or []:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        lines.append((text, (min(xs), min(ys), max(xs), max(ys))))
    return lines


MIN_SIDE_PX = 1400  # 截图常常很小（字高十来个像素），先放大再识别


def _shrink(img):
    """送去识别前调大小：太大缩到 MAX_SIDE_PX，太小（微信 / QQ 截图）放大 2 倍。"""
    from PIL import Image

    scale = MAX_SIDE_PX / max(img.size)
    if scale < 1:
        return img.resize((int(img.width * scale), int(img.height * scale)))
    if max(img.size) < MIN_SIDE_PX:
        return img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    return img


class Collector:
    """收集一个文件里认出的字段，同字段同值只留第一条，截图存到 out_dir。"""

    def __init__(self, out_dir: Path, rel_dir: str):
        self.out_dir, self.rel_dir, self.fields, self.text = out_dir, rel_dir, [], []

    def line(self, text: str, ocr: bool, page=None, location="", crop=None):
        self.text.append(text)
        for field, value, conf, snippet in find_in_text(text, ocr):
            self.add(field, value, conf, page, location, snippet, crop)

    def dimensions(self, lines, rects, ocr: bool, page, location: str, crop):
        """尺寸线配对：OCR 读到的给 low，PDF 文字层读到的给 medium，都要在确认关逐项确认。
        2026-11-21：尺寸后面括号里写了像素数（「3200 [1280]」）时，点间距 = 尺寸 ÷ 像素数，作为 low 候选（待确定）；
        宽、高两个方向都要有、而且算出来一样才给（小截图会把括号里的数认错）。"""
        pitches = []
        for field, value, text, box in pair(lines, rects):
            self.add(field, value, "low" if ocr else "medium", page, f"{location} · 尺寸线", text,
                     lambda b=box: crop(b))
            if (px := bracket_px(text)) and 0.3 <= value / px <= 40:
                pitches.append((round(value / px, 3), f"{text}：{value} ÷ {px}", box))
        if len(pitches) >= 2 and len({p for p, _, _ in pitches}) == 1:  # 宽、高两个方向都算出同一个值才给
            value, snippet, box = pitches[0]
            self.add("pixel_pitch_mm", int(value) if float(value).is_integer() else value, "low", page,
                     f"{location} · 尺寸 ÷ 像素数", snippet, lambda b=box: crop(b))

    def fields_from_text(self) -> bool:
        """有没有不是文字识别读到的字段（Word / PPT：文字里读到的算「文本层」，只有图片里读到的算「文字识别」）。"""
        return any("文字识别" not in (f["location"] or "") for f in self.fields)

    def add(self, field, value, conf, page, location, snippet, crop=None):
        if any(f["field"] == field and f["value"] == value for f in self.fields):
            return
        path = None
        if crop is not None:
            name = f"crop-{len(self.fields) + 1}.png"
            crop().save(self.out_dir / name)
            path = f"{self.rel_dir}/{name}"
        self.fields.append({"field": field, "value": value, "confidence": conf, "page": page,
                            "location": location, "snippet": snippet[:300], "crop": path})


def read_pdf(path: Path, c: Collector) -> str:
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        pages = pdf.pages[:MAX_PAGES]
        if any((p.extract_text() or "").strip() for p in pages):
            for no, page in enumerate(pages, 1):
                def crop(b, p=page):
                    b = (max(b[0] - 6, 0), max(b[1] - 6, 0), min(b[2] + 6, p.width), min(b[3] + 6, p.height))
                    return render_page(p.crop(b), 150)
                lines = [(line["text"], (line["x0"], line["top"], line["x1"], line["bottom"]))
                         for line in page.extract_text_lines()]
                for text, box in lines:
                    c.line(text, ocr=False, page=no, location=f"p.{no}", crop=lambda b=box, f=crop: f(b))
                rects = [(r["x0"], r["top"], r["x1"], r["bottom"]) for r in page.rects]
                c.dimensions(lines, rects, ocr=False, page=no, location=f"p.{no}", crop=crop)
            return "text_layer"
        for no, page in enumerate(pdf.pages[:MAX_OCR_PAGES], 1):  # 扫描件：整页渲染后识别
            dpi = min(200, MAX_SIDE_PX / (max(page.width, page.height) / 72))
            img = render_page(page, dpi)
            _ocr_image(img, c, page=no)
        return "ocr"


def _ocr_image(img, c: Collector, page=None, where: str | None = None):
    img = _shrink(img)
    location = f"{where} · 文字识别" if where else f"p.{page} · 文字识别" if page else "文字识别"

    def crop(b):
        return img.crop((max(b[0] - 8, 0), max(b[1] - 8, 0), min(b[2] + 8, img.width), min(b[3] + 8, img.height)))

    lines = ocr_lines(img)
    for text, box in lines:
        c.line(text, ocr=True, page=page, location=location, crop=lambda b=box: crop(b))
    c.dimensions(lines, image_rects(img), ocr=True, page=page, location=location, crop=crop)


IMAGE_TYPES = ("jpg", "jpeg", "png", "bmp", "tif", "tiff", "webp", "gif", "heic", "heif")


def read_image(path: Path, c: Collector) -> str:
    from PIL import Image, ImageOps

    try:  # 手机照片 HEIC（iPhone 默认格式）
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except ImportError:
        pass
    with Image.open(path) as img:
        _ocr_image(ImageOps.exif_transpose(img).convert("RGB"), c)
    return "ocr"


def read_cells(c: Collector, title: str, rows: list[list]) -> None:
    """表格（Excel / Word 表格 / PPT 表格 / CSV）：栏名在左、值在右（或栏名在上、值在下），栏名认得就读，给 high。"""
    from openpyxl.utils import get_column_letter

    for r, row in enumerate(rows):
        for col, value in enumerate(row):
            if not isinstance(value, str) or not value.strip() or len(value) > 40:
                continue
            c.text.append(value)
            field = label_field(value)
            if field is None:
                continue
            right = [(r, k) for k in range(col + 1, col + 4)]
            below = [(r + 1, col)]
            for rr, kk in right + below:
                target = rows[rr][kk] if rr < len(rows) and kk < len(rows[rr]) else None
                if target not in (None, ""):
                    parsed = parse_value(field, target)
                    if parsed is not None:
                        c.add(field, parsed, "high", None, f"{title}!{get_column_letter(kk + 1)}{rr + 1}", f"{value}: {target}")
                        break


def read_excel(path: Path, c: Collector) -> str:
    """按栏名匹配：栏名在左、值在右（或栏名在上、值在下）。"""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True)
    for ws in wb.worksheets:
        if re.search(r"说明|readme|instruction", ws.title, re.I):  # 填写说明页（需求单模板）只给人看，里面的示例不读
            continue
        read_cells(c, ws.title, [list(row) for row in ws.iter_rows(max_row=200, max_col=30, values_only=True)])
    return "excel"


def read_xls(path: Path, c: Collector) -> str:
    """旧版 Excel（.xls，97–2003）。"""
    import xlrd

    book = xlrd.open_workbook(path, on_demand=True)
    try:
        for ws in book.sheets():
            if re.search(r"说明|readme|instruction", ws.name, re.I):
                continue
            read_cells(c, ws.name, [ws.row_values(r)[:30] for r in range(min(ws.nrows, 200))])
    finally:
        book.release_resources()
    return "excel"


def read_csv(path: Path, c: Collector) -> str:
    import csv

    raw = path.read_bytes()
    text = next((raw.decode(enc) for enc in ("utf-8-sig", "gbk") if _decodes(raw, enc)), raw.decode("latin-1"))
    read_cells(c, path.name, [row[:30] for row in list(csv.reader(text.splitlines()))[:200]])
    return "excel"


def read_txt(path: Path, c: Collector) -> str:
    """纯文字（邮件、聊天记录另存的 .txt）：逐行认。"""
    raw = path.read_bytes()[:200_000]
    text = next((raw.decode(enc) for enc in ("utf-8-sig", "gbk") if _decodes(raw, enc)), raw.decode("latin-1"))
    for no, line in enumerate(text.splitlines()[:2000], 1):
        if line.strip():
            c.line(line, ocr=False, location=f"第 {no} 行")
    return "text_layer"


def _decodes(raw: bytes, enc: str) -> bool:
    try:
        raw.decode(enc)
        return True
    except UnicodeDecodeError:
        return False


MAX_EMBEDDED = 10  # Word / PPT 里贴的图片（常见：CAD 截图、排布图）最多识别几张


def _embedded_images(path: Path, folder: str, c: Collector) -> bool:
    """Word / PPT 文件里贴的图片逐张文字识别（压缩包里的 media 文件夹）。识别过返回 True。"""
    import io
    import zipfile

    from PIL import Image

    done = 0
    with zipfile.ZipFile(path) as z:
        for name in sorted(n for n in z.namelist() if n.startswith(folder) and n.lower().endswith((".png", ".jpg", ".jpeg", ".bmp"))):
            if done >= MAX_EMBEDDED:
                break
            with Image.open(io.BytesIO(z.read(name))) as img:
                if img.width < 200 or img.height < 100:  # 图标、logo 不读
                    continue
                _ocr_image(img.convert("RGB"), c, where=name.rsplit("/", 1)[-1])
                done += 1
    return done > 0


def read_docx(path: Path, c: Collector) -> str:
    """Word：段落逐行认、表格按栏名读；贴进去的图片（CAD 截图等）再做文字识别。"""
    from docx import Document

    doc = Document(path)
    for p in doc.paragraphs:
        if p.text.strip():
            c.line(p.text, ocr=False, location="段落")
    for n, table in enumerate(doc.tables, 1):
        read_cells(c, f"表格 {n}", [[cell.text.strip() for cell in row.cells] for row in table.rows])
    return "ocr" if _embedded_images(path, "word/media/", c) and not c.fields_from_text() else "text_layer"


def read_pptx(path: Path, c: Collector) -> str:
    """PPT：每页文字框逐行认、表格按栏名读；贴进去的图片再做文字识别。"""
    from pptx import Presentation

    for no, slide in enumerate(Presentation(path).slides, 1):
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    line = "".join(r.text for r in para.runs)
                    if line.strip():
                        c.line(line, ocr=False, page=no, location=f"第 {no} 页")
            if getattr(shape, "has_table", False) and shape.has_table:
                read_cells(c, f"第 {no} 页表格", [[cell.text.strip() for cell in row.cells] for row in shape.table.rows])
    return "ocr" if _embedded_images(path, "ppt/media/", c) and not c.fields_from_text() else "text_layer"


DXF_UNIT_MM = {0: 1, 1: 25.4, 4: 1, 5: 10, 6: 1000}  # $INSUNITS：未设定按 mm 算


def read_dxf(path: Path, c: Collector) -> str:
    import ezdxf

    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    for e in msp.query("TEXT MTEXT"):
        text = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
        x, y = e.dxf.insert.x, e.dxf.insert.y
        c.line(text, ocr=False, location=f"{e.dxf.layer} · ({x:.0f}, {y:.0f})")
    # 尺寸标注（DIMENSION）：取实测值，横向的算屏宽候选、纵向的算屏高候选，各取最大的一个
    scale = DXF_UNIT_MM.get(doc.header.get("$INSUNITS", 0))
    found = {"width_mm": [], "height_mm": []}
    for d in msp.query("DIMENSION") if scale else []:
        side = _dim_side(d)
        value = side and to_mm(str(round(d.get_measurement() * scale)), "mm")
        if value:
            found[side].append((value, d.dxf.layer))
    for field, items in found.items():
        if items:
            value, layer = max(items)
            c.add(field, value, "medium", None, f"{layer} · 尺寸标注", f"DIMENSION {value}")
    return "dxf"


def _dim_side(d) -> str | None:
    """线性标注看角度，对齐标注看两个定义点的方向；角度、半径等其它标注不要。"""
    kind = d.dimtype & 7
    if kind == 0:
        angle = d.dxf.get("angle", 0) % 180
    elif kind == 1:
        p1, p2 = d.dxf.defpoint2, d.dxf.defpoint3
        angle = abs(math.degrees(math.atan2(p2.y - p1.y, p2.x - p1.x))) % 180
    else:
        return None
    return "width_mm" if min(angle, 180 - angle) < 10 else "height_mm" if abs(angle - 90) < 10 else None


def convert_dwg(path: Path, out_dir: Path, oda: str) -> Path:
    """ODA File Converter 只处理整个文件夹：把 DWG 复制到临时文件夹再转换，DXF 副本存到 out_dir。"""
    with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
        shutil.copy(path, Path(src) / "source.dwg")
        subprocess.run([oda, src, dst, "ACAD2018", "DXF", "0", "1", "*.DWG"], check=True, timeout=180,
                       capture_output=True)
        dxf = next(Path(dst).glob("*.dxf"))
        target = out_dir / "converted.dxf"
        shutil.copy(dxf, target)
        return target
