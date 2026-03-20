"""Pre-download argostranslate language-pair models.

Run this once to avoid first-request latency when using the free offline
translation engine.  Models are stored in ARGOS_PACKAGES_DIR (defaults to
data/argos-packages) which is covered by the existing Docker volume, so
packages downloaded here persist across container restarts.

Usage:
    # Default pairs (en↔fr, en↔de, en↔es)
    python scripts/warm_translate.py

    # Custom target languages (always paired with English)
    python scripts/warm_translate.py --langs fr de es pt it zh ja ko ru ar

    # Inside Docker
    docker exec -it fileforge-ocr python scripts/warm_translate.py
"""

import argparse
import logging
import os
import sys

# Ensure project root is on the path when run directly.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_LANGS = ["fr", "de", "es"]

# All pairs that will be downloaded: en→X and X→en for each target language.
DIRECTION_PAIRS = [("en", lang) for lang in DEFAULT_LANGS] + [
    (lang, "en") for lang in DEFAULT_LANGS
]


def _set_packages_dir() -> None:
    """Apply ARGOS_PACKAGES_DIR env var so argostranslate uses our path."""
    packages_dir = os.environ.get("ARGOS_PACKAGES_DIR", "data/argos-packages")
    os.makedirs(packages_dir, exist_ok=True)
    # argostranslate respects ARGOS_PACKAGES_DIR natively in v2+
    os.environ.setdefault("ARGOS_PACKAGES_DIR", packages_dir)
    logger.info("Package directory: %s", os.path.abspath(packages_dir))


def download_pairs(pairs: list[tuple[str, str]]) -> None:
    try:
        import argostranslate.package as argpkg
        import argostranslate.settings as argos_settings
        import pathlib
        import json
    except ImportError:
        logger.error(
            "argostranslate is not installed. Run: pip install argostranslate>=2.0.0"
        )
        sys.exit(1)

    logger.info("Fetching package index …")
    # Use requests instead of urllib so macOS certificate issues are avoided.
    try:
        import requests as _req
        resp = _req.get(str(argos_settings.remote_package_index), timeout=30)
        resp.raise_for_status()
        local_index = pathlib.Path(str(argos_settings.local_package_index))
        local_index.parent.mkdir(parents=True, exist_ok=True)
        local_index.write_bytes(resp.content)
        logger.info("Package index saved to %s", local_index)
    except Exception as exc:
        logger.error("Failed to download package index: %s", exc)
        sys.exit(1)

    available = argpkg.get_available_packages()

    requested = set(pairs)
    installed = {
        (pkg.from_code, pkg.to_code)
        for pkg in argpkg.get_installed_packages()
    }

    to_download = requested - installed
    if not to_download:
        logger.info("All requested language pairs are already installed.")
        return

    logger.info(
        "%d pair(s) to download: %s",
        len(to_download),
        ", ".join(f"{f}→{t}" for f, t in sorted(to_download)),
    )

    pkg_map = {(p.from_code, p.to_code): p for p in available}
    errors: list[str] = []

    for from_code, to_code in sorted(to_download):
        pkg = pkg_map.get((from_code, to_code))
        if pkg is None:
            logger.warning("No package available for %s→%s — skipping.", from_code, to_code)
            errors.append(f"{from_code}→{to_code}")
            continue
        approx_mb = getattr(pkg, "size", None)
        size_hint = f" (~{approx_mb // 1_000_000} MB)" if approx_mb else ""
        logger.info("Downloading %s→%s%s …", from_code, to_code, size_hint)
        try:
            argpkg.install_from_path(pkg.download())
            logger.info("  ✓ installed %s→%s", from_code, to_code)
        except Exception as exc:
            logger.error("  ✗ failed %s→%s: %s", from_code, to_code, exc)
            errors.append(f"{from_code}→{to_code}")

    if errors:
        logger.warning("Failed pairs: %s", ", ".join(errors))
        sys.exit(1)
    else:
        logger.info("All pairs downloaded successfully.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pre-download argostranslate language-pair models."
    )
    parser.add_argument(
        "--langs",
        nargs="+",
        default=DEFAULT_LANGS,
        metavar="LANG",
        help=(
            "ISO 639-1 target language codes to pair with English "
            f"(default: {' '.join(DEFAULT_LANGS)})"
        ),
    )
    args = parser.parse_args()

    _set_packages_dir()

    target_langs = [lang.strip().lower() for lang in args.langs]
    pairs = [(f, t) for lang in target_langs for f, t in [("en", lang), (lang, "en")]]
    download_pairs(pairs)


if __name__ == "__main__":
    main()
