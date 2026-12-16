#!/bin/zsh
setopt null_glob
TS="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
VAR="${1:?사용법: ts-bind-exec.sh <변수명> <명령...>}"; shift
[ $# -ge 1 ] || { echo "[ts-bind-exec] 실행할 명령이 없다" >&2; exit 2; }
[ -x "$TS" ] || { echo "[ts-bind-exec] Tailscale CLI 없음: $TS" >&2; exit 1; }

IP=""
for _i in {1..60}; do            # 최대 약 120초 대기 (부팅 직후 Tailscale 기동 여유)
  IP="$("$TS" ip -4 2>/dev/null | head -1 | tr -d '[:space:]')"
  case "$IP" in
    100.*) break ;;              # tailnet CGNAT 대역만 인정
    *) IP="" ;;
  esac
  sleep 2
done
[ -n "$IP" ] || { echo "[ts-bind-exec] tailnet IP를 못 얻었다 — 실행하지 않는다(launchd가 재시도)" >&2; exit 1; }

echo "[ts-bind-exec] $VAR=$IP · exec $1" >&2
export "$VAR=$IP"
exec "$@"
