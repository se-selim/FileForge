import copy
import glob as _glob
import io
import logging
import os
import shutil
import subprocess
import tempfile
import zipfile

from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas

logger = logging.getLogger(__name__)


def merge_pdfs(paths, output_path):
    writer = PdfWriter()
    for path in paths:
        reader = PdfReader(path)
        for page in reader.pages:
            writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def split_pdf(path, output_dir, job_id):
    reader = PdfReader(path)
    output_paths = []
    for i, page in enumerate(reader.pages, start=1):
        writer = PdfWriter()
        writer.add_page(page)
        out_path = os.path.join(output_dir, f"{job_id}_page_{i}.pdf")
        with open(out_path, "wb") as f:
            writer.write(f)
        output_paths.append(out_path)
    return output_paths


def compress_pdf(path, output_path):
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    # Compress after all pages are added
    for page in writer.pages:
        page.compress_content_streams()
    writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def rotate_pdf(path, output_path, degrees=90):
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        page.rotate(int(degrees))
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def extract_pages(path, output_path, page_range):
    """Extract specific pages. page_range is a string like '1,3,5-8'."""
    reader = PdfReader(path)
    total = len(reader.pages)
    indices = _parse_page_range(page_range, total)
    if not indices:
        raise ValueError(f"No valid pages in range '{page_range}' (document has {total} pages)")
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx])
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def delete_pages(path, output_path, page_range):
    """Delete specific pages. page_range is a string like '1,3,5-8'."""
    reader = PdfReader(path)
    total = len(reader.pages)
    to_delete = set(_parse_page_range(page_range, total))
    if not to_delete:
        raise ValueError(f"No valid pages in range '{page_range}' (document has {total} pages)")
    writer = PdfWriter()
    for i, page in enumerate(reader.pages):
        if i not in to_delete:
            writer.add_page(page)
    if len(writer.pages) == 0:
        raise ValueError("Cannot delete all pages from a PDF")
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def add_watermark(path, output_path, text="WATERMARK", opacity=0.3, font_size=60, rotation=45):
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        page_width = float(page.mediabox.width)
        page_height = float(page.mediabox.height)
        watermark_pdf = _create_watermark_page(text, page_width, page_height, opacity, font_size, rotation)
        watermark_reader = PdfReader(watermark_pdf)
        page.merge_page(watermark_reader.pages[0])
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def protect_pdf(path, output_path, password):
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def unlock_pdf(path, output_path, password):
    reader = PdfReader(path)
    if reader.is_encrypted:
        if not reader.decrypt(password):
            raise ValueError("Incorrect password")
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def pdf_to_images(path, output_dir, job_id, fmt="png", dpi=200):
    from pdf2image import convert_from_path

    images = convert_from_path(path, dpi=dpi, fmt=fmt)
    output_paths = []
    for i, img in enumerate(images, start=1):
        out_path = os.path.join(output_dir, f"{job_id}_page_{i}.{fmt}")
        img.save(out_path, fmt.upper())
        output_paths.append(out_path)
    return output_paths


def images_to_pdf(image_paths, output_path):
    if not image_paths:
        raise ValueError("No images provided")
    imgs = []
    for p in image_paths:
        img = Image.open(p)
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[3])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        imgs.append(img)
    first = imgs[0]
    rest = imgs[1:] if len(imgs) > 1 else []
    first.save(output_path, "PDF", save_all=True, append_images=rest, resolution=150)
    return output_path


def add_page_numbers(path, output_path, position="bottom-center", start_num=1, font_size=12):
    reader = PdfReader(path)
    writer = PdfWriter()
    total = len(reader.pages)
    for i, page in enumerate(reader.pages):
        page_width = float(page.mediabox.width)
        page_height = float(page.mediabox.height)
        num = start_num + i
        overlay_pdf = _create_page_number_overlay(num, total, page_width, page_height, position, font_size)
        overlay_reader = PdfReader(overlay_pdf)
        page.merge_page(overlay_reader.pages[0])
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def edit_metadata(path, output_path, title=None, author=None, subject=None, keywords=None):
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    metadata = {}
    if title is not None:
        metadata["/Title"] = title
    if author is not None:
        metadata["/Author"] = author
    if subject is not None:
        metadata["/Subject"] = subject
    if keywords is not None:
        metadata["/Keywords"] = keywords
    if metadata:
        writer.add_metadata(metadata)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


# ── New PDF Manipulation Functions ───────────────────────────────

