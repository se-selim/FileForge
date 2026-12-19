FROM python:3.14-slim

# Pandoc release installed from GitHub (Debian's is too old for pypandoc 1.17)
ARG PANDOC_VERSION=3.15
ARG TARGETARCH

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV FLASK_APP=app.py
ENV FLASK_ENV=production

# ── FileForge defaults (all overridable via docker run -e or .env) ────────────
# Concurrency
ENV WORKER_COUNT=2
ENV GUNICORN_WORKERS=1
ENV GUNICORN_THREADS=16
# One OpenMP thread per Tesseract process: FileForge already runs pages in
# parallel (OCR_PAGE_WORKERS x WORKER_COUNT), and letting every Tesseract
# spawn a thread per core oversubscribes the CPU and makes OCR slower.
ENV OMP_THREAD_LIMIT=1
# OCR quality
ENV OCR_DPI=300
# OCR parallelism (Phase 3)
ENV OCR_PAGE_WORKERS=2
ENV OCR_BATCH_SIZE=10
# OCR result cache (Phase 5)
ENV OCR_CACHE_ENABLED=1
ENV OCR_CACHE_MAX_FILE_ENTRIES=500
ENV OCR_CACHE_MAX_PAGE_ENTRIES=10000
# File handling
ENV MAX_FILE_MB=50
# Cleanup
ENV CLEANUP_TTL_HOURS=24
ENV CLEANUP_INTERVAL_MINUTES=30

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    # Tesseract OCR
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-fra \
    tesseract-ocr-deu \
    tesseract-ocr-spa \
    tesseract-ocr-ita \
    tesseract-ocr-por \
    tesseract-ocr-nld \
    tesseract-ocr-rus \
    tesseract-ocr-chi-sim \
    tesseract-ocr-chi-tra \
    tesseract-ocr-jpn \
    tesseract-ocr-kor \
    tesseract-ocr-ara \
    tesseract-ocr-hin \
    tesseract-ocr-tur \
    # ImageMagick + Ghostscript (required for PDF/PS/EPS support)
    imagemagick \
    libmagickwand-dev \
    ghostscript \
    # LaTeX for PDF generation (without old pandoc)
    texlive-latex-base \
    texlive-latex-recommended \
    texlive-fonts-recommended \
    lmodern \
    # FFmpeg
    ffmpeg \
    # Poppler (for PDF to image)
    poppler-utils \
    # PID 1 that forwards signals and reaps Tesseract/Ghostscript children
    tini \
    # Magic byte detection
    libmagic1 \
    # For downloading pandoc
    wget \
    # For health check
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install newer Pandoc from GitHub (compatible with pypandoc 1.16.x)
RUN ARCH="${TARGETARCH:-amd64}" \
    && wget -q "https://github.com/jgm/pandoc/releases/download/${PANDOC_VERSION}/pandoc-${PANDOC_VERSION}-1-${ARCH}.deb" -O /tmp/pandoc.deb \
    && dpkg -i /tmp/pandoc.deb \
    && rm /tmp/pandoc.deb \
    && apt-get clean

# Configure ImageMagick policy to allow PDF operations
RUN sed -i 's/rights="none" pattern="PDF"/rights="read|write" pattern="PDF"/' /etc/ImageMagick-6/policy.xml || true

# Set working directory
WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create non-root user and data directories
RUN groupadd -r appuser && useradd -r -g appuser appuser \
    && mkdir -p /app/data/uploads /app/data/results /app/data/tmp \
    && chown -R appuser:appuser /app

USER appuser

# Expose port
EXPOSE 5001

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:5001/healthz || exit 1

# Run with gunicorn for production. All tuning lives in gunicorn.conf.py and is
# read from env vars (GUNICORN_WORKERS, GUNICORN_THREADS, GUNICORN_TIMEOUT, ...).
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["gunicorn", "--config", "gunicorn.conf.py", "app:app"]
