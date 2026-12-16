#!/usr/bin/env python3
"""usage-cap.py: 계정(프로필)별 주간 사용 한도를 지킨다. 한도 표는 같은 폴더 usage-caps.json 하나에만 둔다(훅과 허브 서버가 같이 쓴다).
사용률은 그 프로필 .claude.json 의 cachedUsageUtilization(Claude Code 가 스스로 적는 주간 값)이다. 초기화가 지났으면 모르니 막지 않는다.
표의 _warn_only 에 든 계정은 넘어도 막지 않고 알림만 띄운다.
오류는 막지 않는 쪽이다(fail-open): 이 도구가 깨져 그 계정 일을 전부 멈추게 하지 않는다. 그때 rc 는 0, 까닭은 stderr 에 한 줄.
쓰기: (훅) usage-cap.py < hook.json · (확인) usage-cap.py --show [프로필]
"""
import datetime, json, os, re, sys

KST = datetime.timezone(datetime.timedelta(hours=9))
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
KO = ["월", "화", "수", "목", "금", "토", "일"]
CAPS_F = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage-caps.json")

def load_table(path=None):
    ""
    try: d = json.load(open(path or CAPS_F, encoding="utf-8"))
    except Exception: return {}
    return d if isinstance(d, dict) else {}   # 최상위가 목록 · null 이면 빈 표(옛 판은 --show 가 AttributeError 로 죽었다)

def caps_of(d): return {k: v for k, v in (d or {}).items() if isinstance(k, str) and not k.startswith("_") and isinstance(v, list) and v}

def warn_of(d):
    ""
    w = (d or {}).get("_warn_only")
    return {x for x in w if isinstance(x, str)} if isinstance(w, list) else set()

def load_caps(path=None): return caps_of(load_table(path))
def load_warn_only(path=None): return warn_of(load_table(path))

def _off(rule, anchor):
    """기간 줄이 한 주 시작(첫 줄)에서 몇 분 뒤인가."""
    hm = lambda s: int(s[:2]) * 60 + int(s[3:5])
    o = ((DAYS[rule[0]] - DAYS[anchor[0]]) % 7) * 1440 + hm(rule[1]) - hm(anchor[1])
    return o + 7 * 1440 if o < 0 else o

def cap_at(rules, now=None):
    """지금 한도 → (한도%, 지금 기간 줄, 다음 기간 줄 또는 None)."""
    now = (now or datetime.datetime.now(KST)).astimezone(KST)
    a = rules[0]; rs = sorted(rules, key=lambda r: _off(r, a))
    el = (now.weekday() - DAYS[a[0]]) % 7 * 1440 + now.hour * 60 + now.minute - (int(a[1][:2]) * 60 + int(a[1][3:5]))
    if el < 0: el += 7 * 1440
    cur = rs[0]
    for r in rs:
        if _off(r, a) <= el: cur = r
    i = rs.index(cur); nxt = rs[i + 1] if i + 1 < len(rs) else None
    return int(cur[2]), cur, nxt

def week_pct(pdir):
    """그 프로필의 주간 사용률(%) · 모르면 None(파일 없음·초기화 지남)."""
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json"), encoding="utf-8"))
        sd = ((j.get("cachedUsageUtilization") or {}).get("utilization") or {}).get("seven_day") or {}
        p = sd.get("utilization"); r = sd.get("resets_at")
        if p is None: return None
        if r:
            t = datetime.datetime.fromisoformat(str(r).replace("Z", "+00:00"))
            if t.tzinfo is None: t = t.replace(tzinfo=datetime.timezone.utc)
            if t <= datetime.datetime.now(datetime.timezone.utc): return None   # 새 주 — 옛 값으로 막지 않는다
        return float(p)
    except Exception: return None

def _when(rule): return "%s %s" % (KO[DAYS[rule[0]]], ("%d시" % int(rule[1][:2])) if rule[1][3:5] == "00" else rule[1])   # 「00:00」→「0시」(lstrip 은 빈 글자를 만든다)

def state(prof, pdir, now=None, caps=None, warn=None):
    """한도가 걸린 프로필이면 {cap, pct, over, block, soft, why, next} · 아니면 None. block = 넘었고 알림만 계정이 아님(막을지는 이것 하나로).
    caps 를 넘기면 그것이 표 전부다 — warn 을 안 넘기면 알림만 계정은 없다(디스크 표와 섞지 않는다). 둘 다 안 넘기면 표를 한 번 읽어 둘 다 쓴다."""
    if caps is None:
        t = load_table(); caps = caps_of(t)
        if warn is None: warn = warn_of(t)
    elif warn is None: warn = set()
    rules = caps.get(prof)
    if not rules: return None
    cap, cur, nxt = cap_at(rules, now)
    pct = week_pct(pdir)
    over = pct is not None and pct >= cap
    nx = ("%s부터 %d%%까지" % (_when(nxt), nxt[2])) if nxt and int(nxt[2]) > cap else "다음 초기화(%s) 뒤" % _when(rules[0])
    why = "%s 계정 이번 주 사용량 %s%% — 지금 한도는 %d%%예요(%s부터) · %s 쓸 수 있어요" % (
        prof, ("%.0f" % pct) if pct is not None else "?", cap, _when(cur), nx)
    soft = prof in warn
    return {"cap": cap, "pct": pct, "over": over, "block": bool(over and not soft), "soft": soft, "why": why, "next": nx}

def main():
    if "--show" in sys.argv:
        t = load_table(); caps, warn = caps_of(t), warn_of(t); base = os.path.expanduser("~/.kkc-code/cc-profiles")
        for p in ([a for a in sys.argv[1:] if not a.startswith("-")] or list(caps)):
            print(p, json.dumps(state(p, os.path.join(base, p), caps=caps, warn=warn), ensure_ascii=False))
        return 0
    try:
        try: hin = json.load(sys.stdin)    # 훅 입력은 막은 글의 앞부분만 쓴다(아래)
        except Exception: hin = {}
        cfg = os.environ.get("CLAUDE_CONFIG_DIR") or ""
        prof = os.path.basename(cfg.rstrip("/"))
        st = state(prof, cfg) if prof else None
        if st and st["over"] and not st.get("block", True):
            print(json.dumps({"systemMessage": "🧢 " + st["why"] + " · 알림만(막지 않음)"}, ensure_ascii=False))
        elif st and st["over"]:
            _pr = re.sub(r"</?pasted_content(?=[\s>])[^>]*>", "", str((hin or {}).get("prompt") or "")) if isinstance(hin, dict) else ""
            fp = " ".join(_pr.split()).replace("「", "").replace("」", "")[:40]
            print(json.dumps({"decision": "block", "reason": "🧢 " + st["why"] + " · 다른 계정 셀에서 이어 가 주세요" + (" · 막은 글: 「%s」" % fp if fp else "")}, ensure_ascii=False))
    except Exception as e:
        print("usage-cap: %s — 막지 않고 넘김" % e, file=sys.stderr)
    return 0

if __name__ == "__main__":
    sys.exit(main())
