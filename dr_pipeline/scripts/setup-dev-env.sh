#!/usr/bin/env bash
# Restores the development environment after the container is rebuilt. Needs no root, and can be
# run again at any time. Python packages come from uv.lock.
set -euo pipefail
cd "$(dirname "$0")/.."

# When changing a version, take both checksums from the release's own checksum files.
UV_VERSION=0.14.0
UV_SHA_X86_64=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
UV_SHA_AARCH64=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef
GH_VERSION=2.108.0
GH_SHA_X86_64=09e70fd99387e52be0194131aafbac111d3404970ccc0a936f77654bba5f691e
GH_SHA_AARCH64=46bb1b078dc84ce817b6a14dc1eeb3e1d7c7e6c16f61a84b73ed8a2f4466df02
bin="$HOME/.local/bin"
export PATH="$bin:$PATH"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$bin"

fetch() { # <url of a .tar.gz> <sha256>: checks it and unpacks it into $tmp
  curl -sSfL -o "$tmp/download.tar.gz" "$1"
  echo "$2  $tmp/download.tar.gz" | sha256sum -c --quiet -
  tar -xzf "$tmp/download.tar.gz" -C "$tmp"
}

case "$(uname -m)" in
  x86_64) arch=x86_64 gh_arch=amd64 uv_sha=$UV_SHA_X86_64 gh_sha=$GH_SHA_X86_64 ;;
  aarch64 | arm64) arch=aarch64 gh_arch=arm64 uv_sha=$UV_SHA_AARCH64 gh_sha=$GH_SHA_AARCH64 ;;
  *) echo "no checksums recorded for $(uname -m)" >&2; exit 1 ;;
esac

if [ "$(uv --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
  name="uv-$arch-unknown-linux-gnu"
  fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz" "$uv_sha"
  install -m 755 "$tmp/$name/uv" "$tmp/$name/uvx" "$bin/"
fi
echo "uv $(uv --version | cut -d' ' -f2)"

# GitHub's command line tool, for pull requests and CI results. CI itself does not need it.
if [ -z "${CI:-}" ]; then
  if [ "$(gh --version 2>/dev/null | head -n 1 | cut -d' ' -f3)" != "$GH_VERSION" ]; then
    name="gh_${GH_VERSION}_linux_$gh_arch"
    fetch "https://github.com/cli/cli/releases/download/v$GH_VERSION/$name.tar.gz" "$gh_sha"
    install -m 755 "$tmp/$name/bin/gh" "$bin/"
  fi
  echo "gh $GH_VERSION"
fi

# The scripts in .venv hold the absolute path they were made in, so a moved .venv does not work.
if [ -d .venv ] && ! head -n 1 .venv/bin/pytest 2>/dev/null | grep -qF "$PWD/.venv/bin/python"; then
  echo "recreating .venv (it is incomplete or was made in another folder)"
  rm -rf .venv
fi
uv sync --locked --quiet
echo "python $(.venv/bin/python -c 'import platform; print(platform.python_version())'), packages as in uv.lock"
