#!/usr/bin/env bash
# Build the web app and publish web/dist to the gh-pages branch, which GitHub Pages serves at
# https://ahotimski00.github.io/conservation-network-map/. Run from anywhere: scripts/deploy_pages.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE="$(git -C "$ROOT" remote get-url origin)"
SRC="$(git -C "$ROOT" rev-parse --short HEAD)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ -n "$(git -C "$ROOT" status --porcelain -- web/src web/public web/index.html)" ]; then
  echo "web/ has uncommitted changes; commit them first so the deploy matches a commit." >&2
  exit 1
fi

(cd "$ROOT/web" && npm run build --silent)
cp -R "$ROOT/web/dist/." "$TMP/"
touch "$TMP/.nojekyll"
cd "$TMP"
git init -q -b gh-pages
git add -A
git -c user.name="$(git -C "$ROOT" config user.name)" -c user.email="$(git -C "$ROOT" config user.email)" \
  commit -q -m "Deploy site from master $SRC"
git push -q -f "$REMOTE" gh-pages
echo "Pushed gh-pages from $SRC. GitHub Pages rebuilds in about a minute."