def rearrange_pages(path: str, output_path: str, page_order: str) -> str:
    """Reorder pages. page_order is a comma-separated list of 1-based page numbers."""
    reader = PdfReader(path)
    total = len(reader.pages)
    indices = []
    for p in page_order.split(","):
        p = p.strip()
        if p.isdigit():
            idx = int(p) - 1
            if 0 <= idx < total:
                indices.append(idx)
    if not indices:
        raise ValueError(f"No valid page numbers in order '{page_order}'")
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx])
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def crop_pdf(path: str, output_path: str, left: float = 0, right: float = 0,
             top: float = 0, bottom: float = 0) -> str:
    """Crop pages by removing margins (values in PDF points, 72 pt = 1 inch)."""
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        box = page.mediabox
        x0 = float(box.left)
        y0 = float(box.bottom)
        x1 = float(box.right)
        y1 = float(box.top)
        new_x0 = x0 + left
        new_y0 = y0 + bottom
        new_x1 = x1 - right
        new_y1 = y1 - top
        if new_x0 >= new_x1 or new_y0 >= new_y1:
            raise ValueError("Crop margins exceed page dimensions")
        page.mediabox.left = new_x0
        page.mediabox.bottom = new_y0
        page.mediabox.right = new_x1
        page.mediabox.top = new_y1
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def flatten_pdf(path: str, output_path: str) -> str:
    """Flatten PDF form fields so they cannot be edited."""
    gs_cmd = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if gs_cmd:
        result = subprocess.run(
            [gs_cmd, "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite",
             "-dFIXEDMEDIA", f"-sOutputFile={output_path}", path],
            capture_output=True, timeout=120,
        )
        if result.returncode == 0 and os.path.exists(output_path):
            return output_path
    # Fallback: pypdf — strips AcroForm interaction layer; form content streams remain
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    try:
        if "/AcroForm" in writer._root_object:
            del writer._root_object["/AcroForm"]
    except Exception:
        pass
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def remove_metadata(path: str, output_path: str) -> str:
    """Strip all metadata and XMP streams from a PDF."""
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.add_metadata({})
    try:
        if "/Metadata" in writer._root_object:
            del writer._root_object["/Metadata"]
    except Exception:
        pass
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def optimize_pdf(path: str, output_path: str) -> str:
    """Optimize PDF — compress content streams and remove redundant objects."""
    gs_cmd = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if gs_cmd:
        result = subprocess.run(
            [gs_cmd, "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite",
             "-dCompatibilityLevel=1.4", "-dPDFSETTINGS=/ebook",
             f"-sOutputFile={output_path}", path],
            capture_output=True, timeout=120,
        )
        if result.returncode == 0 and os.path.exists(output_path):
            return output_path
    # Fallback: pypdf compression
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    for page in writer.pages:
        page.compress_content_streams()
    writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


_PAGE_SIZES = {
    "a0": (2383.94, 3370.39),
    "a1": (1683.78, 2383.94),
    "a2": (1190.55, 1683.78),
    "a3": (841.89, 1190.55),
    "a4": (595.28, 841.89),
    "a5": (419.53, 595.28),
    "b4": (728.50, 1031.81),
    "b5": (515.91, 728.50),
    "letter": (612.0, 792.0),
    "legal": (612.0, 1008.0),
    "tabloid": (792.0, 1224.0),
    "executive": (522.0, 756.0),
}


def change_page_size(path: str, output_path: str, page_size: str = "a4") -> str:
    """Re-render all pages at a new page size (scales content to fit)."""
    from pdf2image import convert_from_path
    from PIL import Image as PILImage

    size_key = page_size.lower()
    if size_key not in _PAGE_SIZES:
        raise ValueError(f"Unknown page size '{page_size}'. Choose from: {', '.join(_PAGE_SIZES)}")
    new_w_pt, new_h_pt = _PAGE_SIZES[size_key]
    dpi = 150
    new_w_px = int(new_w_pt / 72 * dpi)
    new_h_px = int(new_h_pt / 72 * dpi)
    images = convert_from_path(path, dpi=dpi)
    resized = [img.resize((new_w_px, new_h_px), PILImage.LANCZOS) for img in images]
    if not resized:
        raise ValueError("No pages found in PDF")
    resized[0].save(output_path, "PDF", save_all=True, append_images=resized[1:], resolution=dpi)
    return output_path


