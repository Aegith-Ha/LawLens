#!/usr/bin/env bash
# Tailscale 이 연결돼 있는지 확인하고(꺼져 있으면 켜고) lawlens Docker 서비스를 올린다.
#
# docker-compose.override.yml(커밋하지 않는 이 기기 전용 파일)이 PostgreSQL(5432)·Milvus(19530, 9091)·Attu(3000)
# 포트를 Tailscale IP 에도 묶어서, tailscale0 에 그 IP 가 없을 때 올리면
# lawlens-postgres·milvus-standalone·milvus-attu·milvus-backup 이 뜨지 않는다.
# 다 올린 뒤에는 Tailscale IP 로 묶은 포트가 실제로 열렸는지 확인한다.
#
# 사용법: scripts/start.sh [서비스...]   (서비스를 주면 docker compose up -d 에 그대로 넘긴다)
set -euo pipefail

cd "$(dirname "$0")/.."

OVERRIDE=docker-compose.override.yml
TS_IFACE=tailscale0
WAIT_SECS=30

die() { echo "오류: $*" >&2; exit 1; }

command -v tailscale >/dev/null || die "tailscale 명령이 없습니다."
command -v docker >/dev/null || die "docker 명령이 없습니다."
[[ -f $OVERRIDE ]] || die "$OVERRIDE 가 없습니다. Tailscale IP 로 포트를 여는 설정을 이 파일에 넣어 주세요."

# 1. tailscaled 데몬
if ! systemctl is-active --quiet tailscaled; then
  echo "▶ tailscaled 가 꺼져 있어 시작합니다 (sudo 필요)"
  sudo systemctl start tailscaled
  for _ in $(seq "$WAIT_SECS"); do
    tailscale status --json >/dev/null 2>&1 && break
    sleep 1
  done
fi

# 2. Tailscale 연결 (연결 안 된 상태면 tailscale status 가 0 이 아닌 값으로 끝난다)
if ! tailscale status >/dev/null 2>&1; then
  echo "▶ Tailscale 이 연결돼 있지 않아 연결합니다 (sudo 필요)"
  sudo tailscale up
fi

# 3. tailscale0 에 IP 가 실제로 붙을 때까지 기다린다
ts_ip=""
for _ in $(seq "$WAIT_SECS"); do
  ts_ip=$(tailscale ip -4 2>/dev/null | head -n1 || true)
  if [[ -n $ts_ip ]] && ip -4 -o addr show dev "$TS_IFACE" 2>/dev/null | grep -qF " $ts_ip/"; then
    break
  fi
  ts_ip=""
  sleep 1
done
[[ -n $ts_ip ]] || die "${WAIT_SECS}초 안에 $TS_IFACE 에 Tailscale IP 가 붙지 않았습니다."
echo "✔ Tailscale 연결됨: $ts_ip"

# 4. override 파일이 지금 Tailscale IP 를 쓰는지 확인 (기기를 다시 등록하면 IP 가 바뀔 수 있다)
grep -qF "\"$ts_ip:" "$OVERRIDE" \
  || die "$OVERRIDE 에 현재 Tailscale IP($ts_ip) 가 없습니다. 포트 설정의 IP 를 바꿔 주세요."

# 5. Docker 서비스 올리기
docker info >/dev/null 2>&1 || die "Docker 데몬에 연결할 수 없습니다."
echo "▶ docker compose up -d $*"
docker compose up -d "$@"
docker compose ps --format 'table {{.Name}}\t{{.Status}}\t{{.Ports}}'

# 6. Tailscale IP 로 묶은 포트가 열렸는지 확인 (서비스를 골라 올린 경우 나머지는 닫혀 있을 수 있다)
echo
echo "▶ Tailscale 포트 확인 ($ts_ip)"
closed=0
for port in $(grep -oE "\"$ts_ip:[0-9]+:" "$OVERRIDE" | cut -d: -f2 | sort -un); do
  if timeout 3 bash -c "</dev/tcp/$ts_ip/$port" 2>/dev/null; then
    echo "  ✔ $port 열림"
  else
    echo "  ✘ $port 닫힘"
    closed=1
  fi
done
exit "$closed"
