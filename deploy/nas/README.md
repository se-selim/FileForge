# FileForge on the Ugreen NAS (Cloudflare Tunnel)

Same pattern as `sksystemsllc` and `kidsclub`: an image tarball built on the Mac,
a UGOS Docker project in `docker/fileforge`, and the shared `cloudflared`
project (host networking) publishing it. No ports are opened on the router and
the app listens on `127.0.0.1` only.

```
visitor ─https─▶ Cloudflare edge ─tunnel─▶ cloudflared (NAS, host net)
                                             └─▶ http://127.0.0.1:8091 ─▶ fileforge (gunicorn)
                                                                            └─▶ fileforge-tika:9998
```

## Build and test (Mac)

```sh
deploy/nas/build-image.sh v1 --test   # builds linux/amd64, runs pytest in the image, writes the tarball
```

The tarball lands in `deploy/nas/dist/fileforge-amd64-v1.tar.gz` (git-ignored).

## First deploy

1. Create `docker/fileforge` on the NAS and copy in `docker-compose.yaml`,
   `.env.example` → `.env` (set `SECRET_KEY`), and the image tarball.
2. UGOS Docker → Image → Local → New Image → From NAS → the tarball.
3. UGOS Docker → Project → Create → name `fileforge`, path `docker/fileforge`.
4. Check `http://127.0.0.1:8091/healthz` from the NAS (container Terminal or
   `curl` in another container) before touching Cloudflare.
5. Cloudflare Zero Trust → Networks → Tunnels → the NAS tunnel → Public
   hostname → add `<hostname>` → `http://127.0.0.1:8091`.
6. Smoke test on the public URL, then move DNS from Hostinger.

## Updating

Build `vN`, copy the tarball, import it, then Project `fileforge` → Stop →
Compose configuration (edit the comment line) → Redeploy. Changing `.env`
also needs a Redeploy, not just a restart.

## Tuning (in `.env`)

| Setting | NAS default | Why |
|---|---|---|
| `GUNICORN_THREADS` | 32 | Each open progress stream (SSE) holds a thread. |
| `WORKER_COUNT` | 4 | Jobs processed at once. |
| `OCR_PAGE_WORKERS` | 3 | Pages OCR'd in parallel per job; 4×3 Tesseract processes keep 6 cores busy through I/O gaps. |
| `OMP_THREAD_LIMIT` | 1 (image) | Stops each Tesseract from spawning a thread per core and oversubscribing the CPU. |
| `OCR_BATCH_SIZE` | 16 | Pages rasterised per batch; ~25 MB RAM per page at 300 DPI. |
| `OCR_CACHE_MAX_*` | 5000 / 100000 | Bigger SQLite OCR cache on the SSD volume; repeat files skip OCR. |
| `TMP_SIZE` | 2g | `/tmp` is a RAM disk (tmpfs); scratch files never touch the disks. Counts toward `APP_MEMORY`. |
| `APP_MEMORY` / `APP_CPUS` | 9g / 6 | FileForge is capped at 12 GB in total (app 9g + Tika 3g); the NAS's other sites share the rest. |
| `MAX_REQUEST_MB` | 100 | Cloudflare's free plan rejects uploads over 100 MB anyway. |

Keep `GUNICORN_WORKERS=1`: the job queue and its progress state live in that one process.

## Behind Cloudflare

`TRUST_CLOUDFLARE=1` keys rate limits on `CF-Connecting-IP` (otherwise every
visitor shares one limit because all requests come from cloudflared), and
`TRUST_PROXY_HOPS=1` makes generated URLs use `https://<public host>`. Both are
set in the compose file and are safe only because the port is bound to
`127.0.0.1`. The session cookie is `Secure` in production.
