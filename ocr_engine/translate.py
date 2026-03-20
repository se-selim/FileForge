"""Translation engine abstraction.

Supports two backends:
  - argos:  argostranslate (offline, free, downloads ML models on demand)
  - aws:    AWS Translate via boto3 (requires IAM credentials in Settings)
"""

import logging
import os
import sys
from types import ModuleType

logger = logging.getLogger(__name__)

# Guard so we only fetch the argostranslate package index once per process.
_argos_index_fetched: bool = False


def _patch_argos_networking() -> None:
    """Monkey-patch argostranslate.networking.get to use requests.

    argostranslate uses urllib.request for all downloads (index and models).
    On macOS Python, urllib doesn't have system certificates, causing SSL
    failures.  requests bundles certifi and works correctly.  We replace the
    low-level get() function once; get_from() calls get() so both are fixed.
    """
    key = "_argos_networking_patched"
    import sys
    if sys.modules.get(key):
        return

    try:
        import argostranslate.networking as _net
        import requests as _req

        _original_get_protocol = _net.get_protocol

        def _requests_get(url: str, retry_count: int = 3):
            if _original_get_protocol(url) not in {"http", "https"}:
                return None
            for attempt in range(retry_count + 1):
                try:
                    resp = _req.get(url, timeout=120, headers={"User-Agent": "ArgosTranslate"})
                    resp.raise_for_status()
                    return resp.content
                except Exception as exc:
                    logger.debug("argos download attempt %d failed: %s", attempt + 1, exc)
            return None

        _net.get = _requests_get
        # Mark as patched using a sentinel in sys.modules
        import types
        sys.modules[key] = types.ModuleType(key)
        logger.debug("argostranslate.networking patched to use requests")
    except Exception as exc:
        logger.warning("Could not patch argostranslate networking: %s", exc)


def _patch_argos_sbd() -> None:
    """Inject a stub argostranslate.sbd so spacy/stanza are never imported.

    argostranslate.translate imports several sentence-boundary-detection classes
    from argostranslate.sbd, which in turn imports spacy.  spacy uses Pydantic
    v1 internals that break on Python 3.14+.  We don't need real sentence
    splitting because translate_pipeline.py already chunks text before calling
    the engine, so stubs that treat the whole input as one sentence are safe.
    """
    key = "argostranslate.sbd"
    if key in sys.modules:
        return

    stub = ModuleType(key)

    class _BaseSentencizer:
        def __init__(self, pkg=None):
            self.pkg = pkg

        def split_sentences(self, text: str) -> list:
            return [text]

    stub.ISentenceBoundaryDetectionModel = _BaseSentencizer  # type: ignore[attr-defined]
    stub.SpacySentencizerSmall = _BaseSentencizer            # type: ignore[attr-defined]
    stub.MiniSBDSentencizer = _BaseSentencizer               # type: ignore[attr-defined]
    stub.StanzaSentencizer = _BaseSentencizer                # type: ignore[attr-defined]
    # argostranslate.sbd also exposes a module-level sbd() helper used in some paths
    stub.sbd = lambda text: [text]                           # type: ignore[attr-defined]

    sys.modules[key] = stub


# Argostranslate uses ISO 639-1 two-letter codes as-is.
# Expose a canonical set for validation.
SUPPORTED_LANGS = {
    "auto",
    # All languages available in the argostranslate package index
    "ar", "az", "bg", "bn", "ca", "cs", "da", "de", "el", "en",
    "eo", "es", "et", "eu", "fa", "fi", "fr", "ga", "gl", "he",
    "hi", "hu", "id", "it", "ja", "ko", "ky", "lt", "lv", "ms",
    "nb", "nl", "pb", "pl", "pt", "ro", "ru", "sk", "sl", "sq",
    "sv", "th", "tl", "tr", "uk", "ur", "vi", "zh", "zt",
}


def _fetch_argos_index() -> None:
    """Download the argostranslate package index using `requests`.

    `argostranslate.package.update_package_index()` uses `urllib.request`
    which on macOS Python does not have access to system certificates, causing
    SSL errors.  `requests` bundles `certifi` and works reliably.

    If the download fails a pre-seeded empty list is written so that
    `get_available_packages()` never recurses infinitely.
    """
    import json
    import pathlib

    import argostranslate.settings as argos_settings

    index_url: str = str(argos_settings.remote_package_index)
    local_index: pathlib.Path = pathlib.Path(str(argos_settings.local_package_index))
    local_index.parent.mkdir(parents=True, exist_ok=True)

    try:
        import requests as _req
        resp = _req.get(index_url, timeout=30)
        resp.raise_for_status()
        local_index.write_bytes(resp.content)
        logger.info("argostranslate package index downloaded successfully")
    except Exception as exc:
        logger.warning(
            "Could not download argostranslate package index (%s). "
            "Writing empty index to prevent recursion — "
            "translation may fail if no packages are cached.",
            exc,
        )
        # Write an empty JSON array so get_available_packages() doesn't recurse.
        if not local_index.exists():
            local_index.write_text("[]", encoding="utf-8")


