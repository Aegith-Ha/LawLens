#!/usr/bin/env bash
# 검색 서버 로그를 본다.
#
#   scripts/fastAPI_show.sh          # 최근 50줄, 이후 새 로그를 계속 보여준다 (Ctrl+C 로 빠져나옴)
#   scripts/fastAPI_show.sh 200      # 최근 200줄부터
#
# Ctrl+C 는 로그 보기만 끝낸다. 서버는 계속 동작한다.
set -euo pipefail

cd "$(dirname "$0")/.."

LOG=logs/fastapi.log

if [[ ! -f $LOG ]]; then
    echo "로그 파일이 없다 ($LOG)."
    exit 0
fi

exec tail -n "${1:-50}" -F "$LOG"