def n_up_pdf(path: str, output_path: str, pages_per_sheet: int = 2,
             orientation: str = "portrait") -> str:
    """Combine multiple pages per output sheet (N-up layout)."""
    from pdf2image import convert_from_path
    from PIL import Image as PILImage

    images = convert_from_path(path, dpi=150)
    if not images:
        raise ValueError("Could not render PDF pages")

    layout_map = {2: (1, 2), 4: (2, 2), 6: (2, 3), 8: (2, 4), 9: (3, 3)}
    cols, rows = layout_map.get(pages_per_sheet, (2, 2))
    if pages_per_sheet not in layout_map:
        pages_per_sheet = 4

    dpi = 150
    sheet_w_px = int(595.28 / 72 * dpi)
    sheet_h_px = int(841.89 / 72 * dpi)
    if orientation == "landscape":
        sheet_w_px, sheet_h_px = sheet_h_px, sheet_w_px

    cell_w = sheet_w_px // cols
    cell_h = sheet_h_px // rows
    output_images = []
    for sheet_start in range(0, len(images), pages_per_sheet):
        sheet = PILImage.new("RGB", (sheet_w_px, sheet_h_px), (255, 255, 255))
        for i in range(pages_per_sheet):
            page_idx = sheet_start + i
            if page_idx >= len(images):
                break
            col = i % cols
            row = i // cols
            img_resized = images[page_idx].resize((cell_w, cell_h), PILImage.LANCZOS)
            sheet.paste(img_resized, (col * cell_w, row * cell_h))
        output_images.append(sheet)
    if not output_images:
        raise ValueError("No output sheets generated")
    output_images[0].save(output_path, "PDF", save_all=True,
                          append_images=output_images[1:], resolution=dpi)
    return output_path


def halve_pages(path: str, output_path: str, direction: str = "vertical") -> str:
    """Cut each page in half, producing a PDF with double the page count.

    direction='vertical'   → left half, then right half per original page
    direction='horizontal' → top half, then bottom half per original page
    """
    reader = PdfReader(path)
    writer = PdfWriter()
    for page in reader.pages:
        x0 = float(page.mediabox.left)
        y0 = float(page.mediabox.bottom)
        x1 = float(page.mediabox.right)
        y1 = float(page.mediabox.top)
        mid_x = (x0 + x1) / 2
        mid_y = (y0 + y1) / 2
        if direction == "vertical":
            p1 = copy.deepcopy(page)
            p1.mediabox.right = mid_x
            writer.add_page(p1)
            p2 = copy.deepcopy(page)
            p2.mediabox.left = mid_x
            writer.add_page(p2)
        else:
            p1 = copy.deepcopy(page)
            p1.mediabox.bottom = mid_y
            writer.add_page(p1)
            p2 = copy.deepcopy(page)
            p2.mediabox.top = mid_y
            writer.add_page(p2)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def overlay_pdfs(base_path: str, overlay_path: str, output_path: str,
                 repeat_overlay: bool = True) -> str:
    """Stamp/overlay one PDF onto another (e.g. combine with a digital paper background).

    If repeat_overlay is True the overlay pages cycle to cover all base pages.
    """
    base_reader = PdfReader(base_path)
    overlay_reader = PdfReader(overlay_path)
    writer = PdfWriter()
    overlay_pages = overlay_reader.pages
    n_overlay = len(overlay_pages)
    for i, page in enumerate(base_reader.pages):
        ov_idx = (i % n_overlay) if repeat_overlay else min(i, n_overlay - 1)
        page.merge_page(overlay_pages[ov_idx])
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def compare_pdfs(path1: str, path2: str, output_path: str) -> str:
    """Produce a colour-coded diff PDF showing text differences between two PDFs."""
    import difflib

    def _extract_lines(path):
        reader = PdfReader(path)
        lines = []
        for i, page in enumerate(reader.pages, start=1):
            for line in (page.extract_text() or "").splitlines():
                lines.append(f"[P{i}] {line}")
        return lines

    lines1 = _extract_lines(path1)
    lines2 = _extract_lines(path2)
    diff = list(difflib.unified_diff(
        lines1, lines2,
        fromfile=os.path.basename(path1),
        tofile=os.path.basename(path2),
        lineterm="",
    ))
    if not diff:
        diff = ["No text differences found — files appear identical."]

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595.28, 841.89))
    c.setFont("Courier", 8)
    page_w = 595.28
    margin = 36
    y = 820
    line_h = 11
    max_w = int((page_w - 2 * margin) / (8 * 0.55))

    for raw_line in diff:
        chunks = [raw_line[i:i + max_w] for i in range(0, max(1, len(raw_line)), max_w)]
        for chunk in chunks:
            if y < 50:
                c.showPage()
                c.setFont("Courier", 8)
                y = 820
            if chunk.startswith("+"):
                c.setFillColorRGB(0, 0.55, 0)
            elif chunk.startswith("-"):
                c.setFillColorRGB(0.8, 0, 0)
            elif chunk.startswith("@@"):
                c.setFillColorRGB(0, 0, 0.7)
            else:
                c.setFillColorRGB(0, 0, 0)
            c.drawString(margin, y, chunk)
            y -= line_h
    c.save()
    buf.seek(0)
    with open(output_path, "wb") as f:
        f.write(buf.read())
    return output_path


