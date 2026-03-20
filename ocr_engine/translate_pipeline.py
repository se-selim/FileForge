"""Translation pipeline.

Accepts either an uploaded file (text extracted via Tika for DOCX/PDF
or plain read for TXT/MD) or direct pasted text, then translates it
using the configured engine (argostranslate or AWS Translate).
"""

import json
import logging
import os

from .storage import translate_result_path
from .tika_client import TikaClient
from .translate import get_engine

logger = logging.getLogger(__name__)

# File extensions that are read as plain text without Tika
_PLAIN_TEXT_EXTS = {".txt", ".md", ".rst", ".csv", ".tsv"}

# Maximum characters per chunk sent to the translation engine.
# AWS Translate: 10,000 bytes; argostranslate: performance degrades on very
# long inputs.  5,000 chars is a safe universal limit.
_CHUNK_SIZE = 5_000


def _split_text(text: str, chunk_size: int = _CHUNK_SIZE) -> list[str]:
    """Split *text* into chunks of at most *chunk_size* chars, breaking on
    paragraph/sentence boundaries where possible."""
    if len(text) <= chunk_size:
        return [text]

    chunks: list[str] = []
    while text:
        if len(text) <= chunk_size:
            chunks.append(text)
            break
        # Try to break on paragraph boundary
        boundary = text.rfind("\n\n", 0, chunk_size)
        if boundary == -1:
            # Try newline
            boundary = text.rfind("\n", 0, chunk_size)
        if boundary == -1:
            # Try space
            boundary = text.rfind(" ", 0, chunk_size)
        if boundary == -1:
            boundary = chunk_size
        else:
            boundary += 1  # include the newline/space in the preceding chunk
        chunks.append(text[:boundary])
        text = text[boundary:]
    return chunks


def _extract_text_from_file(file_path: str, tika_url: str) -> str:
    """Extract plain text from *file_path*.

    Uses plain read for .txt / .md files; Tika for everything else.
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext in _PLAIN_TEXT_EXTS:
        with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    # Use Tika for DOCX, PDF, HTML, ODT, RTF, etc.
    client = TikaClient(tika_url)
    return client.extract_text(file_path)


def process_translate_job(
    job_id: str,
    file_path,          # str | None — None when using pasted text only
    options: dict,
    settings,
    job_store,
) -> None:
    """Translate text and save results to disk.

    Args:
        job_id:     Unique job identifier.
        file_path:  Path to the uploaded file, or ``None`` for pasted text.
        options:    Job options dict (source_lang, target_lang, engine, text).
        settings:   Application Settings instance.
        job_store:  JobStore for progress updates.
    """
    job_store.update_job(job_id, status="running", progress=0)

    source_lang = options.get("source_lang", "auto")
    target_lang = options.get("target_lang", "en")
    original_filename = options.get("original_filename", "pasted_text")

    result: dict = {
        "job_id": job_id,
        "original_file": original_filename,
        "source_lang": source_lang,
        "target_lang": target_lang,
        "engine": options.get("engine", settings.translate_engine),
        "errors": [],
    }

    try:
        # ── Step 1: Obtain source text ─────────────────────────────────────
        job_store.update_job(job_id, progress=10)

        if file_path and os.path.exists(file_path):
            logger.info("Extracting text from %s", file_path)
            source_text = _extract_text_from_file(file_path, settings.tika_url)
        else:
            source_text = options.get("text", "")

        if not source_text or not source_text.strip():
            raise ValueError("No source text found to translate.")

        result["char_count_source"] = len(source_text)
        job_store.update_job(job_id, progress=30)

        # ── Step 2: Translate ──────────────────────────────────────────────
        logger.info(
            "Translating %d chars: %s → %s (engine=%s)",
            len(source_text),
            source_lang,
            target_lang,
            result["engine"],
        )

        engine = get_engine(settings)
        chunks = _split_text(source_text)
        translated_chunks: list[str] = []

        for idx, chunk in enumerate(chunks):
            translated_chunks.append(engine.translate(chunk, source_lang, target_lang))
            progress = 30 + int(60 * (idx + 1) / len(chunks))
            job_store.update_job(job_id, progress=progress)

        translated_text = "".join(translated_chunks)
        result["char_count_translated"] = len(translated_text)
        result["chunk_count"] = len(chunks)
        result["final_text"] = translated_text

        # ── Step 3: Save outputs ───────────────────────────────────────────
        txt_path = translate_result_path(settings.result_dir, job_id)
        with open(txt_path, "w", encoding="utf-8") as fh:
            fh.write(translated_text)

        json_path = os.path.join(settings.result_dir, f"{job_id}.json")
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)

        job_store.update_job(
            job_id,
            status="completed",
            progress=100,
            result_path=json_path,
            text_path=txt_path,
        )
        logger.info("Translate job %s completed (%d chars out)", job_id, len(translated_text))

    except Exception as exc:
        logger.exception("Translate job %s failed: %s", job_id, exc)
        job_store.update_job(
            job_id,
            status="failed",
            progress=100,
            error=str(exc),
        )
