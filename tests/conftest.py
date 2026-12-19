import io
import os
import sys
import time

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("OCR_CACHE_ENABLED", "0")
os.environ.setdefault("TRUST_CLOUDFLARE", "1")
os.environ.setdefault("MAIL_WORKER", "0")


@pytest.fixture(scope="session")
def flask_app():
    import app as app_module

    application = app_module.app
    application.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    for limiter in application.extensions.get("limiter", set()):
        limiter.enabled = False
    return application


@pytest.fixture()
def client(flask_app):
    return flask_app.test_client()


def make_pdf(pages=2, text="FileForge test page"):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for i in range(pages):
        c.setFont("Helvetica", 28)
        c.drawString(72, 700, f"{text} {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def make_text_png(text="HELLO FILEFORGE"):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 64)
    except OSError:
        font = ImageFont.load_default(size=64)
    draw.text((30, 60), text, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def wait_for_job(client, job_id, token, timeout=120):
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}?token={token}").get_json()
        if job and job.get("status") in ("completed", "failed", "cancelled", "error"):
            return job
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} did not finish: {job}")
