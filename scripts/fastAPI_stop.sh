#!/usr/bin/env bash
# scripts/fastAPI_start.sh 로 띄운 검색 서버를 끈다. (Docker 컨테이너는 건드리지 않는다)
#
#   scripts/fastAPI_stop.sh
set -euo pipefail

cd "$(dirname "$0")/.."

PIDFILE=logs/fastapi.pid
TIMEOUT=${TIMEOUT:-10}   # 정상 종료를 기다리는 최대 시간(초), 넘으면 강제 종료

if [[ ! -f $PIDFILE ]]; then
    echo "실행 중인 검색 서버가 없다 ($PIDFILE 없음)."
    exit 0
fi

pid=$(cat "$PIDFILE")
if ! kill -0 "$pid" 2>/dev/null; then
    echo "검색 서버(PID: $pid)는 이미 종료됐다."
    rm -f "$PIDFILE"
    exit 0
fi

# 음수 PID = 프로세스 그룹 전체 (uv run 과 그 자식 uvicorn)
echo "▶ 검색 서버 종료 (PID: $pid)"
kill -TERM -- "-$pid" 2>/dev/null || true

for ((i = 0; i < TIMEOUT; i++)); do
    if ! kill -0 -- "-$pid" 2>/dev/null; then
        rm -f "$PIDFILE"
        echo "▶ 종료 완료"
        exit 0
    fi
    sleep 1
done

echo "▶ ${TIMEOUT}초 안에 끝나지 않아 강제 종료"
kill -KILL -- "-$pid" 2>/dev/null || true
rm -f "$PIDFILE"
