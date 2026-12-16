#!/usr/bin/env bash
set -euo pipefail
umask 077
target=$1
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
[[ "$(uname -s)" == Linux ]] || { echo "Требуется Linux" >&2; exit 1; }
case "$(uname -m)" in
  x86_64|amd64) asset_name=Xray-linux-64.zip ;;
  aarch64|arm64) asset_name=Xray-linux-arm64-v8a.zip ;;
  *) echo "Неподдерживаемая архитектура процессора" >&2; exit 1 ;;
esac
fetch() { curl -q --proto '=https' --proto-redir '=https' -fLSs --retry 2 --connect-timeout 10 --max-time 180 "$1" -o "$2"; }
version=${2:-latest}
if [[ "$version" == latest ]]; then release_url=https://api.github.com/repos/XTLS/Xray-core/releases/latest
else [[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Некорректная версия Xray" >&2; exit 1; }; release_url="https://api.github.com/repos/XTLS/Xray-core/releases/tags/$version"; fi
fetch "$release_url" "$work/release.json"
python3 - "$work/release.json" "$asset_name" > "$work/assets" <<'PY'
import json,re,sys
r=json.load(open(sys.argv[1],encoding='utf-8'))
if r.get('prerelease') or r.get('draft'):
    raise SystemExit('Последний релиз Xray не является стабильным')
assets={a['name']:a for a in r.get('assets',[])}
name=sys.argv[2]
asset=assets.get(name)
if not asset:
    raise SystemExit('В официальном стабильном релизе Xray отсутствует архив '+name)
url=asset.get('browser_download_url','')
expected=f"https://github.com/XTLS/Xray-core/releases/download/{r['tag_name']}/{name}"
if url!=expected:
    raise SystemExit('Ссылка на архив Xray не совпадает с официальным URL релиза')
digest=asset.get('digest') or ''
if not re.fullmatch(r'sha256:[a-fA-F0-9]{64}',digest):
    raise SystemExit('В метаданных выбранного asset Xray отсутствует SHA256')
print(url); print(digest[7:])
PY
mapfile -t urls < "$work/assets"
fetch "${urls[0]}" "$work/xray.zip"
expected=${urls[1]}
[[ "$expected" =~ ^[a-fA-F0-9]{64}$ ]] || { echo "Некорректная SHA256 в метаданных asset Xray" >&2; exit 1; }
printf '%s  %s\n' "$expected" "$work/xray.zip" | sha256sum -c -
python3 - "$work/xray.zip" "$target.tmp" <<'PY'
import sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    names=[n for n in z.namelist() if n.rsplit('/',1)[-1]=='xray']
    if len(names)!=1: raise SystemExit('В архиве Xray не найден единственный бинарный файл')
    with z.open(names[0]) as src, open(sys.argv[2],'wb') as dst:
        while True:
            block=src.read(1024*1024)
            if not block: break
            dst.write(block)
PY
chmod 700 "$target.tmp"
mv "$target.tmp" "$target"
"$target" version
