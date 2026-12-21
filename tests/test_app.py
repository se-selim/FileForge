"""Smoke tests: app wiring, NAS/Cloudflare settings and the main pipelines.

Pipeline tests need the system tools from the Docker image (tesseract,
ghostscript, poppler); run them inside the container, see deploy/nas/README.md.
"""
import io
import os
import shutil

import pytest

from conftest import make_pdf, make_text_png, wait_for_job

needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/", "/docs", "/about", "/privacy", "/terms", "/robots.txt", "/sitemap.xml"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200


def test_security_headers(client):
    r = client.get("/healthz")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_client_ip_prefers_cloudflare_header(flask_app):
    import app as app_module

    with flask_app.test_request_context("/", headers={"CF-Connecting-IP": "203.0.113.7"},
                                        environ_base={"REMOTE_ADDR": "172.17.0.1"}):
        assert app_module._client_ip() == "203.0.113.7"
    with flask_app.test_request_context("/", environ_base={"REMOTE_ADDR": "172.17.0.1"}):
        assert app_module._client_ip() == "172.17.0.1"


def test_client_ip_ignores_header_when_untrusted(flask_app, monkeypatch):
    import app as app_module

    monkeypatch.setenv("TRUST_CLOUDFLARE", "0")
    with flask_app.test_request_context("/", headers={"CF-Connecting-IP": "203.0.113.7"},
                                        environ_base={"REMOTE_ADDR": "172.17.0.1"}):
        assert app_module._client_ip() == "172.17.0.1"


def test_request_size_cap_returns_json_413(client, flask_app):
    limit = flask_app.config["MAX_CONTENT_LENGTH"]
    flask_app.config["MAX_CONTENT_LENGTH"] = 1024
    try:
        r = client.post("/api/jobs", data={"file": (io.BytesIO(b"x" * 4096), "big.png")},
                        content_type="multipart/form-data")
        assert r.status_code == 413
        assert "error" in r.get_json()
    finally:
        flask_app.config["MAX_CONTENT_LENGTH"] = limit


def test_rejects_wrong_extension(client):
    r = client.post("/api/jobs", data={"file": (io.BytesIO(b"hello"), "notes.exe")},
                    content_type="multipart/form-data")
    assert r.status_code == 400


def _pdf_job(client, mode, files, **form):
    data = {"pdf_mode": mode, **form}
    data["files"] = [(io.BytesIO(content), name) for name, content in files]
    r = client.post("/api/pdf-jobs", data=data, content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    return wait_for_job(client, body["job_id"], body["access_token"])


@pytest.mark.parametrize("mode,extra", [
    ("compress", {}),
    ("rotate", {"rotate_degrees": "90"}),
    ("watermark", {"watermark_text": "DRAFT"}),
    ("page_numbers", {}),
    ("protect", {"password": "s3cret"}),
    ("metadata", {"meta_title": "Test"}),
    ("split", {}),
    ("repair", {}),
    ("extract", {"page_range": "1-2"}),
    ("delete", {"page_range": "2"}),
    ("rearrange", {"page_order": "3,1,2"}),
    ("crop", {"crop_left": "10", "crop_top": "10"}),
    ("change_page_size", {"page_size": "a4"}),
    ("n_up", {"pages_per_sheet": "2"}),
    ("halve_pages", {}),
    ("flatten", {}),
    ("remove_metadata", {}),
    ("optimize", {}),
    ("redact", {"redact_patterns": "test"}),
    ("to_images", {}),
    ("pdf_to_pdfa", {}),
    ("pdf_to_html", {}),
])
def test_pdf_tools(client, mode, extra):
    job = _pdf_job(client, mode, [("in.pdf", make_pdf(3))], **extra)
    assert job["status"] == "completed", job


def test_pdf_merge(client):
    job = _pdf_job(client, "merge", [("a.pdf", make_pdf(1)), ("b.pdf", make_pdf(2))])
    assert job["status"] == "completed", job


@pytest.mark.parametrize("mode", ["overlay", "compare"])
def test_pdf_two_file_tools(client, mode):
    job = _pdf_job(client, mode, [("a.pdf", make_pdf(2)), ("b.pdf", make_pdf(2, "Other"))])
    assert job["status"] == "completed", job


def test_pdf_protect_then_unlock(client):
    job = _pdf_job(client, "unlock", [("in.pdf", _encrypted_pdf("pw"))], password="pw")
    assert job["status"] == "completed", job


def _encrypted_pdf(password):
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(make_pdf(1))).pages:
        writer.add_page(page)
    writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@needs_tesseract
