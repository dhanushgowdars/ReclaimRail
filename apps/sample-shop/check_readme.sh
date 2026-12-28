#!/bin/bash
# Follows the README of this folder in clean containers that hold only a copy of it. Needs Docker.
# Nothing outside is reached: the containers have no network, and nobody buys anything.
#   bash apps/sample-shop/check_readme.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
copy=$(mktemp -d)
name=sample-shop-readme-check
end() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$name" >/dev/null 2>&1 || true
  rm -rf "$copy"
}
trap end EXIT
cp "$here"/{shop.py,README.md,.env.example,Dockerfile} "$copy/"
cd "$copy"

# What a person would type into .env. Every value is made up.
password=$(openssl rand -hex 24)
sed "s/^\(SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID=\).*/\1acc_stranger/
s/^\(SAMPLE_SHOP_RAZORPAY_KEY_ID=\).*/\1rzp_test_madeup/
s/^\(SAMPLE_SHOP_RAZORPAY_KEY_SECRET=\).*/\1made-up-key-secret/
s/^\(SAMPLE_SHOP_SHARED_SECRET=\).*/\1$(openssl rand -hex 24)/
s/^\(SAMPLE_SHOP_STAFF_PASSWORD=\).*/\1$password/" .env.example >filled

# The blocks of the README, word for word.
block() { awk -v first="$1" 'index($0, first) == 1 {on = 1} on && /^```/ {exit} on' README.md; }
block 'set -a' >start.sh
block 'Get-Content .env' | grep -v '^python' >load.ps1
block 'docker build' | grep '^docker run' |
  sed "s/docker run --rm --name sample-shop/docker run -d --network none --name $name/; s/-v sample-shop-data/-v $name/; s/ -p [^ ]*//" >run.sh
for each in start.sh load.ps1 run.sh; do [ -s "$each" ] || { echo "not in the README: $each"; exit 1; }; done

cat >look.py <<'P'
import base64, sys, urllib.error, urllib.request

def get(path, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8100" + path, headers=headers)) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as problem:
        return problem.code, ""

staff = "Basic " + base64.b64encode(f"asha:{sys.argv[1]}".encode()).decode()
found = [get("/health")[0], get("/")[0], get("/staff")[0], get("/staff", Authorization=staff)[0]]
print("health, shop, staff without and with the password:", *found)
assert found == [200, 200, 401, 200] and "Buy" in get("/")[1]
P

echo "== the example without values, python:3.11-slim"
docker run --rm --network none -v "$copy:/given:ro" python:3.11-slim bash -c \
  'cp -r /given /tmp/shop; cd /tmp/shop; cp .env.example .env; . ./start.sh' && exit 1 || true
echo "== bash, python:3.11-slim"
docker run --rm --network none -v "$copy:/given:ro" python:3.11-slim bash -c \
  'cp -r /given /tmp/shop; cd /tmp/shop; cp filled .env; . ./start.sh & sleep 2; python3 look.py '"$password"
echo "== the Dockerfile"
cp filled .env
docker build -q -t reclaimrail-sample-shop .
bash run.sh
sleep 3
docker exec -i "$name" python - "$password" <look.py
docker restart -t 2 "$name" >/dev/null
sleep 3
docker exec -i "$name" python - "$password" <look.py
docker logs "$name"
echo "== PowerShell"
docker run --rm --network none -v "$copy:/given:ro" mcr.microsoft.com/powershell pwsh -NoProfile -Command '
  Copy-Item -Recurse /given /tmp/shop; Set-Location /tmp/shop; Copy-Item filled .env; . ./load.ps1
  $wanted = @(Get-Content .env | Where-Object { $_ -match "^\w+=." }).Count
  $found = @(Get-ChildItem Env:SAMPLE_SHOP_*).Count
  "values loaded: $found of $wanted"; if ($found -ne $wanted) { exit 1 }'
echo "== all good"
