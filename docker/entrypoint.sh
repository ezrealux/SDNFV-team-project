#!/usr/bin/env bash
set -euo pipefail

# 容器以 root 執行；結束時把產出目錄的擁有者改回 host 使用者
fix_owner() {
    if [ -n "${HOST_UID:-}" ]; then
        for d in /work/results /work/build; do
            [ -e "$d" ] && chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" "$d"
        done
    fi
    return 0
}
trap fix_owner EXIT

"$@"