def extract_images_from_pdf(path: str, output_dir: str, job_id: str) -> list:
    """Extract all embedded images from a PDF. Returns list of saved image paths."""
    reader = PdfReader(path)
    output_paths = []
    img_count = 0
    for page_num, page in enumerate(reader.pages, start=1):
        resources = page.get("/Resources")
        if not resources:
            continue
        xobjects = resources.get("/XObject")
        if not xobjects:
            continue
        for name in list(xobjects.keys()):
            obj_ref = xobjects[name]
            obj = obj_ref.get_object() if hasattr(obj_ref, "get_object") else obj_ref
            if obj.get("/Subtype") != "/Image":
                continue
            img_count += 1
            filters = obj.get("/Filter")
            if filters in ("/DCTDecode", ["/DCTDecode"]):
                ext = "jpg"
            elif filters in ("/JPXDecode", ["/JPXDecode"]):
                ext = "jp2"
            else:
                ext = "png"
            out_path = os.path.join(output_dir, f"{job_id}_img_p{page_num}_{img_count}.{ext}")
            try:
                data = obj.data
                if ext == "jpg":
                    with open(out_path, "wb") as f:
                        f.write(data)
                else:
                    from PIL import Image as PILImage
                    width = int(obj.get("/Width", 0))
                    height = int(obj.get("/Height", 0))
                    cs = obj.get("/ColorSpace", "/DeviceRGB")
                    mode = "CMYK" if cs == "/DeviceCMYK" else ("L" if cs == "/DeviceGray" else "RGB")
                    if width and height:
                        img = PILImage.frombytes(mode, (width, height), data)
                        img.save(out_path)
                    else:
                        continue
                output_paths.append(out_path)
            except Exception as exc:
                logger.warning("Failed to extract image %s on page %d: %s", name, page_num, exc)
    return output_paths


def repair_pdf(path: str, output_path: str) -> str:
    """Attempt to repair a damaged or corrupt PDF."""
    # Ghostscript approach (most reliable)
    gs_cmd = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if gs_cmd:
        result = subprocess.run(
            [gs_cmd, "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite",
             f"-sOutputFile={output_path}", path],
            capture_output=True, timeout=180,
        )
        if result.returncode == 0 and os.path.exists(output_path):
            return output_path
    # pikepdf approach
    try:
        import pikepdf
        with pikepdf.open(path, suppress_warnings=True) as pdf:
            pdf.save(output_path)
        return output_path
    except ImportError:
        pass
    except Exception as exc:
        logger.warning("pikepdf repair attempt failed: %s", exc)
    # Fallback: pypdf lenient reader
    reader = PdfReader(path, strict=False)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def convert_to_pdfa(path: str, output_path: str) -> str:
    """Convert a PDF to PDF/A (ISO archival format) using Ghostscript."""
    gs_cmd = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if not gs_cmd:
        raise RuntimeError(
            "Ghostscript is required for PDF/A conversion. "
            "Install it with: apt-get install ghostscript  or  brew install ghostscript"
        )
    cmd = [
        gs_cmd, "-dBATCH", "-dNOPAUSE", "-dNOOUTERSAVE",
        "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.4",
        "-dPDFA=1", "-dPDFACompatibilityPolicy=1",
        f"-sOutputFile={output_path}",
    ]
    pdfa_def = _find_pdfa_def()
    if pdfa_def:
        cmd.append(pdfa_def)
    cmd.append(path)
    result = subprocess.run(cmd, capture_output=True, timeout=180)
    if result.returncode != 0 or not os.path.exists(output_path):
        raise RuntimeError(
            f"Ghostscript PDF/A conversion failed: {result.stderr.decode(errors='replace')}"
        )
    return output_path