def test_ocr_image_job(client):
    r = client.post("/api/jobs", data={"file": (io.BytesIO(make_text_png()), "scan.png"), "job_type": "ocr",
                                       "mode": "ocr"},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job
    result = client.get(f"/api/jobs/{body['job_id']}/result?token={body['access_token']}")
    assert result.status_code == 200
    assert "FILEFORGE" in result.get_data(as_text=True).upper()


@needs_tesseract
def test_ocr_scanned_pdf_job(client):
    from PIL import Image

    img = Image.open(io.BytesIO(make_text_png("SCANNED PAGE"))).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PDF")
    r = client.post("/api/jobs", data={"file": (io.BytesIO(buf.getvalue()), "scan.pdf"), "job_type": "ocr",
                                       "mode": "ocr"},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job


def test_image_convert_job(client):
    r = client.post("/api/jobs", data={"file": (io.BytesIO(make_text_png()), "pic.png"), "job_type": "image",
                                       "output_format": "webp"},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job


def test_document_convert_job(client):
    r = client.post("/api/jobs", data={"file": (io.BytesIO(b"# Title\n\nHello **world**\n"), "doc.md"),
                                       "job_type": "document", "output_format": "html"},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job


def _scanned_letter_pdf(text="SEARCHABLE OCR PAGE", pages=2):
    """A letter-size 'scan': image-only pages at 300 DPI, no text layer."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 72)
    except OSError:
        font = ImageFont.load_default(size=72)
    images = []
    for i in range(pages):
        img = Image.new("RGB", (2550, 3300), "white")
        ImageDraw.Draw(img).text((200, 300), f"{text} {i + 1}", fill="black", font=font)
        images.append(img)
    buf = io.BytesIO()
    images[0].save(buf, format="PDF", save_all=True, append_images=images[1:], resolution=300)
    return buf.getvalue()


def _random_key_header():
    import base64

    return {"X-Encryption-Key": base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")}


@needs_tesseract
@pytest.mark.parametrize("mode", ["ocr", "both"])
def test_ocr_pdf_download_is_searchable_letter_size(client, mode):
    from pypdf import PdfReader

    headers = _random_key_header()  # the browser always sends one over HTTPS
    r = client.post("/api/jobs", data={"file": (io.BytesIO(_scanned_letter_pdf()), "scan.pdf"),
                                       "job_type": "ocr", "mode": mode},
                    content_type="multipart/form-data", headers=headers)
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job

    d = client.get(f"/api/jobs/{body['job_id']}/download/pdf?token={body['access_token']}", headers=headers)
    assert d.status_code == 200, d.get_data(as_text=True)
    assert d.mimetype == "application/pdf"
    assert "scan_OCR.pdf" in d.headers["Content-Disposition"]
    reader = PdfReader(io.BytesIO(d.data))
    assert len(reader.pages) == 2
    for number, page in enumerate(reader.pages, start=1):
        # Text layer present...
        assert f"PAGE {number}" in page.extract_text().upper()
        # ...and the page is letter size (612 x 792 pt), not 4x too big.
        assert abs(float(page.mediabox.width) - 612) < 2
        assert abs(float(page.mediabox.height) - 792) < 2


@needs_tesseract
def test_ocr_downloads_work_from_another_tab(client):
    """A results page opened in a new tab sends a different sessionStorage key."""
    r = client.post("/api/jobs", data={"file": (io.BytesIO(_scanned_letter_pdf(pages=1)), "scan.pdf"),
                                       "job_type": "ocr", "mode": "both"},
                    content_type="multipart/form-data", headers=_random_key_header())
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job
    other_tab = _random_key_header()
    for fmt in ("txt", "json", "pdf"):
        d = client.get(f"/api/jobs/{body['job_id']}/download/{fmt}?token={body['access_token']}", headers=other_tab)
        assert d.status_code == 200, (fmt, d.get_data(as_text=True))


def test_text_only_mode_explains_missing_pdf(client):
    r = client.post("/api/jobs", data={"file": (io.BytesIO(make_pdf(pages=1)), "doc.pdf"),
                                       "job_type": "ocr", "mode": "text"},
                    content_type="multipart/form-data")
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"])
    assert job["status"] == "completed", job
    d = client.get(f"/api/jobs/{body['job_id']}/download/pdf?token={body['access_token']}")
    assert d.status_code == 404
    assert "Text Extraction Only" in d.get_json()["error"]
    page = client.get(f"/results/{body['job_id']}?token={body['access_token']}").get_data(as_text=True)
    assert "/download/pdf" not in page
    assert "Text Extraction Only" in page


def test_completed_status_waits_for_encryption():
    import app as app_module

    class Store:
        def __init__(self):
            self.updates = []

        def update_job(self, job_id, **fields):
            self.updates.append(fields)

    store = Store()
    deferred = app_module._DeferredCompletionStore(store, "job-1")
    deferred.update_job("job-1", status="completed", pdf_path="/x.pdf", progress=100)
    assert store.updates == [{"pdf_path": "/x.pdf", "progress": 100}]
    deferred.release()
    assert store.updates[-1] == {"status": "completed"}

    store.updates.clear()
    deferred.update_job("job-1", status="completed")
    deferred.fail("boom")
    deferred.release()
    assert store.updates == [{"status": "failed", "error": "boom"}]


def test_download_refuses_unfinished_job(client):
    import sqlite3

    from ocr_engine.config import Settings

    r = client.post("/api/jobs", data={"file": (io.BytesIO(make_pdf(pages=1)), "doc.pdf"),
                                       "job_type": "ocr", "mode": "text"},
                    content_type="multipart/form-data")
    body = r.get_json()
    wait_for_job(client, body["job_id"], body["access_token"])
    # Put it back to "running": downloads must be refused, not half-served.
    with sqlite3.connect(Settings().db_path) as conn:
        conn.execute("update jobs set status='running' where id=?", (body["job_id"],))
    d = client.get(f"/api/jobs/{body['job_id']}/download/pdf?token={body['access_token']}")
    assert d.status_code == 409


def test_resolve_dpi():
    from PIL import Image

    from ocr_engine.ocr import _resolve_dpi

    img = Image.new("L", (10, 10))
    assert _resolve_dpi(img, 200) == 200
    assert _resolve_dpi(img) == 300            # no DPI info
    img.info["dpi"] = (1, 1)                   # what PDF renders often carry
    assert _resolve_dpi(img) == 300
    img.info["dpi"] = (150.0, 150.0)
    assert _resolve_dpi(img) == 150


@needs_tesseract
def test_ocr_many_pages_keep_order_and_text(client):
    """More pages than the in-flight window: every page arrives, in order."""
    from pypdf import PdfReader

    r = client.post("/api/jobs", data={"file": (io.BytesIO(_scanned_letter_pdf("ORDER CHECK", pages=12)), "long.pdf"),
                                       "job_type": "ocr", "mode": "both", "dpi": "150"},
                    content_type="multipart/form-data")
    body = r.get_json()
    job = wait_for_job(client, body["job_id"], body["access_token"], timeout=300)
    assert job["status"] == "completed", job
    d = client.get(f"/api/jobs/{body['job_id']}/download/pdf?token={body['access_token']}")
    assert d.status_code == 200
    reader = PdfReader(io.BytesIO(d.data))
    assert len(reader.pages) == 12
    for number, page in enumerate(reader.pages, start=1):
        assert f"CHECK {number}" in page.extract_text().upper().replace("\n", " ")


def test_ocr_pdf_uses_tesseract_pages_when_images_released(tmp_path):
    """Page images are freed once Tesseract's page PDF exists."""
    from pypdf import PdfReader
    from reportlab.pdfgen import canvas

    from ocr_engine.pdf_output import write_ocr_pdf_from_images

    page_pdfs = []
    for i in range(3):
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(612, 792))
        c.drawString(72, 700, f"tesseract page {i + 1}")
        c.showPage()
        c.save()
        page_pdfs.append(buf.getvalue())
    out = tmp_path / "out.pdf"
    write_ocr_pdf_from_images(str(out), "t", [None, None, None], ["a", "b", "c"], page_pdfs)
    reader = PdfReader(str(out))
    assert [p.extract_text().strip() for p in reader.pages] == [f"tesseract page {i}" for i in (1, 2, 3)]
