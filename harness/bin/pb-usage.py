#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pb-usage.py: 세션 기록(transcript)에서 PLAYBOOK 항목이 실제로 언급된 횟수를 기계로 센다.
왜: helpful 카운터를 회고 때의 기억으로 올리면, 규칙을 지켜 행동이 바뀐 경우에도 가산이 빠져
    카운터를 믿을 수 없다. 그래서 기계로 센다.
함정: PLAYBOOK 전문이 @include 로 컨텍스트에 들어가므로 단순 PB-\\d+ 검색은 매 메시지에서
   전 항목이 매치된다. 그래서 아래를 뺀다:
     - PLAYBOOK 본문 형식 줄:  - [PB-###] (helpful:N harmful:N) ...
     - PLAYBOOK 파일 자체를 읽은 도구 결과
   남는 것 = 문장 안에서 "PB-050에 따라…"처럼 참조한 것 = 실제 사용 신호.
사용:
  python3 pb-usage.py                      # 이 세션(CLAUDE_CODE_SESSION_ID) · 번호를 모르면 최근 수정본(보기만 · --mark 는 거절)
  python3 pb-usage.py <sid|jsonl경로>
  python3 pb-usage.py <sid> --list         # 언급된 문맥도 함께 출력
  python3 pb-usage.py <sid> --mark         # 가산을 마친 뒤 구간을 닫는다(다음 집계는 그 뒤부터)
  python3 pb-usage.py <sid> --all          # 마지막 표시와 상관없이 세션 전체
"""
import json, os, re, sys, glob

PROJ = os.path.expanduser("~/.claude/projects")
# PLAYBOOK 본문 라인(카운트 제외): "- [] (helpful:3 harmful:0)..."
BODY = re.compile(r'-\s*\[PB-\d+\]\s*\(helpful:')
MENT = re.compile(r'PB-(\d{3})\b')          # 3자리 고정 — "grep -oE 'PB-'" 같은 조각이 PB-000으로 잡히던 것 차단
def _find_playbooks():
    """홈·~/dev·~/Documents 아래에서 ACE 플레이북을 찾는다(hot/cold 두 파일 모두)."""
    import glob as _g
    pats, out = [], []
    for root, depth in ((os.path.expanduser("~"), 1),
                        (os.path.expanduser("~/dev"), 1),
                        (os.path.expanduser("~/Documents"), 1)):
        for name in ("PLAYBOOK.md", "PLAYBOOK-REF.md"):
            pats.append(os.path.join(root, *(["*"] * depth), name))
    for p in pats:
        for f in _g.glob(p):
            # 백업·스테이지 사본은 라이브가 아니다(카운터가 두 배로 샌다)
            if re.search(r"\.bak-|\.v2bak|-backup-|\.prodstage|/archive/", f):
                continue
            if f not in out and os.path.isfile(f):
                out.append(f)
    return sorted(out)


PLAYBOOKS = _find_playbooks()
PLAYBOOK = PLAYBOOKS[0]      # 하위호환(단일 참조가 남아 있을 수 있음)
MARKS = os.path.expanduser("~/.kkc-code/.pb-usage-marks.json")


def load_marks():
    try: return json.load(open(MARKS, encoding="utf-8"))
    except Exception: return {}


def save_mark(sid, ts):
    m = load_marks(); m[sid] = ts
    try:
        tmp = MARKS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh: json.dump(m, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, MARKS)
        return True
    except Exception:
        return False
_ADMIN_OLD = ''
ADMIN = re.compile(r'PLAYBOOK[\w-]*\.md|MEMORY[\w-]*\.md|pb-usage|kkc-reflect'
                   r'|playbook:\s*PB-|PB-\d+\s*\+1|가산|스킵했'
                   r'|^\s*-\s*\*\*PB-\d+' + _ADMIN_OLD)


def valid_ids():
    """전 프로젝트 PLAYBOOK(및 분리된 짝 파일)의 PB ID 합집합.

    glob으로 `PLAYBOOK*.md`까지 잡아 hot/cold 분리본을 함께 읽는다. 목록에 없는 새 프로젝트가
    생겨도 ~/ 2단계까지 훑어 보완한다(없으면 조용히 무시)."""
    import glob as _g
    out = set()
    cand = list(PLAYBOOKS)
    for pat in ("~/*/PLAYBOOK*.md", "~/dev/*/PLAYBOOK*.md", "~/Documents/*/PLAYBOOK*.md"):
        cand += _g.glob(os.path.expanduser(pat))
    for f in set(cand):
        try:
            out |= set(re.findall(r'\[(PB-\d{3})\]', open(f, encoding="utf-8").read()))
        except Exception:
            pass
    return out


def find_transcript(arg):
    ""
    if arg and os.path.isfile(arg):
        return arg, False
    sid = arg or os.environ.get("CLAUDE_CODE_SESSION_ID", "") or os.environ.get("CLAUDE_SESSION_ID", "")
    if sid:
        hit = glob.glob(os.path.join(PROJ, "*", sid + "*.jsonl"))
        if hit:
            return hit[0], False
        if arg:
            return "", False      # 번호를 줬는데 없으면 남의 기록으로 넘어가지 않는다
    all_j = glob.glob(os.path.join(PROJ, "*", "*.jsonl"))
    if not all_j:
        return "", False
    return max(all_j, key=os.path.getmtime), True


def texts_of(obj):
    """메시지에서 '사람/모델이 쓴 텍스트'만 뽑는다. tool 결과 본문은 제외(파일 덤프 오염 방지).
    단 tool_use의 입력(내가 친 명령·커밋 메시지)은 포함 — 실제 사용 신호다."""
    out = []
    m = obj.get("message") or {}
    c = m.get("content")
    if isinstance(c, str):
        out.append(c)
    elif isinstance(c, list):
        for b in c:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text":
                out.append(b.get("text", ""))
            elif t == "tool_use":
                try:
                    out.append(json.dumps(b.get("input", {}), ensure_ascii=False))
                except Exception:
                    pass
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    show = "--list" in sys.argv
    f, guessed = find_transcript(args[0] if args else "")
    if not f:
        print("transcript 못 찾음"); return 1
    if guessed:
        print("⚠️ 세션 번호를 몰라 가장 최근에 바뀐 기록을 읽는다 — 다른 셀 것일 수 있다: %s" % os.path.basename(f)[:8])
        if "--mark" in sys.argv:
            print("⛔ 짐작한 기록에는 구간을 닫지 않는다(남의 셀 집계가 빠진다) — 세션 번호를 붙여 다시: pb-usage.py <sid> --mark"); return 2

    VALID = valid_ids()
    sid = os.path.basename(f)[:-6]
    marks = load_marks()
    since = None if "--all" in sys.argv else marks.get(sid)
    counts, ctx = {}, {}
    lines = 0
    last_ts = ""
    with open(f, "rb") as fh:
        for raw in fh:
            lines += 1
            try:
                o = json.loads(raw)
            except Exception:
                continue
            if o.get("type") not in ("user", "assistant"):
                continue
            ts = o.get("timestamp") or ""
            if ts: last_ts = max(last_ts, ts)
            if since and ts and ts <= since:      # 이미 집계·가산한 구간은 건너뛴다
                continue
            for txt in texts_of(o):
                for ln in txt.split("\n"):
                    if BODY.search(ln):        # PLAYBOOK 본문 라인 = 자동주입, 사용 아님
                        continue
                    if ADMIN.search(ln):       # PLAYBOOK 편집·조회 명령 = 관리 작업, 사용 아님
                        continue
                    for n in set(MENT.findall(ln)):
                        k = "PB-%03d" % int(n)
                        if VALID and k not in VALID:   # 실존 항목만
                            continue
                        counts[k] = counts.get(k, 0) + 1
                        if k not in ctx:
                            ctx[k] = re.sub(r"\s+", " ", ln.strip())[:100]

    print("transcript: %s (%d줄)" % (os.path.basename(f), lines))
    print("집계 구간: %s" % ("세션 전체(--all)" if "--all" in sys.argv
          else ("마지막 집계(%s) 이후" % since[:19] if since else "세션 전체(첫 집계)")))
    if not counts:
        print("이번 세션에서 언급된 PB 항목 없음  [%s]" % os.path.basename(f)[:8])
        if "--mark" in sys.argv and last_ts:
            print("✅ 마커 갱신(%s) — 언급 0건이지만 구간 닫음" % last_ts[:19]
                  if save_mark(sid, last_ts) else "⚠️ 마커 저장 실패")
        return 0
    print("이번 세션 PB 언급 (helpful +1 후보):")
    for k in sorted(counts, key=lambda x: (-counts[x], x)):
        print("  %s  %2d회" % (k, counts[k]))
        if show:
            print("      %s" % ctx[k])
    print()
    print("총 %d개 항목 · %d회 언급  [%s]" % (len(counts), sum(counts.values()), os.path.basename(f)[:8]))
    if "--mark" in sys.argv:
        print("✅ 마커 갱신(%s) — 다음 집계는 이 시점 이후만" % last_ts[:19]
              if save_mark(sid, last_ts) else "⚠️ 마커 저장 실패")
    else:
        print("※ 가산을 마쳤으면 `--mark`로 다시 실행해 구간을 닫을 것(이중 가산 방지)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
