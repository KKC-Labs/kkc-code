#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cc-accounts.py: 계정 네 곳(보관 · 관리 · 선택 목록 · 사용량)과 셀 핀 · 훅을 한 표로 대조해 서로 어긋난 곳만 짚는다.
계정 목록 · 사용량 모니터 · 셀 기동이 계정을 고르는 규칙이 조금씩 달라, 보관한 계정으로 셀이 돌거나
같은 계정이 다른 이름의 프로필로 또 생기는 일이 난다. 이 도구는 판정을 새로 만들지 않고 세 규칙을 그대로 흉내 내어 어긋남만 보인다.
  python3 ~/.kkc-code/cc-accounts.py           # 표 + 어긋난 것(rc 1 이면 어긋남 있음)
  python3 ~/.kkc-code/cc-accounts.py --fix     # 안전한 것만 고친다(meta 만들기 · 훅 맞추기)
"""
import json, os, re, subprocess, sys

HOME = os.path.expanduser("~")
PROF = os.path.join(HOME, ".kkc-code", "cc-profiles")
ARCH = os.path.join(HOME, ".kkc-code", "cc-profiles-archived.txt")
PINMAP = os.path.join(PROF, "cc-cell-profiles.map")
ACTIVE = os.path.join(PROF, "active")
CB = os.environ.get("WT_CLAUDE") or os.path.join(HOME, ".local/bin/claude")
TM = "/opt/homebrew/bin/tmux"
FIX = "--fix" in sys.argv

def sh(a, t=30):
    try: return subprocess.run(a, capture_output=True, text=True, timeout=t, stdin=subprocess.DEVNULL).stdout
    except Exception: return ""

def acct_valid(n):                      # 프록시 _acct_valid와 같은 규칙
    return bool(re.fullmatch(r"[A-Za-z0-9_-]+", n or ""))

def archived():
    """★주석(#)과 줄 끝 코멘트를 떼고 읽는다 — 프록시는 통째 줄을 쓰므로 라벨 뒤 코멘트를 쓰면 안 된다.
       여기서 그 차이도 검사한다(아래 A0)."""
    out = set()
    try:
        for l in open(ARCH, encoding="utf-8"):
            if not l.strip() or l.lstrip().startswith("#"): continue
            out.add(l.split("#")[0].strip())
    except Exception: pass
    return out

def archived_raw():
    """프록시가 실제로 쓰는 파싱(줄 전체 strip) — 코멘트를 붙이면 라벨이 안 맞는다."""
    try:
        return {l.strip() for l in open(ARCH, encoding="utf-8")
                if l.strip() and not l.lstrip().startswith("#")}
    except Exception: return set()

def has_oauth(pdir):
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return bool((j.get("oauthAccount") or {}).get("emailAddress"))
    except Exception: return False

def email_of(pdir):
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return (j.get("oauthAccount") or {}).get("emailAddress") or ""
    except Exception: return ""

def meta_path(l): return os.path.join(PROF, l + ".json")

def hooks_of(label):
    try: d = json.load(open(os.path.join(PROF, label, "settings.json"))) or {}
    except Exception: return set()
    out = set()
    for ev, ms in (d.get("hooks") or {}).items():
        for m in ms:
            for h in m.get("hooks", []):
                out.add(ev + "::" + h.get("command", "").split("/")[-1])
    return out

def cap_profiles():
    """주간 사용 한도표(usage-caps.json)에 적힌 프로필 — usage-cap.py 훅은 이 프로필에만 단다."""
    try:
        _c = json.load(open(os.path.join(HOME, ".kkc-code", "usage-caps.json")))
        return {k for k in _c if not k.startswith("_")}
    except Exception: return set()

def hook_missing(label, ref, caps):
    ""
    miss = ref - hooks_of(label)
    if label not in caps: miss = {m for m in miss if not m.endswith("::usage-cap.py")}
    return miss

def dirs():
    try: return sorted(n for n in os.listdir(PROF)
                       if acct_valid(n) and os.path.isdir(os.path.join(PROF, n)) and not os.path.isfile(os.path.join(PROF, n, "api.env")))
    except Exception: return []

REMOVED = os.path.join(PROF, ".removed-accounts.json")

def removed_labels():
    """허브에서 지운 계정(라벨 → 지운 시각) — wt_acct._REMOVED_F 와 같은 파일(최근 10개)."""
    try: return {x["label"]: x.get("ts") for x in json.load(open(REMOVED, encoding="utf-8")) if isinstance(x, dict) and x.get("label")}
    except Exception: return {}

def is_shell(d):
    ""
    return not has_oauth(os.path.join(PROF, d)) and not os.path.isfile(meta_path(d))

def holders(paths, psenv=None, pscomm=None):
    ""
    if psenv is None: psenv = sh(["ps", "eww", "-ax", "-o", "pid=,command="], 30)
    if pscomm is None: pscomm = sh(["ps", "-ax", "-o", "pid=,comm="], 30)
    name = {}
    for ln in pscomm.splitlines():
        f = ln.strip().split(None, 1)
        if len(f) == 2: name[f[0]] = os.path.basename(f[1].strip())
    out = {q: [] for q in paths}
    for ln in psenv.splitlines():
        m = re.search(r"(?:^|\s)CLAUDE_CONFIG_DIR=(\S+)", ln)
        if not m or m.group(1).rstrip("/") not in out: continue
        pid = ln.strip().split(None, 1)[0]
        out[m.group(1).rstrip("/")].append(name.get(pid) or "pid " + pid)
    return out

def shell_note(d, rm, hold):
    """껍데기 한 줄 — 무엇이 들었나 · 지운 계정인가 · 누가 그 경로를 쥐고 있나 · 어떻게 치우나."""
    pdir = os.path.join(PROF, d)
    try: inside = sorted(os.listdir(pdir))
    except Exception: inside = []
    bits = ["계정도 메타도 없는 폴더라 허브 목록엔 안 뜬다", "안에 %s" % (", ".join(inside[:5]) + (" 외 %d" % (len(inside) - 5) if len(inside) > 5 else "") if inside else "아무것도 없음")]
    if d in rm:
        try: import time as _t; when = _t.strftime("%m-%d %H:%M", _t.localtime(int(rm[d])))
        except Exception: when = "?"
        bits.append("★%s 에 허브에서 지운 계정이다 — 지운 뒤 무언가 그 경로로 다시 썼다" % when)
    if hold:
        names = sorted(set(hold)); bits.append("지금 그 경로를 물고 도는 프로세스: %s(다시 켜면 놓는다 · 그동안은 또 생길 수 있다)" % ", ".join(names[:5]))
    bits.append("치우기: 휴지통으로 옮긴다(⛔--fix 로 메타를 만들지 말 것 — 지운 계정이 되살아난다)")
    return "'%s' — %s." % (d, " · ".join(bits))

def pins():
    out = {}
    try:
        for l in open(PINMAP, encoding="utf-8"):
            if not l.strip() or l.lstrip().startswith("#"): continue
            f = l.rstrip("\n").split("\t")
            if len(f) >= 2 and f[0]: out[f[0]] = f[1]
    except Exception: pass
    return out

def live_cells(bare=None):
    ""
    out = {}
    kids = {}; comm = {}
    for ln in sh(["ps", "-axo", "pid=,ppid=,comm="]).splitlines():
        f = ln.split(None, 2)
        if len(f) >= 2: kids.setdefault(f[1], []).append(f[0]); comm[f[0]] = f[2].strip() if len(f) > 2 else ""
    for ln in sh([TM, "-L", "claude-web", "list-windows", "-t", "claude",
                  "-F", "#{window_index}\t#{pane_pid}\t#{window_name}"]).splitlines():
        f = ln.split("\t")
        if len(f) != 3: continue
        w, pp, nm = f
        chain = [pp] + kids.get(pp, [])
        for k in list(chain): chain += kids.get(k, [])
        prof = ""
        for p in chain:
            m = re.search(r"CLAUDE_CONFIG_DIR=(\S+)", sh(["ps", "eww", "-o", "command=", "-p", p], 10))
            if m: prof = os.path.basename(m.group(1)); break
        out[nm] = (w, prof)
        # ps 를 못 읽었으면(comm 이 빔) 아무 창도 빼지 않는다 — 전부 「셀 아님」이 되면 진짜 「핀 없는 셀」이 조용히 사라진다
        if bare is not None and comm and not any(os.path.basename(comm.get(p, "")) == "claude" or "/claude/versions/" in comm.get(p, "") for p in chain): bare.add(nm)
    return out


def main():
    bare = set()   # claude 가 안 도는 창(셀이 아니다)
    A, D, P, L = archived(), dirs(), pins(), live_cells(bare)
    RAW = archived_raw()
    act = ""
    try: act = open(ACTIVE).read().strip()
    except Exception: pass

    shells = [d for d in D if d not in A and is_shell(d)]
    alive = [d for d in D if d not in A and d not in shells]
    RM = removed_labels()
    ref = max((hooks_of(x) for x in alive), key=len, default=set())   # 훅 정본 = 가장 많은 것

    print("계정 4면 대조 — 보관 %d · 디렉토리 %d · 셀 %d · active=%s\n" % (len(A), len(D), len(L), act or "없음"))
    print("  %-12s %-26s %-7s %-6s %-5s %-5s %s" % ("프로필","이메일","목록","사용량","훅","보관","핀걸린 셀"))
    for d in D:
        pdir = os.path.join(PROF, d)
        o, m = has_oauth(pdir), os.path.isfile(meta_path(d))
        arch = d in A
        shown_sel = (o or m) and not arch          # ① 계정 선택 규칙
        shown_use = o and not arch                 # ② 사용량 모니터 규칙
        hk = hooks_of(d)
        pinned = [c for c, pr in P.items() if pr == d]
        print("  %-12s %-26s %-7s %-6s %-5s %-5s %s" % (
            d, email_of(pdir)[:26] or "(로그아웃)",
            "✅" if shown_sel else "—", "✅" if shown_use else "—",
            ("%d" % len(hk)) if hk else "0",
            "보관" if arch else "—",
            ", ".join(pinned) or "—"))

    drift = []
    # A0 보관 파일 파싱 불일치 — 프록시는 줄 전체를 라벨로 쓴다
    for x in RAW - A:
        drift.append(("보관파일 형식", "'%s' — 라벨 뒤 코멘트는 프록시가 못 읽는다(줄 전체를 라벨로 쓴다). 코멘트는 윗줄에 # 로." % x))
    # A1 ★보관 라벨에 셀 핀 (resume-cell.sh는 보관을 안 보므로 실제로 그걸로 뜬다)
    for c, pr in P.items():
        if pr in A:
            drift.append(("보관인데 셀이 씀", "셀 '%s' → 보관 라벨 '%s'. resume-cell.sh는 보관 목록을 안 봐서 **그대로 뜬다**." % (c, pr)))
    # A2 보관 라벨의 디렉토리 잔존 = 부활 위험
    for x in sorted(A & set(D)):
        drift.append(("보관 부활 위험", "'%s' 디렉토리가 cc-profiles/에 남아 있다 — 무언가 그 경로로 claude를 띄우면 되살아난다." % x))
    # A2b 껍데기 — 한 줄로만(아래 점검들은 alive 만 본다) · 지운 계정이면 그 사실과 그 경로를 쥔 프로세스까지
    if shells:
        H = holders([os.path.join(PROF, x) for x in shells])
        for x in shells:
            drift.append(("껍데기 폴더", shell_note(x, RM, H.get(os.path.join(PROF, x), []))))
    # A3 살아있는데 meta 없음 → 계정 선택 목록에서 사라짐(오늘 중복 생성의 원인)
    for x in alive:
        if not os.path.isfile(meta_path(x)):
            drift.append(("meta 없음", "'%s' — 계정 선택 목록엔 뜨지만 라벨/구독이 비어 보인다. --fix로 생성." % x))
    # A4 meta 고아
    for f in sorted(os.listdir(PROF)):
        if f.endswith(".json") and acct_valid(f[:-5]) and not os.path.isdir(os.path.join(PROF, f[:-5])):
            drift.append(("meta 고아", "'%s'의 디렉토리가 없다." % f))
    caps = cap_profiles()
    for x in alive:
        miss = hook_missing(x, ref, caps)
        if miss:
            drift.append(("훅 결손", "'%s' %d개 부족: %s" % (x, len(miss), ", ".join(sorted(miss)))))
    # A6/A7/A8 핀 맵
    for c, pr in P.items():
        if not os.path.isdir(os.path.join(PROF, pr)):
            drift.append(("핀 대상 없음", "셀 '%s' → 없는 프로필 '%s'" % (c, pr)))
    for c in L:
        if c not in P and c not in bare:
            drift.append(("핀 없는 셀", "'%s' — active(%s)로 뜬다. 계정 전환 때 같이 끌려간다." % (c, act or "?")))
    dead = [c for c in P if c not in L]
    if dead:
        drift.append(("죽은 핀", "%d개 (없어진 셀): %s" % (len(dead), ", ".join(sorted(dead)))))
    # A9 실행 ≠ 핀
    for c, (w, pr) in L.items():
        want = P.get(c)
        if want and pr and pr != want:
            drift.append(("재시작하면 바뀜", "창%s '%s' 실행=%s 핀=%s" % (w, c, pr, want)))
    # A10 두 목록 불일치
    for x in alive:
        o, m = has_oauth(os.path.join(PROF, x)), os.path.isfile(meta_path(x))
        if (o or m) and not o:
            drift.append(("목록 불일치", "'%s' — 계정 선택엔 뜨는데 사용량 모니터는 안 본다(로그아웃 상태)." % x))
    # A11 고아 키체인
    kc = set(re.findall(r"Claude Code-credentials-([0-9a-f]{8})", sh(["security", "dump-keychain"], 60)))
    known = {}
    for d in D + sorted(x for x in A if x not in D):
        p = subprocess.run(["shasum", "-a", "256"], input=os.path.join(PROF, d),
                           capture_output=True, text=True).stdout[:8]
        known[p] = d
    for h in sorted(kc - set(known)):
        drift.append(("고아 자격증명", "키체인 'Claude Code-credentials-%s' — 매칭되는 프로필 경로가 없다." % h))
    for x in alive:
        try: j = json.load(open(os.path.join(PROF, x, ".claude.json")))
        except Exception: continue
        ent = (j.get("projects") or {}).get(HOME)
        if not ent:
            drift.append(("사용량 막힘", "'%s' — `%s` 신뢰 기록이 없어 스크레이프가 신뢰 모달에서 멈춘다(사용량이 안 뜬다)." % (x, HOME)))
        elif not j.get("cachedUsageUtilization"):
            drift.append(("사용량 캐시 없음", "'%s' — 아직 한 번도 사용량을 못 읽었다. 허브에서 그 계정만 빈칸으로 보인다." % x))
    for x in alive:
        for sub in ("projects", "todos", "skills"):
            q = os.path.join(PROF, x, sub)
            if os.path.islink(q) and not os.path.exists(q):
                # 끊어진 링크: `[ -e ]`가 false라 resume-cell.sh 자가치유가 `ln -s`를 시도하다 조용히 실패한다.
                drift.append(("끊어진 링크", "'%s/%s' → %s (대상 없음). 공유 대상을 만들면 5개 프로필이 한 번에 낫는다."
                              % (x, sub, os.readlink(q))))
            elif not os.path.exists(q):
                drift.append(("심링크 없음", "'%s/%s' 없음 — 이 프로필로 뜨는 셀은 %s를 못 쓴다." % (x, sub, sub)))
            elif not os.path.islink(q):
                drift.append(("심링크 아님", "'%s/%s'가 실디렉토리다 — 공유 저장소(~/.claude/%s)와 갈라진다." % (x, sub, sub)))
    for x in alive:
        try: j = json.load(open(os.path.join(PROF, x, ".claude.json")))
        except Exception: continue
        if (j.get("autoUpdates") is False and (j.get("installMethod") != "native" or j.get("autoUpdatesProtectedForNative") is not True)
                and j.get("oauthAccount")):
            drift.append(("자동업데이트 꺼짐", "'%s' autoUpdates=%s — /config에서 켜거나 .claude.json 수정."
                          % (x, j.get("autoUpdates"))))
    # A12 active
    if act and (act in A or not os.path.isdir(os.path.join(PROF, act))):
        drift.append(("active 이상", "active='%s' 가 보관됐거나 없다." % act))

    if FIX:
        print("\n[--fix] 안전한 것만 교정한다")
        for kind, msg in list(drift):
            if kind == "meta 없음":
                lab = msg.split("'")[1]
                if lab in RM or is_shell(lab):
                    print("   ⏸ %s — 지운 계정이거나 껍데기라 메타를 만들지 않는다." % lab); continue
                try:
                    s = json.loads(sh([CB, "auth", "status"], 60) if False else
                        subprocess.run([CB, "auth", "status"], capture_output=True, text=True, timeout=60,
                                       env={**os.environ, "CLAUDE_CONFIG_DIR": os.path.join(PROF, lab)}).stdout)
                    if s.get("email"):
                        json.dump({"label": lab, "email": s.get("email"),
                                   "subscriptionType": s.get("subscriptionType"),
                                   "loggedIn": bool(s.get("loggedIn"))}, open(meta_path(lab), "w"))
                        print("   ✅ %s.json 생성 (%s / %s)" % (lab, s.get("email"), s.get("subscriptionType")))
                except Exception as e:
                    print("   ❌ %s meta 생성 실패: %s" % (lab, e))
            elif kind == "훅 결손":
                print("   ⏸ %s — 훅은 순서가 중요해 자동교정하지 않는다(PreCompact는 pause가 snap 앞, Stop은 warn이 notify 앞)." % msg.split("'")[1])

    print("\n" + ("=" * 70))
    if not drift:
        print("✅ 어긋난 곳 없음 — 보관·관리·선택·사용량·핀·훅이 모두 일치한다.")
        return 0
    print("⚠️ 어긋난 곳 %d건" % len(drift))
    for kind, msg in drift:
        print("  [%s] %s" % (kind, msg))
    return 1

if __name__ == "__main__":
    sys.exit(main())
