import glob
import io
import json
import logging
import mimetypes
import os
import random
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from flask import Flask, Response, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from flask_compress import Compress
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from accounts import Accounts
from ocr_engine.audio_pipeline import process_audio_job
from ocr_engine.cache import OcrCache
from ocr_engine.cleanup import start_cleanup_thread
from ocr_engine.config import Settings
from ocr_engine.crypto import KeyStore, decrypt_file, encrypt_file, decrypt_to_tempfile, key_from_b64
from ocr_engine.document_pipeline import process_document_job
from ocr_engine.image_pipeline import process_image_job
from ocr_engine.jobs import JobStore
from ocr_engine.pdf_pipeline import process_pdf_job
from ocr_engine.pipeline import process_job
from ocr_engine.storage import ensure_dirs
from ocr_engine.video_pipeline import process_video_job

logger = logging.getLogger(__name__)


MIME_TO_EXT = {
    "application/pdf": {".pdf"},
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/gif": {".gif"},
    "image/bmp": {".bmp"},
    "image/tiff": {".tif", ".tiff"},
    "image/webp": {".webp"},
    "image/svg+xml": {".svg", ".svgz"},
    "image/x-icon": {".ico"},
    "audio/mpeg": {".mp3", ".mp2"},
    "audio/wav": {".wav"},
    "audio/x-wav": {".wav"},
    "audio/flac": {".flac"},
    "audio/ogg": {".ogg", ".oga", ".opus"},
    "audio/aac": {".aac"},
    "audio/mp4": {".m4a", ".m4b"},
    "video/mp4": {".mp4", ".m4v"},
    "video/x-matroska": {".mkv"},
    "video/webm": {".webm"},
    "video/x-msvideo": {".avi"},
    "video/quicktime": {".mov"},
    "text/html": {".html", ".htm"},
    "text/plain": {".txt", ".md", ".csv", ".tsv", ".rst"},
    "text/csv": {".csv"},
    "text/xml": {".xml", ".docbook"},
    "application/json": {".json"},
    "application/epub+zip": {".epub"},
    "application/rtf": {".rtf"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {".docx"},
    "application/vnd.oasis.opendocument.text": {".odt"},
}



class _DeferredCompletionStore:
    """Job-store wrapper that holds back a job's "completed" status.

    Every other update (progress, result paths, failures) goes straight
    through. Call release() to apply the held-back status, or fail() to mark
    the job failed instead.
    """

    def __init__(self, store, job_id):
        self._store = store
        self._job_id = job_id
        self._held = None

    def update_job(self, job_id, **fields):
        if job_id == self._job_id and fields.get("status") == "completed":
            fields = dict(fields)
            self._held = fields.pop("status")
        if fields:
            self._store.update_job(job_id, **fields)

    def fail(self, error):
        self._held = None
        self._store.update_job(self._job_id, status="failed", error=error)

    def release(self):
        if self._held:
            self._store.update_job(self._job_id, status=self._held)
            self._held = None

    def __getattr__(self, name):
        return getattr(self._store, name)

def _validate_magic(file_path, ext):
    """Validate file content matches its extension using magic bytes.
    Returns True if valid or if magic is unavailable, False if mismatch."""
    try:
        import magic
        detected_mime = magic.from_file(file_path, mime=True)
    except (ImportError, Exception):
        return True  # Skip validation if python-magic not available

    allowed_exts = MIME_TO_EXT.get(detected_mime)
    if allowed_exts is None:
        return True  # Unknown MIME type, allow
    return ext in allowed_exts


def _generate_captcha():
    """Return (question_str, answer_str) for a simple arithmetic captcha."""
    a = random.randint(2, 20)
    b = random.randint(1, 15)
    if random.random() < 0.5:
        return f"What is {a} + {b}?", str(a + b)
    # Always ensure non-negative result for subtraction
    hi, lo = max(a, b), min(a, b)
    return f"What is {hi} - {lo}?", str(hi - lo)


def _env_flag(name, default="0"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _client_ip():
    """Best-effort client IP for rate limiting.

    Behind a Cloudflare Tunnel every request reaches gunicorn from cloudflared,
    so request.remote_addr is the same for all visitors and one busy user would
    exhaust the limit for everyone. When TRUST_CLOUDFLARE=1, use the
    CF-Connecting-IP header that Cloudflare sets on every proxied request.
    Only enable it when the app port is reachable solely through the tunnel
    (the NAS compose binds it to 127.0.0.1), otherwise the header is spoofable.
    """
    if _env_flag("TRUST_CLOUDFLARE"):
        cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
        if cf_ip:
            return cf_ip
    return get_remote_address()


def create_app():
    app = Flask(__name__)
    # Number of reverse proxies in front of the app (Cloudflare edge + cloudflared
    # count as one hop for X-Forwarded-Proto/Host). Makes url_for(_external=True),
    # request.host_url (robots.txt) and request.is_secure reflect the public URL.
    proxy_hops = int(os.environ.get("TRUST_PROXY_HOPS", "0"))
    if proxy_hops > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxy_hops, x_proto=proxy_hops, x_host=proxy_hops)
    app.secret_key = os.environ.get("SECRET_KEY", "fileforge-dev-key-change-in-production")
    if os.environ.get("FLASK_ENV") == "production" and app.secret_key == "fileforge-dev-key-change-in-production":
        raise RuntimeError("SECRET_KEY must be set in production. Set the SECRET_KEY environment variable.")
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=int(os.environ.get("SESSION_DAYS", "30")))
    limiter = Limiter(_client_ip, app=app, storage_uri="memory://", default_limits=[])
    csrf = CSRFProtect(app)
    compress = Compress(app)
    settings = Settings()
    # Reject oversized request bodies before Flask buffers them to disk.
    # Multi-file PDF jobs can carry several files, so the per-request cap is
    # separate from the per-file MAX_FILE_MB check done in the handlers.
    # Cloudflare's free/pro plans cap uploads at 100 MB anyway.
    max_request_mb = int(os.environ.get("MAX_REQUEST_MB", str(max(settings.max_file_mb * 2, 100))))
    app.config["MAX_CONTENT_LENGTH"] = max_request_mb * 1024 * 1024
    if _env_flag("SESSION_COOKIE_SECURE", "1" if os.environ.get("FLASK_ENV") == "production" else "0"):
        app.config["SESSION_COOKIE_SECURE"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    @app.errorhandler(RequestEntityTooLarge)
    def _too_large(_exc):
        msg = f"upload exceeds the {max_request_mb} MB request limit"
        if request.path.startswith("/api/"):
            return jsonify({"error": msg}), 413
        return msg, 413
    ensure_dirs(settings.data_dir, settings.upload_dir, settings.result_dir)
    job_store = JobStore(settings.db_path)
    accounts = Accounts(app, settings.data_dir, csrf=csrf, limiter=limiter)
    key_store = KeyStore()
    executor = ThreadPoolExecutor(max_workers=settings.worker_count)
    _job_futures = {}       # job_id -> Future
    _cancel_events = {}     # job_id -> threading.Event
    ocr_cache = (
        OcrCache(
            db_path=os.path.join(settings.data_dir, "ocr_cache.db"),
            max_file_entries=settings.ocr_cache_max_file_entries,
            max_page_entries=settings.ocr_cache_max_page_entries,
        )
        if settings.ocr_cache_enabled
        else None
    )
    start_cleanup_thread(settings, job_store, key_store)

    def _tesseract_warmup():
        """Run a no-op Tesseract call on a tiny blank image at startup.

        The first real OCR job would otherwise pay the cold-start cost of
        loading tessdata LSTM model files from disk into the OS page cache.
        Running this once in a background thread amortizes that cost so
        the first user job starts immediately.
        """
        try:
            import subprocess
            import tempfile
            from PIL import Image as _PilImage
            import pytesseract as _tess
            tesseract_cmd = getattr(_tess.pytesseract, "tesseract_cmd", "tesseract")
            with tempfile.TemporaryDirectory() as _d:
                img = _PilImage.new("L", (64, 64), color=255)
                img_path = os.path.join(_d, "warmup.tiff")
                img.save(img_path, format="TIFF")
                subprocess.run(
                    [tesseract_cmd, img_path, os.path.join(_d, "out"), "txt"],
                    capture_output=True, check=False, timeout=30,
                )
                logging.getLogger(__name__).info("Tesseract warmup complete")
        except Exception as exc:
            logging.getLogger(__name__).debug("Tesseract warmup skipped: %s", exc)

    threading.Thread(target=_tesseract_warmup, daemon=True, name="tesseract-warmup").start()

    def _get_encryption_key():
        """Extract and validate the encryption key from the request header."""
        key_b64 = request.headers.get("X-Encryption-Key")
        if not key_b64:
            return None
        try:
            return key_from_b64(key_b64)
        except (ValueError, Exception):
            return None

    def _send_encrypted_file(file_path, download_name, job_id):
        """Decrypt a file if encrypted and send as download.

        The key the job was encrypted with is kept server-side for the job's
        lifetime, so try it as well as the browser's header key: a results page
        opened in another tab has a fresh sessionStorage key that cannot
        decrypt jobs started in the original tab.
        """
        keys = []
        for key in (_get_encryption_key(), key_store.get(job_id)):
            if key and key not in keys:
                keys.append(key)
        mimetype = mimetypes.guess_type(download_name)[0] or "application/octet-stream"
        if keys:
            for key in keys:
                try:
                    plaintext = decrypt_file(file_path, key)
                except Exception:
                    continue
                return send_file(io.BytesIO(plaintext), mimetype=mimetype, as_attachment=True,
                                 download_name=download_name)
            return jsonify({"error": "file decryption failed — invalid or expired key"}), 403
        return send_file(file_path, mimetype=mimetype, as_attachment=True, download_name=download_name)

    def _run_encrypted_pipeline(pipeline_fn, job_id, file_path_or_paths, options, settings, job_store, cancel_event=None, cache=None):
        """Wrap a pipeline: decrypt inputs -> run -> encrypt outputs."""
        extra = {}
        if cancel_event is not None:
            extra["cancel_event"] = cancel_event
        if cache is not None:
            extra["cache"] = cache
        enc_key = key_store.get(job_id)
        if not enc_key:
            if isinstance(file_path_or_paths, list):
                return pipeline_fn(job_id, file_path_or_paths, options, settings, job_store, **extra)
            return pipeline_fn(job_id, file_path_or_paths, options, settings, job_store, **extra)

        # The pipeline marks the job "completed" as soon as its outputs exist,
        # but they are still plaintext until encrypted below. Hold the
        # completed status back until every output is encrypted, so the browser
        # never enables a download that would fail to decrypt.
        deferred_store = _DeferredCompletionStore(job_store, job_id)

        temp_paths = []
        try:
            if isinstance(file_path_or_paths, list):
                decrypted = []
                for fp in file_path_or_paths:
                    ext = os.path.splitext(fp)[1]
                    tmp = decrypt_to_tempfile(fp, enc_key, suffix=ext)
                    temp_paths.append(tmp)
                    decrypted.append(tmp)
                pipeline_fn(job_id, decrypted, options, settings, deferred_store, **extra)
            else:
                ext = os.path.splitext(file_path_or_paths)[1]
                tmp = decrypt_to_tempfile(file_path_or_paths, enc_key, suffix=ext)
                temp_paths.append(tmp)
                pipeline_fn(job_id, tmp, options, settings, deferred_store, **extra)

            # Encrypt all output files
            job = job_store.get_job(job_id)
            if job:
                for field in ("result_path", "text_path", "pdf_path", "image_path",
                              "document_path", "audio_path", "video_path"):
                    path = job.get(field)
                    if path and os.path.exists(path):
                        encrypt_file(path, enc_key)
        except Exception as exc:
            deferred_store.fail(f"could not encrypt results: {exc}")
            raise
        finally:
            deferred_store.release()
            for tmp in temp_paths:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass

    def _cleanup_job_files(job_id, job):
        """Delete all on-disk artefacts for a job (upload + results + enc key)."""
        for field in ("result_path", "text_path", "pdf_path",
                      "image_path", "document_path", "audio_path", "video_path"):
            path = job.get(field)
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
        for path in glob.glob(os.path.join(settings.upload_dir, f"{job_id}-*")):
            try:
                os.remove(path)
            except OSError:
                pass
        key_store.delete(job_id)

    @app.before_request
    def ensure_session_id():
        if "sid" not in session:
            session["sid"] = str(uuid.uuid4())
            session.permanent = True

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        if os.environ.get("FLASK_ENV") == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.context_processor
    def inject_now():
        return {"now": datetime.now(UTC), "max_file_mb": settings.max_file_mb}
    _VALID_OCR_LANGS = {
        "eng", "fra", "deu", "spa", "ita", "por", "nld", "rus",
        "chi_sim", "chi_tra", "jpn", "kor", "ara", "hin", "tur",
    }
    _VALID_PSM = {str(i) for i in range(14)}   # 0-13
    _VALID_OEM = {"0", "1", "2", "3"}
    _VALID_OCR_DPIS = {"100", "150", "200", "300"}

    ocr_ext = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
    # ImageMagick supported formats (via Wand)
    image_ext = {
        # Common formats
        ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".ico",
        # Modern formats
        ".heic", ".heif", ".avif", ".jxl",
        # Vector/special
        ".svg", ".svgz", ".eps", ".pdf", ".psd", ".xcf",
        # RAW camera formats
        ".nef", ".cr2", ".cr3", ".arw", ".dng", ".raf", ".orf", ".rw2", ".pef", ".srw", ".raw",
        # Other formats
        ".hdr", ".exr", ".tga", ".pcx", ".ppm", ".pgm", ".pbm", ".pnm", ".ico", ".cur",
        ".dds", ".jp2", ".j2k", ".jpc", ".jpx", ".mng", ".jng", ".wbmp", ".xbm", ".xpm",
    }
    # Document formats (via Pandoc)
    document_ext = {
        ".docx", ".doc", ".md", ".html", ".htm", ".rtf",
        ".csv", ".tsv", ".json", ".rst", ".epub", ".odt", ".docbook", ".xml", ".txt",
        # Additional Pandoc-supported formats
        ".latex", ".tex", ".org", ".textile", ".mediawiki", ".wiki", ".opml", ".mw",
    }
    # Audio/video formats (via pydub/FFmpeg)
    audio_ext = {
        # Audio formats
        ".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus", ".aac", ".m4a",
        ".wma", ".amr", ".ac3", ".aiff", ".aifc", ".aif", ".mp2", ".au",
        ".m4b", ".voc", ".weba", ".alac", ".caf", ".mpc", ".mogg",
        # Video formats (extract audio)
        ".mp4", ".mkv", ".avi", ".mov", ".webm", ".ts", ".mts", ".m2ts",
        ".wmv", ".mpg", ".mpeg", ".flv", ".f4v", ".vob", ".m4v", ".3gp",
        ".3g2", ".mxf", ".ogv", ".rm", ".rmvb", ".divx",
    }
    # Video formats (via FFmpeg)
    video_ext = {
        ".mkv", ".mp4", ".webm", ".avi", ".wmv", ".mov", ".gif",
        ".mts", ".ts", ".m2ts", ".mpg", ".mpeg", ".flv", ".f4v",
        ".vob", ".m4v", ".3gp", ".3g2", ".mxf", ".ogv", ".rm",
        ".rmvb", ".h264", ".divx", ".swf", ".amv", ".asf", ".nut",
    }

    @app.route("/")
    def index():
        stats = job_store.count_completed_by_type()
        return render_template("index.html", total_processed=stats.get("total", 0), job_stats=stats)

    @app.route("/results/<job_id>")
    def result_page(job_id):
        token = request.args.get("token")
        if not token:
            flash("Access denied. Invalid or missing access token.", "error")
            return redirect(url_for("index"))
        job = job_store.get_job(job_id, access_token=token)
        if not job:
            flash("Job not found or access denied.", "error")
            return redirect(url_for("index"))
        return render_template("result.html", job=job, token=token)

    @app.errorhandler(429)
    def ratelimit_handler(e):
        return jsonify({"error": "rate limit exceeded", "message": str(e.description)}), 429

    @app.route("/api/jobs", methods=["POST"])
    @limiter.limit("20/minute")
    def create_job():
        if "file" not in request.files:
            return jsonify({"error": "file is required"}), 400
        file = request.files["file"]
        if file.filename == "":
            return jsonify({"error": "file is required"}), 400

        max_bytes = settings.max_file_mb * 1024 * 1024
        file.seek(0, os.SEEK_END)
        file_size = file.tell()
        file.seek(0)
        if file_size > max_bytes:
            return jsonify({"error": f"file exceeds {settings.max_file_mb} MB"}), 400

        filename = secure_filename(file.filename)
        ext = os.path.splitext(filename)[1].lower()

        job_type = request.form.get("job_type", "ocr")

        # Validate extension based on job type
        if job_type == "image":
            if ext not in image_ext:
                return jsonify({"error": "unsupported file type for image conversion"}), 400
        elif job_type == "document":
            if ext not in document_ext:
                return jsonify({"error": "unsupported file type for document conversion"}), 400
        elif job_type == "audio":
            if ext not in audio_ext:
                return jsonify({"error": "unsupported file type for audio conversion"}), 400
        elif job_type == "video":
            if ext not in video_ext:
                return jsonify({"error": "unsupported file type for video conversion"}), 400
        else:
            if ext not in ocr_ext:
                return jsonify({"error": "unsupported file type"}), 400

        job_id = str(uuid.uuid4())
        upload_path = os.path.join(settings.upload_dir, f"{job_id}-{filename}")
        file.save(upload_path)

        if not _validate_magic(upload_path, ext):
            os.remove(upload_path)
            return jsonify({"error": "file content does not match its extension"}), 400

        # Encrypt uploaded file at rest
        enc_key = _get_encryption_key()
        if enc_key:
            encrypt_file(upload_path, enc_key)
            key_store.store(job_id, enc_key)

        if job_type == "image":
            options = {
                "job_type": "image",
                "output_format": request.form.get("output_format", "png"),
                "quality": request.form.get("quality", "85"),
                "resize_width": request.form.get("resize_width"),
                "resize_height": request.form.get("resize_height"),
                "resize_percent": request.form.get("resize_percent"),
                "dpi": request.form.get("dpi"),
                "grayscale": request.form.get("grayscale") == "true",
                "rotation": request.form.get("rotation", "0"),
                "brightness": request.form.get("brightness", "1.0"),
                "contrast": request.form.get("contrast", "1.0"),
            }
            access_token = job_store.create_job(job_id, filename, options)
            executor.submit(_run_encrypted_pipeline, process_image_job, job_id, upload_path, options, settings, job_store)
        elif job_type == "document":
            options = {
                "job_type": "document",
                "output_format": request.form.get("output_format", "pdf"),
            }
            access_token = job_store.create_job(job_id, filename, options)
            executor.submit(_run_encrypted_pipeline, process_document_job, job_id, upload_path, options, settings, job_store)
        elif job_type == "audio":
            options = {
                "job_type": "audio",
                "output_format": request.form.get("output_format", "mp3"),
                "bitrate": request.form.get("bitrate", "192"),
            }
            access_token = job_store.create_job(job_id, filename, options)
            executor.submit(_run_encrypted_pipeline, process_audio_job, job_id, upload_path, options, settings, job_store)
        elif job_type == "video":
            options = {
                "job_type": "video",
                "output_format": request.form.get("output_format", "mp4"),
                "quality": request.form.get("quality", "medium"),
            }
            access_token = job_store.create_job(job_id, filename, options)
            executor.submit(_run_encrypted_pipeline, process_video_job, job_id, upload_path, options, settings, job_store)
        else:
            lang = request.form.get("lang", "eng")
            if lang not in _VALID_OCR_LANGS:
                return jsonify({"error": "unsupported OCR language"}), 400
            psm = request.form.get("psm", "6")
            if psm not in _VALID_PSM:
                return jsonify({"error": "invalid psm value"}), 400
            oem = request.form.get("oem", "1")
            if oem not in _VALID_OEM:
                return jsonify({"error": "invalid oem value"}), 400
            dpi = request.form.get("dpi", "300")
            if dpi not in _VALID_OCR_DPIS:
                return jsonify({"error": "invalid dpi value"}), 400
            options = {
                "job_type": "ocr",
                "mode": request.form.get("mode", "text"),
                "ocr_engine": request.form.get("ocr_engine", "tesseract"),
                "lang": lang,
                "psm": psm,
                "oem": oem,
                "dpi": dpi,
                "preprocess": request.form.get("preprocess", "standard"),
            }
            access_token = job_store.create_job(job_id, filename, options)
            cancel_event = threading.Event()
            _cancel_events[job_id] = cancel_event
            future = executor.submit(_run_encrypted_pipeline, process_job, job_id, upload_path, options, settings, job_store, cancel_event, ocr_cache)
            _job_futures[job_id] = future

        # Store job in session for user access
        if "my_jobs" not in session:
            session["my_jobs"] = []
        session["my_jobs"].append({"job_id": job_id, "token": access_token})
        accounts.record_job(job_id, access_token, filename, options.get("job_type", ""))
        session.modified = True

        return jsonify(
            {
                "job_id": job_id,
                "access_token": access_token,
                "status": "queued",
                "result_url": url_for("get_job_result", job_id=job_id, token=access_token),
            }
        )

    @app.route("/api/pdf-jobs", methods=["POST"])
    @limiter.limit("20/minute")
    def create_pdf_job():
        pdf_mode = request.form.get("pdf_mode", "merge")
        max_bytes = settings.max_file_mb * 1024 * 1024

        # ── webpage_to_pdf: no file upload, just a URL ──────────────────────
        if pdf_mode == "webpage_to_pdf":
            url = request.form.get("url", "").strip()
            if not url:
                return jsonify({"error": "url is required for webpage_to_pdf"}), 400
            from urllib.parse import urlparse
            if urlparse(url).scheme not in ("http", "https"):
                return jsonify({"error": "only http:// and https:// URLs are supported"}), 400
            job_id = str(uuid.uuid4())
            options = {"job_type": "pdf", "pdf_mode": "webpage_to_pdf", "url": url}
            access_token = job_store.create_job(job_id, "webpage.pdf", options)
            executor.submit(process_pdf_job, job_id, [], options, settings, job_store)
            if "my_jobs" not in session:
                session["my_jobs"] = []
            session["my_jobs"].append({"job_id": job_id, "token": access_token})
            accounts.record_job(job_id, access_token, "webpage.pdf", options.get("job_type", ""))
            session.modified = True
            return jsonify({"job_id": job_id, "access_token": access_token, "status": "queued"})

        files = request.files.getlist("files")
        if not files or len(files) == 0:
            return jsonify({"error": "at least one file is required"}), 400

        # Determine which file types are accepted
        image_ext_set = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
        office_ext_set = {
            ".docx", ".doc", ".odt", ".xlsx", ".xls", ".ods",
            ".pptx", ".ppt", ".odp", ".rtf", ".epub", ".txt", ".md", ".html", ".htm",
        }
        image_mode = pdf_mode == "from_images"
        office_mode = pdf_mode == "office_to_pdf"
        # overlay/compare allow exactly 2 PDFs; everything else allows 1+ PDFs
        two_file_modes = {"overlay", "compare"}

        saved_paths = []
        job_id = str(uuid.uuid4())
        for file in files:
            if file.filename == "":
                continue
            filename = secure_filename(file.filename)
            ext = os.path.splitext(filename)[1].lower()
            if image_mode:
                if ext not in image_ext_set:
                    for p in saved_paths:
                        os.remove(p)
                    return jsonify({"error": "only image files are accepted for images-to-PDF"}), 400
            elif office_mode:
                if ext not in office_ext_set:
                    for p in saved_paths:
                        os.remove(p)
                    return jsonify({"error": "only Office/document files are accepted for office-to-PDF"}), 400
            else:
                if ext != ".pdf":
                    for p in saved_paths:
                        os.remove(p)
                    return jsonify({"error": "only PDF files are accepted"}), 400
            file.seek(0, os.SEEK_END)
            if file.tell() > max_bytes:
                for p in saved_paths:
                    os.remove(p)
                return jsonify({"error": f"file exceeds {settings.max_file_mb} MB"}), 400
            file.seek(0)
            path = os.path.join(settings.upload_dir, f"{job_id}-{filename}")
            file.save(path)
            saved_paths.append(path)

        if not saved_paths:
            return jsonify({"error": "no valid files uploaded"}), 400

        if pdf_mode == "merge" and len(saved_paths) < 2:
            for p in saved_paths:
                os.remove(p)
            return jsonify({"error": "merge requires at least 2 PDF files"}), 400

        if pdf_mode in two_file_modes and len(saved_paths) != 2:
            for p in saved_paths:
                os.remove(p)
            return jsonify({"error": f"{pdf_mode} requires exactly 2 PDF files"}), 400

        options = {"job_type": "pdf", "pdf_mode": pdf_mode}

        # Pass tool-specific options
        if pdf_mode == "rotate":
            options["rotate_degrees"] = request.form.get("rotate_degrees", "90")
        elif pdf_mode in ("extract", "delete"):
            options["page_range"] = request.form.get("page_range", "1")
        elif pdf_mode == "watermark":
            options["watermark_text"] = request.form.get("watermark_text", "WATERMARK")
            options["watermark_opacity"] = request.form.get("watermark_opacity", "0.3")
            options["watermark_font_size"] = request.form.get("watermark_font_size", "60")
            options["watermark_rotation"] = request.form.get("watermark_rotation", "45")
        elif pdf_mode in ("protect", "unlock"):
            options["password"] = request.form.get("password", "")
        elif pdf_mode == "to_images":
            options["image_format"] = request.form.get("image_format", "png")
            options["dpi"] = request.form.get("dpi", "200")
        elif pdf_mode == "page_numbers":
            options["number_position"] = request.form.get("number_position", "bottom-center")
            options["start_number"] = request.form.get("start_number", "1")
        elif pdf_mode == "metadata":
            options["meta_title"] = request.form.get("meta_title", "")
            options["meta_author"] = request.form.get("meta_author", "")
            options["meta_subject"] = request.form.get("meta_subject", "")
            options["meta_keywords"] = request.form.get("meta_keywords", "")
        elif pdf_mode == "rearrange":
            options["page_order"] = request.form.get("page_order", "")
        elif pdf_mode == "crop":
            options["crop_left"] = request.form.get("crop_left", "0")
            options["crop_right"] = request.form.get("crop_right", "0")
            options["crop_top"] = request.form.get("crop_top", "0")
            options["crop_bottom"] = request.form.get("crop_bottom", "0")
        elif pdf_mode == "change_page_size":
            options["page_size"] = request.form.get("page_size", "a4")
        elif pdf_mode == "n_up":
            pps = int(request.form.get("pages_per_sheet", "2"))
            if pps not in (2, 4, 6, 8, 9):
                pps = 2
            options["pages_per_sheet"] = str(pps)
            options["orientation"] = request.form.get("orientation", "portrait")
        elif pdf_mode == "halve_pages":
            options["halve_direction"] = request.form.get("halve_direction", "vertical")
        elif pdf_mode == "overlay":
            options["repeat_overlay"] = request.form.get("repeat_overlay", "true")
        elif pdf_mode == "redact":
            options["redact_patterns"] = request.form.get("redact_patterns", "")

        # Encrypt uploaded files at rest
        enc_key = _get_encryption_key()
        if enc_key:
            for path in saved_paths:
                encrypt_file(path, enc_key)
            key_store.store(job_id, enc_key)

        first_filename = secure_filename(files[0].filename)
        access_token = job_store.create_job(job_id, first_filename, options)
        executor.submit(_run_encrypted_pipeline, process_pdf_job, job_id, saved_paths, options, settings, job_store)

        # Store job in session
        if "my_jobs" not in session:
            session["my_jobs"] = []
        session["my_jobs"].append({"job_id": job_id, "token": access_token})
        accounts.record_job(job_id, access_token, first_filename, options.get("job_type", ""))
        session.modified = True

        return jsonify({"job_id": job_id, "access_token": access_token, "status": "queued"})

    @app.route("/api/jobs/<job_id>", methods=["GET"])
    def get_job(job_id):
        token = request.args.get("token") or request.headers.get("X-Access-Token")
        if not token:
            return jsonify({"error": "access denied: token required"}), 403
        job = job_store.get_job(job_id, access_token=token)
        if not job:
            return jsonify({"error": "job not found or access denied"}), 404
        return jsonify(job)

    @app.route("/api/jobs/<job_id>", methods=["DELETE"])
    def cancel_job(job_id):
        token = request.args.get("token") or request.headers.get("X-Access-Token")
        if not token:
            return jsonify({"error": "access denied: token required"}), 403
        job = job_store.get_job(job_id, access_token=token)
        if not job:
            return jsonify({"error": "job not found or access denied"}), 404
        if job["status"] in ("completed", "failed", "cancelled"):
            return jsonify({"error": f"job already {job['status']}"}), 409

        # Signal the running pipeline to stop at the next page boundary
        event = _cancel_events.get(job_id)
        if event:
            event.set()

        # Cancel if still queued (returns True) or silently no-ops if running
        future = _job_futures.pop(job_id, None)
        if future:
            future.cancel()

        job_store.update_job(job_id, status="cancelled", progress=100, error="Cancelled by user")
        _cleanup_job_files(job_id, job)
        _cancel_events.pop(job_id, None)

        return jsonify({"status": "cancelled"})

    @app.route("/api/stats", methods=["GET"])
    def get_stats():
        """Return file processing statistics broken down by job type."""
        stats = job_store.count_completed_by_type()
        return jsonify(stats)

    @app.route("/api/history", methods=["DELETE"])
    def clear_history():
        my_jobs_data = list(session.get("my_jobs", []))
        user = g.get("user")
        if user:
            seen = {j["job_id"] for j in my_jobs_data}
            my_jobs_data += [
                {"job_id": r["job_id"], "token": r["token"]}
                for r in accounts.store.list_user_jobs(user["id"], limit=10000)
                if r["job_id"] not in seen
            ]
            accounts.store.delete_user_jobs(user["id"])
        if not my_jobs_data:
            session["my_jobs"] = []
            return jsonify({"cleared": 0})

        for job_data in my_jobs_data:
            job_id = job_data["job_id"]
            token = job_data["token"]

            # Signal any running jobs to stop
            event = _cancel_events.pop(job_id, None)
            if event:
                event.set()
            future = _job_futures.pop(job_id, None)
            if future:
                future.cancel()

            # Delete uploaded and result files
            job = job_store.get_job(job_id, access_token=token)
            if job:
                _cleanup_job_files(job_id, job)

        # Remove all jobs from DB and clear session
        job_ids = [j["job_id"] for j in my_jobs_data]
        job_store.delete_jobs_by_ids(job_ids)
        session["my_jobs"] = []
        session.modified = True

        logger.info(f"Cleared {len(job_ids)} history job(s) for session")
        return jsonify({"cleared": len(job_ids)})

    @app.route("/api/jobs/<job_id>/stream", methods=["GET"])
    def stream_job(job_id):
        token = request.args.get("token") or request.headers.get("X-Access-Token")
        if not token:
            return jsonify({"error": "access denied: token required"}), 403

        def generate():
            while True:
                job = job_store.get_job(job_id, access_token=token)
                if not job:
                    yield f"data: {json.dumps({'error': 'job not found or access denied'})}\n\n"
                    return
                payload = {
                    "status": job["status"],
                    "progress": job.get("progress", 0),
                    "error": job.get("error"),
                }
                yield f"data: {json.dumps(payload)}\n\n"
                if job["status"] in ("completed", "failed", "cancelled"):
                    return
                time.sleep(1)

        response = Response(generate(), mimetype="text/event-stream", headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Content-Encoding": "identity",  # Disable compression for SSE
        })
        response.direct_passthrough = False
        return response

    @app.route("/api/jobs/<job_id>/result", methods=["GET"])
    def get_job_result(job_id):
        token = request.args.get("token") or request.headers.get("X-Access-Token")
        if not token:
            return jsonify({"error": "access denied: token required"}), 403
        job = job_store.get_job(job_id, access_token=token)
        if not job:
            return jsonify({"error": "job not found or access denied"}), 404
        if job["status"] not in ("completed", "failed"):
            return jsonify({"status": job["status"]}), 202
        if not job["result_path"]:
            return jsonify({"error": "result not available"}), 404

        enc_key = _get_encryption_key() or key_store.get(job_id)
        if enc_key:
            try:
                plaintext = decrypt_file(job["result_path"], enc_key)
                return jsonify(json.loads(plaintext))
            except Exception:
                return jsonify({"error": "file decryption failed — invalid or expired key"}), 403
        with open(job["result_path"], "r", encoding="utf-8") as handle:
            return jsonify(json.load(handle))

    @app.route("/api/jobs/<job_id>/download/<fmt>", methods=["GET"])
    def download_result(job_id, fmt):
        token = request.args.get("token") or request.headers.get("X-Access-Token")
        if not token:
            return jsonify({"error": "access denied: token required"}), 403
        job = job_store.get_job(job_id, access_token=token)
        if not job:
            return jsonify({"error": "job not found or access denied"}), 404

        if job["status"] in ("queued", "running"):
            return jsonify({"error": "this job is still processing — try again when it finishes"}), 409

        # Use original filename with _OCR suffix
        original_name = os.path.splitext(job.get("filename", job_id))[0]
        base_name = f"{original_name}_OCR"

        if fmt == "txt":
            if job["text_path"] and os.path.exists(job["text_path"]):
                return _send_encrypted_file(job["text_path"], f"{base_name}.txt", job_id)
            return jsonify({"error": "text file not available"}), 404

        if fmt == "json":
            if job["result_path"] and os.path.exists(job["result_path"]):
                return _send_encrypted_file(job["result_path"], f"{base_name}.json", job_id)
            return jsonify({"error": "json file not available"}), 404

        if fmt == "pdf":
            if job.get("pdf_path") and os.path.exists(job["pdf_path"]):
                pdf_path = job["pdf_path"]
                if pdf_path.endswith(".zip"):
                    return _send_encrypted_file(pdf_path, f"{original_name}_split.zip", job_id)
                return _send_encrypted_file(pdf_path, f"{base_name}.pdf", job_id)
            if job.get("options", {}).get("mode") == "text":
                return jsonify({"error": "Text Extraction Only does not create a PDF. "
                                         "Run the file again with OCRd PDF or OCR + Text Extraction."}), 404
            return jsonify({"error": "the OCR'd PDF could not be created for this job"}), 404

        if fmt == "image":
            options = job.get("options", {})
            if options.get("job_type") != "image":
                return jsonify({"error": "not an image conversion job"}), 400
            image_path = job.get("image_path")
            if not image_path or not os.path.exists(image_path):
                return jsonify({"error": "converted image not available"}), 404
            output_format = options.get("output_format", "png")
            original_name = os.path.splitext(job.get("filename", job_id))[0]
            download_name = f"{original_name}_converted.{output_format}"
            return _send_encrypted_file(image_path, download_name, job_id)

        if fmt == "document":
            options = job.get("options", {})
            if options.get("job_type") not in ("document", "pdf"):
                return jsonify({"error": "not a document conversion job"}), 400
            document_path = job.get("document_path")
            if not document_path or not os.path.exists(document_path):
                return jsonify({"error": "converted document not available"}), 404
            output_format = os.path.splitext(document_path)[1].lstrip(".")
            if not output_format:
                output_format = options.get("output_format", "pdf")
            original_name = os.path.splitext(job.get("filename", job_id))[0]
            download_name = f"{original_name}_converted.{output_format}"
            return _send_encrypted_file(document_path, download_name, job_id)

        if fmt == "audio":
            options = job.get("options", {})
            if options.get("job_type") != "audio":
                return jsonify({"error": "not an audio conversion job"}), 400
            audio_path = job.get("audio_path")
            if not audio_path or not os.path.exists(audio_path):
                return jsonify({"error": "converted audio not available"}), 404
            output_format = options.get("output_format", "mp3")
            original_name = os.path.splitext(job.get("filename", job_id))[0]
            download_name = f"{original_name}_converted.{output_format}"
            return _send_encrypted_file(audio_path, download_name, job_id)

        if fmt == "video":
            options = job.get("options", {})
            if options.get("job_type") != "video":
                return jsonify({"error": "not a video conversion job"}), 400
            video_path = job.get("video_path")
            if not video_path or not os.path.exists(video_path):
                return jsonify({"error": "converted video not available"}), 404
            output_format = options.get("output_format", "mp4")
            original_name = os.path.splitext(job.get("filename", job_id))[0]
            download_name = f"{original_name}_converted.{output_format}"
            return _send_encrypted_file(video_path, download_name, job_id)

        return jsonify({"error": "unsupported format"}), 400

    @app.route("/history")
    def history():
        # Only show jobs from current session
        # Jobs from this browser session, plus (when signed in) the account's jobs.
        my_jobs_data = list(session.get("my_jobs", []))
        user = g.get("user")
        expired = []
        if user:
            seen = {j["job_id"] for j in my_jobs_data}
            for row in accounts.store.list_user_jobs(user["id"]):
                if row["job_id"] not in seen:
                    my_jobs_data.append({"job_id": row["job_id"], "token": row["token"], "row": row})
        jobs = []
        for job_data in my_jobs_data:
            job = job_store.get_job(job_data["job_id"], access_token=job_data["token"])
            if job:
                job["token"] = job_data["token"]  # Include token for links
                jobs.append(job)
            elif job_data.get("row"):
                expired.append(job_data["row"])
        jobs.sort(key=lambda j: j.get("created_at") or "", reverse=True)
        return render_template("history.html", jobs=jobs, expired_jobs=expired[:50])

    @app.route("/docs")
    def docs():
        return render_template("docs.html")

    @app.route("/about")
    def about():
        return render_template("about.html")

    @app.route("/contact", methods=["GET", "POST"])
    @limiter.limit("5/minute;20/hour")
    def contact():
        if request.method == "POST":
            # Honeypot check (already present)
            if request.form.get("website"):
                flash("Thank you for your message! We'll get back to you soon.", "success")
                return redirect(url_for("contact"))

            # Captcha verification
            user_answer = request.form.get("captcha", "").strip()
            expected_answer = str(session.pop("captcha_answer", ""))
            if not user_answer or user_answer != expected_answer:
                flash("Incorrect answer to the security question. Please try again.", "error")
                captcha_question, captcha_answer = _generate_captcha()
                session["captcha_answer"] = captcha_answer
                return render_template("contact.html", captcha_question=captcha_question)

            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip()
            subject = request.form.get("subject", "").strip()
            message = request.form.get("message", "").strip()

            if not name or not email or not message:
                flash("Please fill in all required fields.", "error")
                captcha_question, captcha_answer = _generate_captcha()
                session["captcha_answer"] = captcha_answer
                return render_template("contact.html", captcha_question=captcha_question)

            try:
                job_store.save_contact_submission(name, email, subject, message)
                flash("Thank you for your message! We'll get back to you soon.", "success")
                return redirect(url_for("contact"))
            except Exception:
                flash("An error occurred. Please try again.", "error")

        captcha_question, captcha_answer = _generate_captcha()
        session["captcha_answer"] = captcha_answer
        return render_template("contact.html", captcha_question=captcha_question)

    @app.route("/terms")
    def terms():
        return render_template("terms.html")

    @app.route("/privacy")
    def privacy():
        return render_template("privacy.html")

    @app.route("/healthz")
    @limiter.exempt
    def healthz():
        """Cheap liveness probe for Docker/UGOS (no template, no session)."""
        return jsonify({"status": "ok"})

    @app.route("/robots.txt")
    def robots():
        content = """User-agent: *
Allow: /
Disallow: /api/
Disallow: /results/

Sitemap: {host}sitemap.xml
""".format(host=request.host_url)
        return Response(content, mimetype="text/plain")

    @app.route("/sitemap.xml")
    def sitemap():
        return render_template("sitemap.xml"), 200, {"Content-Type": "application/xml"}

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=True, port=5001)
