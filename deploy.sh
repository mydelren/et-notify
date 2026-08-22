#!/bin/sh
# 在目标机器上构建并启动 et-notify(与 easytier 同机、host 网络)。不触碰 easytier 容器。
# 用法: ./deploy.sh [ssh-target]
#   可用环境变量覆盖: BUILD_DIR, DATA_DIR, IMAGE_TAG, PLATFORM
set -eu
REMOTE="${1:?usage: ./deploy.sh <ssh-target>}"
SRC_DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
BUILD_DIR="${BUILD_DIR:-/opt/et-notify/build}"
DATA_DIR="${DATA_DIR:-/opt/et-notify/data}"
IMAGE_TAG="${IMAGE_TAG:-et-notify:0.1.0}"
PLATFORM="${PLATFORM:-linux/arm64}"

echo "rsync -> ${REMOTE}:${BUILD_DIR}"
ssh "$REMOTE" "mkdir -p '$BUILD_DIR' '$DATA_DIR'"
rsync -a --delete --exclude '.venv' --exclude '.git' --exclude '__pycache__' --exclude '.pytest_cache' \
  "$SRC_DIR/" "${REMOTE}:${BUILD_DIR}/"

ssh "$REMOTE" "set -eu
  cd '$BUILD_DIR'
  docker build --platform '$PLATFORM' -t '$IMAGE_TAG' .
  ET_DATA_DIR_HOST='$DATA_DIR' docker compose up -d
  sleep 2
  python3 -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8390/api/health', timeout=5).read().decode())\"
"
echo "deploy done (easytier container not touched)"