class ArgosTranslateEngine:
    """Offline translation using argostranslate."""

    def __init__(self, packages_dir: str):
        self.packages_dir = packages_dir
        os.makedirs(packages_dir, exist_ok=True)
        # Tell argostranslate where to store packages
        os.environ.setdefault("ARGOS_PACKAGES_DIR", packages_dir)

    def _ensure_package(self, from_code: str, to_code: str) -> None:
        """Download the language pair package if not already installed."""
        global _argos_index_fetched
        _patch_argos_networking()
        _patch_argos_sbd()
        import argostranslate.package as argpkg
        import argostranslate.translate as argtrans

        installed = argtrans.get_installed_languages()
        installed_codes = {lang.code for lang in installed}
        if from_code in installed_codes and to_code in installed_codes:
            # Verify the pair is actually supported
            for lang in installed:
                if lang.code == from_code:
                    for tl in lang.translations_to:
                        if tl.to_lang.code == to_code:
                            return  # Already installed

        logger.info("Downloading argostranslate package: %s → %s", from_code, to_code)
        _patch_argos_networking()
        _patch_argos_sbd()
        if not _argos_index_fetched:
            _fetch_argos_index()
            _argos_index_fetched = True
        available = argpkg.get_available_packages()
        matching = [
            pkg for pkg in available
            if pkg.from_code == from_code and pkg.to_code == to_code
        ]
        if not matching:
            raise ValueError(
                f"argostranslate: no package available for {from_code} → {to_code}"
            )
        pkg = matching[0]
        argpkg.install_from_path(pkg.download())
        logger.info("Installed argostranslate package: %s → %s", from_code, to_code)

    # langdetect code → argostranslate code mappings for codes that differ
    _LANG_CODE_MAP: dict = {
        "zh-cn": "zh",
        "zh-tw": "zt",
        "pt-br": "pb",
    }

    def _detect_language(self, text: str) -> str | None:
        """Detect the language of *text* using langdetect.

        Returns the argostranslate-compatible ISO 639-1 code, or None on failure.
        """
        try:
            from langdetect import detect
            code = detect(text)
            # Map any langdetect-specific variants to argostranslate codes
            return self._LANG_CODE_MAP.get(code, code)
        except Exception as exc:
            logger.debug("Language detection failed: %s", exc)
            return None

    def _translate_pair(self, text: str, from_code: str, to_code: str) -> str:
        """Translate *text* for a single, directly-supported language pair.

        Requires that the ``from_code → to_code`` package is already installed
        (or will be installed by :meth:`_ensure_package`).
        """
        import argostranslate.translate as argtrans

        self._ensure_package(from_code, to_code)

        installed = argtrans.get_installed_languages()
        from_lang = next((l for l in installed if l.code == from_code), None)
        if from_lang is None:
            raise ValueError(f"argostranslate: language '{from_code}' not found after install")

        to_lang = next((l for l in installed if l.code == to_code), None)
        translation = from_lang.get_translation(to_lang)
        if translation is None:
            raise ValueError(
                f"argostranslate: no translation object for {from_code} → {to_code}"
            )

        return translation.translate(text)

    def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        """Translate *text* from *source_lang* to *target_lang*.

        When *source_lang* is ``"auto"``, langdetect is used to detect the
        source language.  If detection fails the original text is returned with
        a warning.

        argostranslate only provides direct ``X ↔ en`` pairs.  For any pair
        that doesn't involve English both directions are chained through English
        as a pivot: ``source → en → target``.
        """
        _patch_argos_networking()
        _patch_argos_sbd()

        to_code = target_lang

        if source_lang == "auto":
            from_code = self._detect_language(text)
            if from_code is None:
                logger.warning(
                    "Could not detect source language — returning original text."
                )
                return text
        else:
            from_code = source_lang

        if from_code == to_code:
            return text

        # argostranslate only has X↔en pairs.  Use English as a pivot when
        # neither the source nor the target is English.
        if from_code != "en" and to_code != "en":
            logger.info(
                "No direct argostranslate package for %s→%s; "
                "pivoting through English.",
                from_code,
                to_code,
            )
            english_text = self._translate_pair(text, from_code, "en")
            return self._translate_pair(english_text, "en", to_code)

        return self._translate_pair(text, from_code, to_code)


class AWSTranslateEngine:
    """Cloud translation using AWS Translate via boto3."""

    def __init__(self, access_key: str, secret_key: str, region: str):
        self._access_key = access_key
        self._secret_key = secret_key
        self._region = region
        self._client = None  # lazy init

    def _get_client(self):
        if self._client is None:
            try:
                import boto3
            except ImportError as exc:
                raise ImportError(
                    "boto3 is required for AWS Translate. Install it with: pip install boto3"
                ) from exc
            if not self._access_key or not self._secret_key:
                raise ValueError(
                    "AWS_TRANSLATE_ACCESS_KEY and AWS_TRANSLATE_SECRET_KEY must be set "
                    "to use the AWS Translate engine."
                )
            self._client = boto3.client(
                "translate",
                region_name=self._region,
                aws_access_key_id=self._access_key,
                aws_secret_access_key=self._secret_key,
            )
        return self._client

    def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        """Translate *text* using AWS Translate.

        *source_lang* may be ``"auto"`` — AWS Translate supports automatic
        source language detection natively.
        """
        if not text.strip():
            return text

        client = self._get_client()
        aws_source = "auto" if source_lang == "auto" else source_lang
        response = client.translate_text(
            Text=text,
            SourceLanguageCode=aws_source,
            TargetLanguageCode=target_lang,
        )
        return response["TranslatedText"]


def get_engine(settings):
    """Return the configured translation engine instance."""
    engine_name = settings.translate_engine
    if engine_name == "aws":
        return AWSTranslateEngine(
            access_key=settings.aws_translate_access_key,
            secret_key=settings.aws_translate_secret_key,
            region=settings.aws_translate_region,
        )
    # Default: argostranslate
    return ArgosTranslateEngine(packages_dir=settings.argos_packages_dir)
