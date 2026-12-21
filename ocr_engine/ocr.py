import os
import re
import subprocess
import tempfile
from dataclasses import dataclass

from .ocr_preprocess import preprocess_for_ocr


@dataclass
class OcrResult:
    text: str
    engine: str
    detail: dict


def _load_pil():
    from PIL import Image

    return Image


def _load_tesseract():
    import pytesseract

    return pytesseract


_DEFAULT_DPI = 300


def _resolve_dpi(image, dpi=None):
    """Pick the resolution to tell Tesseract the image was scanned at.

    Tesseract sizes each page of its PDF from the image's pixel size divided
    by this DPI. Images rendered from a PDF arrive with no (or a 1x1) DPI, and
    the preprocessing round-trip can drop it too; Tesseract then assumes
    70 DPI and writes pages about four times too big (e.g. 36 x 47 inches for
    a letter page rendered at 300 DPI).
    """
    if dpi:
        try:
            dpi = int(dpi)
        except (TypeError, ValueError):
            dpi = None
    if not dpi:
        info_dpi = (getattr(image, "info", None) or {}).get("dpi")
        try:
            dpi = int(round(float(info_dpi[0]))) if info_dpi else None
        except (TypeError, ValueError, IndexError):
            dpi = None
    if not dpi or dpi < 70 or dpi > 2400:
        dpi = _DEFAULT_DPI
    return dpi


def run_tesseract(image, lang="eng", psm=6, oem=1, preprocess="standard", deskew=True, dpi=None):
    """Run Tesseract OCR on an image using a single subprocess call.

    Tesseract is invoked once with pdf+hocr+txt output types, producing all
    three artefacts in one process launch instead of three separate calls.
    This eliminates ~60% of the per-page subprocess overhead.

    Args:
        image: PIL Image object
        lang: Tesseract language code (default: eng)
        psm: Page segmentation mode (default: 6 — single uniform text block)
        oem: OCR engine mode (default: 1 — LSTM neural net only)
        preprocess: Preprocessing profile ("none", "standard", "aggressive")
        deskew: Whether to apply deskew correction (disable for digital PDFs)
        dpi: Resolution the image was rendered/scanned at (sets the PDF page size)

    Returns:
        OcrResult with extracted text
    """
    pytesseract = _load_tesseract()

    # Read the DPI before preprocessing, which can lose image.info
    dpi = _resolve_dpi(image, dpi)
    image = preprocess_for_ocr(image, profile=preprocess, deskew=deskew)

    # Resolve the configured tesseract binary path (respects pytesseract.pytesseract.tesseract_cmd)
    tesseract_cmd = getattr(pytesseract.pytesseract, "tesseract_cmd", "tesseract")

    with tempfile.TemporaryDirectory() as tmpdir:
        # TIFF is faster to encode than PNG and Tesseract reads it natively,
        # avoiding the PNG compression overhead (~30-40% I/O speedup per page).
        img_path = os.path.join(tmpdir, "input.tiff")
        out_base = os.path.join(tmpdir, "output")

        image.save(img_path, format="TIFF", dpi=(dpi, dpi))

        # Single subprocess: generate txt + pdf + hocr in one pass
        cmd = [
            tesseract_cmd, img_path, out_base,
            "-l", lang,
            "--oem", str(oem),
            "--psm", str(psm),
            "--dpi", str(dpi),
            "pdf", "hocr", "txt",
        ]
        subprocess.run(cmd, capture_output=True, check=False)

        # Read plain text
        txt_path = out_base + ".txt"
        text = ""
        if os.path.exists(txt_path):
            with open(txt_path, encoding="utf-8") as f:
                text = f.read().strip()

        # Read searchable PDF bytes
        pdf_path = out_base + ".pdf"
        pdf_bytes = None
        if os.path.exists(pdf_path):
            with open(pdf_path, "rb") as f:
                pdf_bytes = f.read()

        # Extract per-word confidence scores from HOCR
        hocr_path = out_base + ".hocr"
        avg_confidence = 0.0
        if os.path.exists(hocr_path):
            with open(hocr_path, encoding="utf-8") as f:
                hocr = f.read()
            confs = [int(m) for m in re.findall(r"x_wconf\s+(\d+)", hocr)]
            avg_confidence = sum(confs) / len(confs) if confs else 0.0

    detail = {"confidence": avg_confidence}
    if pdf_bytes:
        detail["tesseract_pdf"] = pdf_bytes

    return OcrResult(
        text=text,
        engine="tesseract",
        detail=detail,
    )


def open_image(path):
    Image = _load_pil()
    return Image.open(path)
