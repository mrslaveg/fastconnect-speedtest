#!/usr/bin/env bash
set -euo pipefail
umask 077
target=$1
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
case "$(uname -m)" in
  x86_64) arch=amd64-compatible ;;
  aarch64|arm64) arch=arm64 ;;
  *) echo "Неподдерживаемая архитектура процессора" >&2; exit 1 ;;
esac
[[ "$(uname -s)" == Linux ]] || { echo "Требуется Linux" >&2; exit 1; }
fetch() { curl -q --proto '=https' --proto-redir '=https' -fLSs --retry 2 --connect-timeout 10 --max-time 180 "$1" -o "$2"; }
version=${2:-latest}
if [[ "$version" == latest ]]; then release_url=https://api.github.com/repos/MetaCubeX/mihomo/releases/latest
else [[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Некорректная версия Mihomo" >&2; exit 1; }; release_url="https://api.github.com/repos/MetaCubeX/mihomo/releases/tags/$version"; fi
fetch "$release_url" "$work/release.json"
python3 - "$work/release.json" "$arch" > "$work/asset" <<'PY'
import json, sys, re
with open(sys.argv[1]) as f:
    release = json.load(f)
tag = release["tag_name"]
if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
    raise SystemExit("Неожиданный тег стабильного релиза Mihomo")
name = f"mihomo-linux-{sys.argv[2]}-{tag}.gz"
for a in release["assets"]:
    if a["name"] == name:
        url = f"https://github.com/MetaCubeX/mihomo/releases/download/{tag}/{name}"
        if a["browser_download_url"] != url:
            raise SystemExit("Неожиданный URL файла релиза")
        digest = a.get("digest") or ""
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise SystemExit("В метаданных релиза отсутствует корректная SHA256")
        print(url)
        print(digest[7:])
        break
else:
    raise SystemExit("Не найден подходящий файл официального релиза Mihomo")
PY
mapfile -t asset < "$work/asset"
fetch "${asset[0]}" "$work/mihomo.gz"
printf '%s  %s\n' "${asset[1]}" "$work/mihomo.gz" | sha256sum -c -
gzip -dc "$work/mihomo.gz" > "$target.tmp"
chmod 700 "$target.tmp"
mv "$target.tmp" "$target"
"$target" -v
