#!/bin/sh
# Builds an amd64 FileForge image tarball for UGOS "Image → Local → New Image → From NAS".
# (The NAS is x86-64; this Mac is arm64.)  Usage:  deploy/nas/build-image.sh [tag] [--test]
set -e
cd "$(dirname "$0")/../.."
TAG="${1:-$(date +%Y%m%d-%H%M)}"
docker buildx build --platform linux/amd64 -t fileforge:local -t "fileforge:$TAG" --load .
if [ "$2" = "--test" ]; then
  docker run --rm --platform linux/amd64 --user root -e FLASK_ENV=development \
    -v "$PWD/tests:/app/tests:ro" -v "$PWD/requirements-dev.txt:/app/requirements-dev.txt:ro" \
    fileforge:local sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q -p no:cacheprovider tests"
fi
mkdir -p deploy/nas/dist
docker save fileforge:local | gzip > "deploy/nas/dist/fileforge-amd64-$TAG.tar.gz"
echo "Image: deploy/nas/dist/fileforge-amd64-$TAG.tar.gz"
