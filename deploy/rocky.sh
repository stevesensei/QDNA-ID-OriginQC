#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

if [[ $(uname -m) != x86_64 ]]; then
    echo "本部署包需要 x86_64 主机。" >&2
    exit 1
fi
docker compose version
docker info >/dev/null

if [[ ! -e .env ]]; then
    uid=$(id -u)
    gid=$(id -g)
    if [[ $uid == 0 ]]; then
        uid=10001
        gid=10001
    fi
    key=${QC_API:-}
    if [[ -z $key ]]; then
        read -rs -p "输入本源量子 QC_API（隐藏输入） " key
        echo
    fi
    if [[ -z ${key//[[:space:]]/} || $key == *"'"* || $key == *$'\n'* || $key == *$'\r'* ]]; then
        echo "QC_API 不能为空或包含换行、单引号。" >&2
        exit 1
    fi
    if [[ ! -d qdna_data ]]; then
        install -d -m 700 -o "$uid" -g "$gid" qdna_data
    elif [[ $uid != $(stat -c %u qdna_data) ]]; then
        echo "请先将专用目录 qdna_data 及其内容的属主设置为 $uid:$gid，再运行部署脚本。" >&2
        exit 1
    fi
    printf "QC_API='%s'\nQDNA_UID=%s\nQDNA_GID=%s\n" "$key" "$uid" "$gid" >.env
    unset key
fi
chmod 600 .env
docker compose config --quiet
if [[ -f qdna-image.tar ]]; then
    docker load -i qdna-image.tar
    docker compose up -d --no-build --pull never --wait --wait-timeout 90
else
    docker compose up -d --build --wait --wait-timeout 90
fi
docker compose ps
