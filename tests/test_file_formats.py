"""2026-12-05 Jimmy：平台要能识别不同形态的文件（图片、CAD、PDF、Office 等）。"""
import io
from pathlib import Path

from PIL import Image

from app.extract.run import READABLE, extract

SAMPLES = Path(__file__).parent / "fixtures" / "samples"
CAD = SAMPLES / "cad_screenshot_dark.png"


def found(r):
    return {f["field"]: f["value"] for f in r["fields"]}


def test_other_image_formats(tmp_path):
    """BMP / TIFF / WEBP / 手机 HEIC 和 PNG 读到的一样。"""
    import pillow_heif

    pillow_heif.register_heif_opener()
    img = Image.open(CAD).convert("RGB")
    for ext, fmt in (("bmp", "BMP"), ("tif", "TIFF"), ("webp", "WEBP"), ("heic", "HEIF")):
        path = tmp_path / f"shot.{ext}"
        img.save(path, fmt, **({"quality": 95} if fmt in ("WEBP", "HEIF") else {}))
        r = extract(path, ext, tmp_path, f"derived/{ext}", None)
        assert found(r) == {"width_mm": 3840, "height_mm": 2240, "pixel_pitch_mm": 2.5}, ext


def test_word_text_tables_and_pasted_cad_screenshot(tmp_path):
    from docx import Document

    doc = Document()
    doc.add_paragraph("Lobby LED wall, P2.5 indoor")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "亮度要求 Brightness (nits)", "800"
    doc.add_picture(str(CAD))
    path = tmp_path / "brief.docx"
    doc.save(path)
    r = extract(path, "docx", tmp_path, "derived/1", None)
    assert found(r) == {"pixel_pitch_mm": 2.5, "environment": "indoor", "brightness_required_nits": 800,
                        "width_mm": 3840, "height_mm": 2240}
    assert r["method"] == "text_layer" and r["grade"] == "A"
    assert any("image1.png · 文字识别" in f["location"] for f in r["fields"])


def test_powerpoint_text_and_tables(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "LED screen W4480 x H2560"
    shape = slide.shapes.add_table(1, 2, Inches(1), Inches(2), Inches(4), Inches(1))
    shape.table.cell(0, 0).text, shape.table.cell(0, 1).text = "点间距 Pixel pitch (mm)", "2.5"
    path = tmp_path / "deck.pptx"
    prs.save(path)
    r = extract(path, "pptx", tmp_path, "derived/1", None)
    assert found(r) == {"width_mm": 4480, "height_mm": 2560, "pixel_pitch_mm": 2.5}


def test_csv_and_txt(tmp_path):
    csv = tmp_path / "needs.csv"
    csv.write_bytes("屏宽 Screen width (mm),4480\n屏高 Screen height (mm),2560\n".encode("gbk"))
    assert found(extract(csv, "csv", tmp_path, "derived/1", None)) == {"width_mm": 4480, "height_mm": 2560}
    txt = tmp_path / "email.txt"
    txt.write_text("Hi, the wall is W4480 x H2560, P2.5 indoor.", encoding="utf-8")
    assert found(extract(txt, "txt", tmp_path, "derived/2", None)) == {
        "width_mm": 4480, "height_mm": 2560, "pixel_pitch_mm": 2.5, "environment": "indoor"}


def test_server_import_reads_the_same_types():
    from app.server_import import TYPES

    assert TYPES == set(READABLE) >= {"jpg", "png", "heic", "pdf", "dwg", "dxf", "xlsx", "xls", "docx", "pptx", "csv", "txt"}
