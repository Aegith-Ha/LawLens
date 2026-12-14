#!/usr/bin/env bash
# 검색 서버를 백그라운드로 띄운다. 터미널을 닫아도 계속 동작한다.
# 이미 실행 중이면 끄고 다시 띄운다 (재시작).
# 검색 모델 예열까지 끝난 뒤에 돌아오므로, 끝나면 첫 검색부터 바로 빠르다.
# Milvus · PostgreSQL 은 미리 켜 둬야 한다 (docker compose up -d).
#
#   scripts/fastAPI_start.sh                     # http://localhost:8000/
#   scripts/fastAPI_start.sh --host 0.0.0.0      # 추가 인자는 uvicorn 에 그대로 넘어간다
#
# 로그: scripts/fastAPI_show.sh
# 끌 때: scripts/fastAPI_stop.sh
set -euo pipefail

cd "$(dirname "$0")/.."

LOG=logs/fastapi.log
PIDFILE=logs/fastapi.pid

if [[ -f $PIDFILE ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    echo "▶ 이미 실행 중이라 재시작한다"
    scripts/fastAPI_stop.sh
fi
if curl -s -o /dev/null localhost:8000/health; then
    echo "8000 포트를 이미 다른 프로세스가 쓰고 있다." >&2
    exit 1
fi

mkdir -p logs
# setsid + nohup: 터미널 세션과 분리해 터미널을 닫아도(SIGHUP) 죽지 않게 한다.
# setsid 로 새 프로세스 그룹의 리더가 되므로 종료 때 그룹 전체(uv + uvicorn)를 한 번에 끌 수 있다.
setsid nohup uv run uvicorn lawlens.main:app "$@" >>"$LOG" 2>&1 </dev/null &
pid=$!
echo "$pid" >"$PIDFILE"

# 검색 모델(bge-m3) 예열이 끝날 때까지 기다린다. 예열 중에 검색하면 그 검색이 로딩 시간만큼 느려진다.
TIMEOUT=${TIMEOUT:-120}   # 예열을 기다리는 최대 시간(초). 모델을 처음 내려받을 때는 더 걸린다
echo "▶ 검색 서버 시작 (PID: $pid). 검색 모델 예열 중…"
SECONDS=0
while ((SECONDS < TIMEOUT)); do
    if ! kill -0 "$pid" 2>/dev/null; then
        rm -f "$PIDFILE"
        echo "서버가 시작 직후 종료됐다. 로그 확인: tail -n 50 $LOG" >&2
        exit 1
    fi
    health=$(curl -s --max-time 2 localhost:8000/health || true)
    case $health in
        *'"model":"ready"'*)
            echo "▶ 검색 준비 완료 (${SECONDS}초)  http://localhost:8000/"
            echo "  로그: scripts/fastAPI_show.sh  종료: scripts/fastAPI_stop.sh"
            exit 0
            ;;
        *'"model":"error"'*)
            echo "서버는 떴지만 검색 모델을 불러오지 못했다 (Milvus 연결 실패 등). 로그 확인: tail -n 50 $LOG" >&2
            exit 1
            ;;
    esac
    sleep 0.5
done

echo "${TIMEOUT}초 안에 예열이 끝나지 않았다 (프로세스는 실행 중, PID: $pid). 로그 확인: tail -f $LOG" >&2
exit 1