def _find_pdfa_def() -> str:
    """Locate the PDFA_def.ps file distributed with Ghostscript."""
    patterns = [
        "/usr/share/ghostscript/*/lib/PDFA_def.ps",
        "/usr/local/share/ghostscript/*/lib/PDFA_def.ps",
        "/opt/homebrew/share/ghostscript/*/lib/PDFA_def.ps",
        "/opt/homebrew/Cellar/ghostscript/*/share/ghostscript/*/lib/PDFA_def.ps",
    ]
    for pattern in patterns:
        matches = _glob.glob(pattern)
        if matches:
            return matches[-1]
    return None


def redact_pdf(path: str, output_path: str, patterns: str = "") -> str:
    """Redact text matching given patterns (comma-separated search strings).

    Draws opaque black rectangles over lines containing any of the patterns.
    Note: requires pypdf to extract text positions; accuracy depends on PDF structure.
    """
    import re

    reader = PdfReader(path)
    writer = PdfWriter()
    search_terms = [p.strip() for p in patterns.split(",") if p.strip()]
    if not search_terms:
        for page in reader.pages:
            writer.add_page(page)
        with open(output_path, "wb") as f:
            writer.write(f)
        return output_path

    combined_re = re.compile("|".join(re.escape(t) for t in search_terms), re.IGNORECASE)
    for page in reader.pages:
        page_w = float(page.mediabox.width)
        page_h = float(page.mediabox.height)
        text = page.extract_text() or ""
        if combined_re.search(text):
            overlay = _create_redaction_overlay(text, combined_re, page_w, page_h)
            if overlay:
                page.merge_page(PdfReader(overlay).pages[0])
        writer.add_page(page)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


def _create_redaction_overlay(text: str, pattern, width: float, height: float):
    """Build a PDF overlay with black bars over matched text lines."""
    lines = text.splitlines()
    if not lines:
        return None
    line_h = height / len(lines)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    c.setFillColorRGB(0, 0, 0)
    c.setStrokeColorRGB(0, 0, 0)
    for i, line in enumerate(lines):
        if pattern.search(line):
            y = height - (i + 1) * line_h
            c.rect(0, y, width, line_h, fill=1, stroke=0)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def pdf_to_html(path: str, output_path: str) -> str:
    """Convert a PDF to HTML by extracting its text with page structure."""
    reader = PdfReader(path)
    parts = [
        "<!DOCTYPE html>",
        "<html><head><meta charset='utf-8'><title>PDF Export</title>",
        "<style>",
        "body{font-family:sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;}",
        ".page{margin-bottom:2em;padding:1.5em;border:1px solid #ddd;border-radius:6px;}",
        ".page-label{color:#999;font-size:0.8em;text-transform:uppercase;letter-spacing:.05em;"
        "margin-bottom:.75em;}",
        "p{margin:.5em 0;line-height:1.6;}",
        "</style></head><body>",
    ]
    for i, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        parts.append(f"<div class='page'>")
        parts.append(f"<div class='page-label'>Page {i}</div>")
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        if paragraphs:
            for para in paragraphs:
                escaped = para.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                parts.append(f"<p>{escaped}</p>")
        else:
            parts.append("<p><em>(no extractable text on this page)</em></p>")
        parts.append("</div>")
    parts.append("</body></html>")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return output_path


def webpage_to_pdf(url: str, output_path: str) -> str:
    """Convert a webpage URL to PDF.

    Tries weasyprint → wkhtmltopdf → chromium/chrome in order.
    Raises RuntimeError if none are available.
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are supported")

    # weasyprint
    try:
        import weasyprint
        weasyprint.HTML(url=url).write_pdf(output_path)
        return output_path
    except ImportError:
        pass

    # wkhtmltopdf
    wk = shutil.which("wkhtmltopdf")
    if wk:
        result = subprocess.run(
            [wk, "--quiet", url, output_path],
            capture_output=True, timeout=60,
        )
        if result.returncode == 0 and os.path.exists(output_path):
            return output_path

    # Chromium / Chrome headless
    for name in ("chromium-browser", "chromium", "google-chrome", "google-chrome-stable"):
        chrome = shutil.which(name)
        if chrome:
            result = subprocess.run(
                [chrome, "--headless", "--disable-gpu", "--no-sandbox",
                 f"--print-to-pdf={output_path}", url],
                capture_output=True, timeout=60,
            )
            if result.returncode == 0 and os.path.exists(output_path):
                return output_path

    raise RuntimeError(
        "No webpage-to-PDF renderer found. Install weasyprint, wkhtmltopdf, or chromium."
    )


def pdf_to_office(path: str, output_path: str, fmt: str = "docx") -> str:
    """Convert a PDF to an Office format (docx, xlsx, pptx, odt, html, rtf) via LibreOffice."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError(
            "LibreOffice is required for PDF-to-Office conversion. "
            "Install it with: apt-get install libreoffice  or  brew install --cask libreoffice"
        )
    valid_fmts = {"docx", "xlsx", "pptx", "odt", "ods", "odp", "rtf", "html", "txt"}
    if fmt not in valid_fmts:
        raise ValueError(f"Unsupported output format '{fmt}'")
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [soffice, "--headless", "--infilter=writer_pdf_import",
             "--convert-to", fmt, "--outdir", tmpdir, path],
            capture_output=True, timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"LibreOffice conversion failed: {result.stderr.decode(errors='replace')}"
            )
        base = os.path.splitext(os.path.basename(path))[0]
        matches = _glob.glob(os.path.join(tmpdir, f"{base}.{fmt}"))
        if not matches:
            matches = _glob.glob(os.path.join(tmpdir, f"*.{fmt}"))
        if not matches:
            raise RuntimeError("LibreOffice produced no output file")
        shutil.copy2(matches[0], output_path)
    return output_path


