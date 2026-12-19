"""Gunicorn settings for FileForge, all overridable through environment variables.

FileForge runs its job queue in-process (ThreadPoolExecutor + SQLite job store),
so keep a single worker process and scale with threads (HTTP concurrency) and
WORKER_COUNT / OCR_PAGE_WORKERS (job concurrency) instead.
"""

import os


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return int(default)


bind = os.environ.get("GUNICORN_BIND", "0.0.0.0:5001")
workers = _int("GUNICORN_WORKERS", 1)
worker_class = "gthread"
# Long-lived SSE progress streams (/api/jobs/<id>/stream) each hold a thread,
# so give plenty of headroom above the number of expected concurrent users.
threads = _int("GUNICORN_THREADS", 16)

# Uploads of large PDFs/videos over a home uplink can be slow; jobs themselves
# run in background threads so this only bounds a single HTTP request.
timeout = _int("GUNICORN_TIMEOUT", 300)
graceful_timeout = _int("GUNICORN_GRACEFUL_TIMEOUT", 60)
# cloudflared keeps connections to the origin open; a keepalive longer than
# its idle timeout avoids needless reconnects.
keepalive = _int("GUNICORN_KEEPALIVE", 75)

# Recycle the worker now and then to return memory fragmented by Pillow /
# ImageMagick. Restarting drops in-flight jobs, so keep this generous.
max_requests = _int("GUNICORN_MAX_REQUESTS", 2000)
max_requests_jitter = _int("GUNICORN_MAX_REQUESTS_JITTER", 200)

# Heartbeat files in RAM instead of the container's overlay filesystem.
worker_tmp_dir = os.environ.get("GUNICORN_WORKER_TMP_DIR", "/dev/shm" if os.path.isdir("/dev/shm") else None)

# Which peers may set X-Forwarded-* headers. cloudflared on the NAS runs with
# host networking, so requests arrive from the Docker bridge gateway.
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1,::1,172.16.0.0/12,192.168.0.0/16,10.0.0.0/8")

accesslog = os.environ.get("GUNICORN_ACCESSLOG", "-") or None
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
# Cloudflare passes the real visitor IP in CF-Connecting-IP.
access_log_format = '%({cf-connecting-ip}i)s %(h)s "%(r)s" %(s)s %(b)s %(M)sms "%(a)s"'

# gunicorn 27's control socket defaults to ~/.gunicorn, and the image's system
# user has no home directory. Nothing uses it, so turn it off.
control_socket_disable = True
