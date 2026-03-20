import os


class Settings:
    def __init__(self):
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self.base_dir = base_dir
        self.data_dir = os.path.join(base_dir, "data")
        self.upload_dir = os.path.join(self.data_dir, "uploads")
        self.result_dir = os.path.join(self.data_dir, "results")
        self.db_path = os.path.join(self.data_dir, "jobs.db")
        self.tika_url = os.environ.get("TIKA_SERVER_URL", "http://localhost:9998")
        self.max_file_mb = int(os.environ.get("MAX_FILE_MB", "25"))
        self.cleanup_ttl_hours = int(os.environ.get("CLEANUP_TTL_HOURS", "24"))
        self.cleanup_interval_minutes = int(os.environ.get("CLEANUP_INTERVAL_MINUTES", "30"))
        self.worker_count = int(os.environ.get("WORKER_COUNT", "2"))
        self.ocr_dpi = int(os.environ.get("OCR_DPI", "300"))
        # Phase 3 — intra-job page parallelism
        self.ocr_page_workers = int(os.environ.get("OCR_PAGE_WORKERS", "2"))
        self.ocr_batch_size = int(os.environ.get("OCR_BATCH_SIZE", "10"))
        # Phase 5 — result caching
        self.ocr_cache_enabled = (
            os.environ.get("OCR_CACHE_ENABLED", "1").strip().lower()
            not in ("0", "false", "no")
        )
        self.ocr_cache_max_file_entries = int(os.environ.get("OCR_CACHE_MAX_FILE_ENTRIES", "500"))
        self.ocr_cache_max_page_entries = int(os.environ.get("OCR_CACHE_MAX_PAGE_ENTRIES", "10000"))
        # DEPRECATED: No longer used - mode selection is explicit (text/ocr/both)
        self.ocr_text_threshold = int(os.environ.get("OCR_TEXT_THRESHOLD", "50"))
        # Translation settings
        self.translate_engine = os.environ.get("TRANSLATE_ENGINE", "argos").strip().lower()
        self.aws_translate_access_key = os.environ.get("AWS_TRANSLATE_ACCESS_KEY", "")
        self.aws_translate_secret_key = os.environ.get("AWS_TRANSLATE_SECRET_KEY", "")
        self.aws_translate_region = os.environ.get("AWS_TRANSLATE_REGION", "us-east-1")
        self.argos_packages_dir = os.environ.get(
            "ARGOS_PACKAGES_DIR",
            os.path.join(self.data_dir, "argos-packages"),
        )