def office_to_pdf(path: str, output_path: str) -> str:
    """Convert an Office document (docx, xlsx, pptx, odt, etc.) to PDF via LibreOffice."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        # Fallback: pypandoc for supported formats
        import pypandoc
        ext = os.path.splitext(path)[1].lower()
        pandoc_in = {
            ".docx": "docx", ".doc": "doc", ".odt": "odt",
            ".rtf": "rtf", ".md": "markdown", ".html": "html",
            ".epub": "epub", ".txt": "markdown",
        }.get(ext)
        if pandoc_in:
            pypandoc.convert_file(path, "pdf", outputfile=output_path)
            return output_path
        raise RuntimeError(
            "LibreOffice is required for this conversion. "
            "Install it with: apt-get install libreoffice  or  brew install --cask libreoffice"
        )
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmpdir, path],
            capture_output=True, timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"LibreOffice conversion failed: {result.stderr.decode(errors='replace')}"
            )
        base = os.path.splitext(os.path.basename(path))[0]
        matches = _glob.glob(os.path.join(tmpdir, f"{base}.pdf"))
        if not matches:
            matches = _glob.glob(os.path.join(tmpdir, "*.pdf"))
        if not matches:
            raise RuntimeError("LibreOffice produced no PDF output")
        shutil.copy2(matches[0], output_path)
    return output_path


# ── Helpers ──────────────────────────────────────────────────────

def _parse_page_range(page_range, total):
    """Parse a page range string like '1,3,5-8' into 0-based indices."""
    indices = []
    for part in page_range.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            start = max(1, int(start.strip()))
            end = min(total, int(end.strip()))
            indices.extend(range(start - 1, end))
        else:
            page_num = int(part)
            if 1 <= page_num <= total:
                indices.append(page_num - 1)
    # Deduplicate while preserving order
    seen = set()
    result = []
    for idx in indices:
        if idx not in seen:
            seen.add(idx)
            result.append(idx)
    return result


def _create_watermark_page(text, width, height, opacity, font_size, rotation):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    c.saveState()
    c.setFont("Helvetica-Bold", font_size)
    c.setFillAlpha(opacity)
    c.setFillColorRGB(0.5, 0.5, 0.5)
    c.translate(width / 2, height / 2)
    c.rotate(rotation)
    c.drawCentredString(0, 0, text)
    c.restoreState()
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def _create_page_number_overlay(page_num, total_pages, width, height, position, font_size):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    text = f"{page_num} / {total_pages}"
    c.setFont("Helvetica", font_size)
    margin = 36  # 0.5 inch
    if position == "bottom-center":
        c.drawCentredString(width / 2, margin, text)
    elif position == "bottom-left":
        c.drawString(margin, margin, text)
    elif position == "bottom-right":
        c.drawRightString(width - margin, margin, text)
    elif position == "top-center":
        c.drawCentredString(width / 2, height - margin, text)
    elif position == "top-left":
        c.drawString(margin, height - margin, text)
    elif position == "top-right":
        c.drawRightString(width - margin, height - margin, text)
    else:
        c.drawCentredString(width / 2, margin, text)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


# ── Job Dispatcher ───────────────────────────────────────────────

def process_pdf_job(job_id, file_paths, options, settings, job_store):
    try:
        job_store.update_job(job_id, status="running", progress=0)
        pdf_mode = options.get("pdf_mode", "merge")

        if pdf_mode == "merge":
            output_path = os.path.join(settings.result_dir, f"{job_id}_merged.pdf")
            merge_pdfs(file_paths, output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "split":
            page_paths = split_pdf(file_paths[0], settings.result_dir, job_id)
            zip_path = os.path.join(settings.result_dir, f"{job_id}_split.zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in page_paths:
                    zf.write(p, os.path.basename(p))
            for p in page_paths:
                os.remove(p)
            job_store.update_job(job_id, status="completed", pdf_path=zip_path, progress=100)

        elif pdf_mode == "compress":
            output_path = os.path.join(settings.result_dir, f"{job_id}_compressed.pdf")
            compress_pdf(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "rotate":
            degrees = int(options.get("rotate_degrees", 90))
            output_path = os.path.join(settings.result_dir, f"{job_id}_rotated.pdf")
            rotate_pdf(file_paths[0], output_path, degrees)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "extract":
            page_range = options.get("page_range", "1")
            output_path = os.path.join(settings.result_dir, f"{job_id}_extracted.pdf")
            extract_pages(file_paths[0], output_path, page_range)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "delete":
            page_range = options.get("page_range", "1")
            output_path = os.path.join(settings.result_dir, f"{job_id}_trimmed.pdf")
            delete_pages(file_paths[0], output_path, page_range)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "watermark":
            text = options.get("watermark_text", "WATERMARK")
            opacity = float(options.get("watermark_opacity", 0.3))
            font_size = int(options.get("watermark_font_size", 60))
            rotation = int(options.get("watermark_rotation", 45))
            output_path = os.path.join(settings.result_dir, f"{job_id}_watermarked.pdf")
            add_watermark(file_paths[0], output_path, text, opacity, font_size, rotation)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "protect":
            password = options.get("password", "")
            if not password:
                job_store.update_job(job_id, status="failed", error="Password is required", progress=100)
                return
            output_path = os.path.join(settings.result_dir, f"{job_id}_protected.pdf")
            protect_pdf(file_paths[0], output_path, password)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "unlock":
            password = options.get("password", "")
            if not password:
                job_store.update_job(job_id, status="failed", error="Password is required", progress=100)
                return
            output_path = os.path.join(settings.result_dir, f"{job_id}_unlocked.pdf")
            unlock_pdf(file_paths[0], output_path, password)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "to_images":
            fmt = options.get("image_format", "png")
            dpi = int(options.get("dpi", 200))
            img_paths = pdf_to_images(file_paths[0], settings.result_dir, job_id, fmt, dpi)
            zip_path = os.path.join(settings.result_dir, f"{job_id}_images.zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in img_paths:
                    zf.write(p, os.path.basename(p))
            for p in img_paths:
                os.remove(p)
            job_store.update_job(job_id, status="completed", pdf_path=zip_path, progress=100)

        elif pdf_mode == "from_images":
            output_path = os.path.join(settings.result_dir, f"{job_id}_combined.pdf")
            images_to_pdf(file_paths, output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "page_numbers":
            position = options.get("number_position", "bottom-center")
            start_num = int(options.get("start_number", 1))
            output_path = os.path.join(settings.result_dir, f"{job_id}_numbered.pdf")
            add_page_numbers(file_paths[0], output_path, position, start_num)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "metadata":
            title = options.get("meta_title") or None
            author = options.get("meta_author") or None
            subject = options.get("meta_subject") or None
            keywords = options.get("meta_keywords") or None
            output_path = os.path.join(settings.result_dir, f"{job_id}_metadata.pdf")
            edit_metadata(file_paths[0], output_path, title, author, subject, keywords)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "rearrange":
            page_order = options.get("page_order", "")
            output_path = os.path.join(settings.result_dir, f"{job_id}_rearranged.pdf")
            rearrange_pages(file_paths[0], output_path, page_order)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "crop":
            left = float(options.get("crop_left", 0))
            right = float(options.get("crop_right", 0))
            top = float(options.get("crop_top", 0))
            bottom = float(options.get("crop_bottom", 0))
            output_path = os.path.join(settings.result_dir, f"{job_id}_cropped.pdf")
            crop_pdf(file_paths[0], output_path, left, right, top, bottom)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "flatten":
            output_path = os.path.join(settings.result_dir, f"{job_id}_flat.pdf")
            flatten_pdf(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "remove_metadata":
            output_path = os.path.join(settings.result_dir, f"{job_id}_clean.pdf")
            remove_metadata(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "optimize":
            output_path = os.path.join(settings.result_dir, f"{job_id}_optimized.pdf")
            optimize_pdf(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "change_page_size":
            page_size = options.get("page_size", "a4")
            output_path = os.path.join(settings.result_dir, f"{job_id}_resized.pdf")
            change_page_size(file_paths[0], output_path, page_size)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "n_up":
            pps = int(options.get("pages_per_sheet", 2))
            orientation = options.get("orientation", "portrait")
            output_path = os.path.join(settings.result_dir, f"{job_id}_nup.pdf")
            n_up_pdf(file_paths[0], output_path, pps, orientation)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "halve_pages":
            direction = options.get("halve_direction", "vertical")
            output_path = os.path.join(settings.result_dir, f"{job_id}_halved.pdf")
            halve_pages(file_paths[0], output_path, direction)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "overlay":
            if len(file_paths) < 2:
                job_store.update_job(job_id, status="failed",
                                     error="Overlay requires exactly 2 PDF files", progress=100)
                return
            repeat = options.get("repeat_overlay", "true").lower() != "false"
            output_path = os.path.join(settings.result_dir, f"{job_id}_overlay.pdf")
            overlay_pdfs(file_paths[0], file_paths[1], output_path, repeat)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "compare":
            if len(file_paths) < 2:
                job_store.update_job(job_id, status="failed",
                                     error="Compare requires exactly 2 PDF files", progress=100)
                return
            output_path = os.path.join(settings.result_dir, f"{job_id}_diff.pdf")
            compare_pdfs(file_paths[0], file_paths[1], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "extract_images":
            img_paths = extract_images_from_pdf(file_paths[0], settings.result_dir, job_id)
            if not img_paths:
                job_store.update_job(job_id, status="failed",
                                     error="No embedded images found in PDF", progress=100)
                return
            zip_path = os.path.join(settings.result_dir, f"{job_id}_images.zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in img_paths:
                    zf.write(p, os.path.basename(p))
            for p in img_paths:
                try:
                    os.remove(p)
                except OSError:
                    pass
            job_store.update_job(job_id, status="completed", pdf_path=zip_path, progress=100)

        elif pdf_mode == "repair":
            output_path = os.path.join(settings.result_dir, f"{job_id}_repaired.pdf")
            repair_pdf(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "pdf_to_pdfa":
            output_path = os.path.join(settings.result_dir, f"{job_id}_pdfa.pdf")
            convert_to_pdfa(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "redact":
            patterns = options.get("redact_patterns", "")
            output_path = os.path.join(settings.result_dir, f"{job_id}_redacted.pdf")
            redact_pdf(file_paths[0], output_path, patterns)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "pdf_to_html":
            output_path = os.path.join(settings.result_dir, f"{job_id}_export.html")
            pdf_to_html(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", document_path=output_path, progress=100)

        elif pdf_mode == "pdf_to_word":
            output_path = os.path.join(settings.result_dir, f"{job_id}_export.docx")
            pdf_to_office(file_paths[0], output_path, "docx")
            job_store.update_job(job_id, status="completed", document_path=output_path, progress=100)

        elif pdf_mode == "pdf_to_excel":
            output_path = os.path.join(settings.result_dir, f"{job_id}_export.xlsx")
            pdf_to_office(file_paths[0], output_path, "xlsx")
            job_store.update_job(job_id, status="completed", document_path=output_path, progress=100)

        elif pdf_mode == "pdf_to_ppt":
            output_path = os.path.join(settings.result_dir, f"{job_id}_export.pptx")
            pdf_to_office(file_paths[0], output_path, "pptx")
            job_store.update_job(job_id, status="completed", document_path=output_path, progress=100)

        elif pdf_mode == "webpage_to_pdf":
            url = options.get("url", "")
            if not url:
                job_store.update_job(job_id, status="failed", error="URL is required", progress=100)
                return
            output_path = os.path.join(settings.result_dir, f"{job_id}_webpage.pdf")
            webpage_to_pdf(url, output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        elif pdf_mode == "office_to_pdf":
            output_path = os.path.join(settings.result_dir, f"{job_id}_converted.pdf")
            office_to_pdf(file_paths[0], output_path)
            job_store.update_job(job_id, status="completed", pdf_path=output_path, progress=100)

        else:
            job_store.update_job(job_id, status="failed", error=f"Unknown pdf_mode: {pdf_mode}", progress=100)
    except Exception as exc:
        logger.error("PDF job %s failed: %s", job_id, exc, exc_info=True)
        job_store.update_job(job_id, status="failed", error=str(exc), progress=100)
