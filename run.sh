#!/usr/bin/env bash
set -euo pipefail
umask 077
base=https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/main
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
case "$(uname -m)" in
  x86_64) arch=amd64-compatible ;;
  aarch64|arm64) arch=arm64 ;;
  *) echo "Unsupported CPU architecture" >&2; exit 1 ;;
esac
[[ "$(uname -s)" == Linux ]] || { echo "Linux required" >&2; exit 1; }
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
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
  python3 "$work/speedtest.py" "$@"
  exit
fi
fetch https://api.github.com/repos/MetaCubeX/mihomo/releases/latest "$work/release.json"
python3 - "$work/release.json" "$arch" > "$work/asset" <<'PY'
import json, sys, re
with open(sys.argv[1]) as f:
    release = json.load(f)
tag = release["tag_name"]
if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
    raise SystemExit("Unexpected Mihomo stable release tag")
name = f"mihomo-linux-{sys.argv[2]}-{tag}.gz"
for a in release["assets"]:
    if a["name"] == name:
        url = f"https://github.com/MetaCubeX/mihomo/releases/download/{tag}/{name}"
        if a["browser_download_url"] != url:
            raise SystemExit("Unexpected asset URL")
        digest = a.get("digest") or ""
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise SystemExit("Release asset has no valid SHA256 digest")
        print(url)
        print(digest[7:])
        break
else:
    raise SystemExit("No matching official Mihomo release asset")
PY
mapfile -t asset < "$work/asset"
fetch "${asset[0]}" "$work/mihomo.gz"
printf '%s  %s\n' "${asset[1]}" "$work/mihomo.gz" | sha256sum -c -
gzip -dc "$work/mihomo.gz" > "$work/mihomo"
chmod 700 "$work/mihomo"
"$work/mihomo" -v
python3 "$work/speedtest.py" --mihomo "$work/mihomo" "$@"
