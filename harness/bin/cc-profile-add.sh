#!/bin/zsh
# cc-profile-add.sh <label> — 새 계정 프로필 로그인(CLI). 앱에서는 계정칩 '+ 계정 추가'가 더 편함(폰만으로).
#   각 계정을 자기 CLAUDE_CONFIG_DIR 프로필에 1회 login → 이후 cc-profile-use.sh 로 즉시 전환(브라우저 불필요).
set -u
L="${1:-}"; PD="$HOME/.kkc-code/cc-profiles"
[[ "$L" =~ '^[A-Za-z0-9_-]{1,40}$' ]] || { echo "라벨: 영문/숫자/-/_ (1~40자)"; exit 1; }
grep -qE "^[[:space:]]*${L}[[:space:]]*$" "$HOME/.kkc-code/cc-profiles-archived.txt" 2>/dev/null && { echo "보관해 둔 이름: $L — 다른 이름으로"; exit 1; }
if [ -e "$PD/$L" ]; then
  if [ -e "$PD/$L/.claude.json" ] || [ -e "$PD/$L/settings.json" ] || [ -e "$PD/$L.json" ]; then echo "이미 있음: $L"; exit 1; fi
  echo "끝나지 않은 앞 시도의 빈 폴더 — 이어서 씁니다: $L"
fi
CB="${WT_CLAUDE:-}"; [ -x "$CB" ] || CB="$HOME/.local/bin/claude"; [ -x "$CB" ] || CB="$(command -v claude)"
mkdir -p "$PD/$L"
# resume 히스토리 공유(계정 바꿔도 대화 유지)
for s in projects todos shell-snapshots; do [ -e "$PD/$L/$s" ] || ln -s "$HOME/.claude/$s" "$PD/$L/$s"; done
[ -e "$PD/$L/CLAUDE.md" ] || ln -s "$HOME/.claude/CLAUDE.md" "$PD/$L/CLAUDE.md"   # 공개판: 규칙집은 헌장이 ~/.kkc-code 에서 부른다
[ -e "$PD/$L/skills" ] || ln -s "$HOME/.claude/skills" "$PD/$L/skills"
[ -e "$PD/$L/agents" ] || ln -s "$HOME/.claude/agents" "$PD/$L/agents"
echo "'$L' 계정 로그인 — 뜨는 URL을 브라우저에서 '그 계정'으로 로그인 후 코드 붙여넣기:"
env -u CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CONFIG_DIR="$PD/$L" "$CB" auth login || { echo "로그인 실패/취소"; exit 1; }
# 온보딩완료 + bypass기본 + hooks(보안·알림) 이식 → 첫실행 프롬프트 없이 바로 사용
SEED_PERM=0   # 공개판: 권한 · 폴더 신뢰는 사용자가 셀에서 직접 정한다
SEED_KO=0
PROF_DIR="$PD/$L" SEED_PERM="$SEED_PERM" SEED_KO="$SEED_KO" python3 - <<"PYSEED"
import json,os
HOME=os.path.expanduser("~"); d=os.environ["PROF_DIR"]; PERM=os.environ.get("SEED_PERM")=="1"; KO=os.environ.get("SEED_KO","1")=="1"
# ★기본 계정(~/.claude.json)을 통째로 복사하지 않는다 — 그 계정 캐시(모델 목록·조직 기본값 등)가 새 계정에 섞여 계정 중복·표시 오염이 났다
#   (서버 _seed_profile_config 의 NEVER 와 같은 규칙 · 10-07). 로그인이 만든 그 프로필 자신의 것에 플래그만 세운다.
try:
    pj=d+"/.claude.json"
    try: m=json.load(open(pj))
    except Exception: m={}
    m["hasCompletedOnboarding"]=True; m["hasUsedBackslashReturn"]=True; m["autoUpdates"]=True
    if PERM:
        m["bypassPermissionsModeAccepted"]=True
        pr=m.get("projects") or {}
        for c in ("/", HOME):
            e=pr.get(c) or {}; e["hasTrustDialogAccepted"]=True; pr[c]=e
        m["projects"]=pr
    json.dump(m,open(pj,"w"))
except Exception: pass
try:
    b={}
    try: b=json.load(open(HOME+"/.claude/settings.json"))
    except Exception: pass
    b["theme"]="dark"
    if PERM: b["skipDangerousModePermissionPrompt"]=True
    b["disableRemoteControl"]=True; b["remoteControlAtStartup"]=False
    if KO: b.setdefault("language","한국어")
    for _k in ("idleCompaction","autoCompactEnabled") if KO else (): b[_k]=False   # 💤 유휴 · 자동 압축 끔(12-09 · 허브 시드 · 부팅 치유와 같게) — 아래에서 그 프로필에 있던 값은 지킨다
    b.setdefault("cleanupPeriodDays",365)   # 🗄 대화 기록 보존 365일(허브 시드 wt_acct · 부팅 치유와 같게) — 빠지면 이 프로필이 공용 기록의 30일 넘은 대화를 지운다
    try:
        _o=json.load(open(d+"/settings.json"))
        if isinstance(_o,dict) and isinstance(_o.get("cleanupPeriodDays"),int): b["cleanupPeriodDays"]=_o["cleanupPeriodDays"]
        for _k in ("idleCompaction","autoCompactEnabled"):
            if isinstance(_o,dict) and isinstance(_o.get(_k),bool): b[_k]=_o[_k]
    except Exception: pass
    json.dump(b,open(d+"/settings.json","w"),indent=2)
except Exception: pass
PYSEED
# 계정 메타 기록(칩 표시 가속)
env -u CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CONFIG_DIR="$PD/$L" "$CB" auth status 2>/dev/null | python3 -c "
import sys,json
try:
  d=json.load(sys.stdin)
  open('$PD/$L.json','w').write(json.dumps({'label':'$L','email':d.get('email'),'subscriptionType':d.get('subscriptionType'),'loggedIn':bool(d.get('loggedIn'))}))
  print('  계정:', d.get('email'), '('+str(d.get('subscriptionType'))+')')
except Exception: pass" 2>/dev/null
echo "완료. 전환:  cc-profile-use.sh $L"
