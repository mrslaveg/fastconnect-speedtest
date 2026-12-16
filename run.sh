#!/usr/bin/env bash
set -euo pipefail
umask 077
base=https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/develop/v0.3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
if ! command -v python3 >/dev/null || ! command -v gzip >/dev/null || ! python3 -c 'import yaml' 2>/dev/null; then
  echo "Installing required system packages (administrator access required)..."
  elevate=()
  if [[ $EUID -ne 0 ]]; then
    command -v sudo >/dev/null || { echo "Install python3, PyYAML and gzip manually." >&2; exit 1; }
    elevate=(sudo)
  fi
  if command -v apt-get >/dev/null; then
    "${elevate[@]}" apt-get update
    "${elevate[@]}" apt-get install -y python3 python3-yaml gzip ca-certificates curl
  elif command -v dnf >/dev/null; then
    "${elevate[@]}" dnf install -y python3 python3-pyyaml gzip ca-certificates curl
  else
    echo "Install python3, PyYAML, gzip and curl manually." >&2; exit 1
  fi
fi
fetch() { curl -q --proto '=https' --proto-redir '=https' -fLSs --retry 2 --connect-timeout 10 --max-time 180 "$1" -o "$2"; }
fetch "$base/speedtest.py" "$work/speedtest.py"
fetch "$base/mihomo.sh" "$work/mihomo.sh"
python3 "$work/speedtest.py" "$@"
