#!/usr/bin/env bash
# Restores the development environment after the container is rebuilt. Needs no root, and can be
# run again at any time. Python packages come from uv.lock.
set -euo pipefail
cd "$(dirname "$0")/.."

UV_VERSION=0.14.0 # when changing it, take both checksums from the release's *.sha256 files
bin="$HOME/.local/bin"
export PATH="$bin:$PATH"

if [ "$(uv --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
  case "$(uname -m)" in
    x86_64) arch=x86_64 sha=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9 ;;
    aarch64 | arm64) arch=aarch64 sha=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef ;;
    *) echo "no uv checksum recorded for $(uname -m)" >&2; exit 1 ;;
  esac
  name="uv-$arch-unknown-linux-gnu"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  curl -sSfL -o "$tmp/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz"
  echo "$sha  $tmp/uv.tar.gz" | sha256sum -c --quiet -
  tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
  mkdir -p "$bin"
  install -m 755 "$tmp/$name/uv" "$tmp/$name/uvx" "$bin/"
fi
echo "uv $(uv --version | cut -d' ' -f2)"

# The scripts in .venv hold the absolute path they were made in, so a moved .venv does not work.
if [ -d .venv ] && ! head -n 1 .venv/bin/pytest 2>/dev/null | grep -qF "$PWD/.venv/bin/python"; then
  echo "recreating .venv (it is incomplete or was made in another folder)"
  rm -rf .venv
fi
uv sync --locked --quiet
echo "python $(.venv/bin/python -c 'import platform; print(platform.python_version())'), packages as in uv.lock"
