"""Smoke tests: app wiring, NAS/Cloudflare settings and the main pipelines.

Pipeline tests need the system tools from the Docker image (tesseract,
ghostscript, poppler); run them inside the container, see deploy/nas/README.md.
"""
import io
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
