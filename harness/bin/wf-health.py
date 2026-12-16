#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wf-health.py: 워크플로 런의 진짜 완료율을 재서 거짓 초록을 잡는다.
워크플로는 에이전트가 한도 · 오류로 대량 실패해도 「완료」로 끝난다. 결과를 쓰기 전에 이걸로 완료율을 본다.
사용:
  python3 wf-health.py                 # 최근 20런 요약 + 위험한 런 강조
  python3 wf-health.py <run_id>        # 특정 런 상세(못 끝낸 까닭 분류)
  python3 wf-health.py --all           # 전 런 통계
  python3 wf-health.py --check <run_id>  # 완료율 90% 미만이면 rc 1(게이트용)
종료코드: 0 = 정상 · 1 = 믿을 수 없음 · 2 = 런 없음 · 3 = 아직 도는 중(판정 보류)
"""
import json, os, sys, glob, collections, time

BASE = os.path.expanduser("~/.kkc-code/cc-profiles")
THRESH = 0.90          # 이 미만이면 '신뢰 불가'로 표시
IDLE_SEC = 180         # 이보다 오래 조용하면 진행 중이 아니라 죽은 것으로 본다


def runs():
    """run_id -> 디렉토리. 프로필 하드링크 중복은 하나로 접는다."""
    out = {}
    for d in glob.glob(BASE + "/*/projects/*/*/subagents/workflows/wf_*"):
        out.setdefault(os.path.basename(d), d)
    return out


def stat(d):
    """(스폰수, 결과수, mtime)"""
    a = len(glob.glob(os.path.join(d, "agent-*.jsonl")))
    j = os.path.join(d, "journal.jsonl")
    r = 0
    if os.path.exists(j):
        try:
            for ln in open(j, encoding="utf-8"):
                if '"type":"result"' in ln or '"type": "result"' in ln:
                    r += 1
        except Exception:
            pass
    try: mt = os.path.getmtime(j if os.path.exists(j) else d)
    except Exception: mt = 0
    return a, r, mt


def why(d):
    """미완 에이전트의 마지막 줄로 사유 분류."""
    done = set()
    j = os.path.join(d, "journal.jsonl")
    if os.path.exists(j):
        for ln in open(j, encoding="utf-8"):
            if '"type":"result"' in ln:
                try: done.add(json.loads(ln).get("agentId"))
                except Exception: pass
    sig = collections.Counter()
    for f in glob.glob(os.path.join(d, "agent-*.jsonl")):
        aid = os.path.basename(f)[6:-6]
        if aid in done: continue
        last = None
        try:
            for ln in open(f, encoding="utf-8"):
                if ln.strip(): last = ln
        except Exception: pass
        if not last: sig["빈 파일"] += 1; continue
        s = last.lower()
        if "limit" in s or "rate" in s: sig["세션/레이트 한도"] += 1
        elif "error" in s: sig["에러"] += 1
        else: sig["미상"] += 1
    return sig


def idle_age(d):
    """이 run이 마지막으로 무언가를 쓴 뒤 흐른 초. 파일이 없으면 매우 큰 값."""
    newest = 0
    for f in glob.glob(os.path.join(d, "agent-*.jsonl")) + [os.path.join(d, "journal.jsonl")]:
        try: newest = max(newest, os.path.getmtime(f))
        except Exception: pass
    return (time.time() - newest) if newest else 1e9


def running(d, a, r):
    """미완 에이전트가 있는데 최근까지 쓰고 있었다 = 아직 도는 중(실패 아님)."""
    return a > r and idle_age(d) < IDLE_SEC


def line(rid, a, r, inprog=False):
    pct = (r / a * 100) if a else 0
    if inprog:
        return "  ⏳ %-22s 스폰 %3d · 결과 %3d · 진행 중 — 판정 보류" % (rid, a, r)
    mark = "✅" if pct >= THRESH * 100 else ("⚠️" if pct >= 50 else "❌")
    return "  %s %-22s 스폰 %3d · 결과 %3d · 완료율 %5.1f%%" % (mark, rid, a, r, pct)


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    R = runs()

    if "--check" in sys.argv and args:
        d = R.get(args[0])
        if not d: print("run 없음:", args[0]); return 2
        a, r, _ = stat(d)
        pct = (r / a) if a else 0
        if running(d, a, r):
            print(line(args[0], a, r, inprog=True))
            print("  ⏳ 마지막 활동 %.0f초 전 — 아직 도는 중이다. 끝난 뒤 다시 확인할 것"
                  % idle_age(d))
            return 3          # 0(정상)·1(신뢰 불가)와 구분: '아직 판정할 수 없음'
        print(line(args[0], a, r))
        if pct < THRESH:
            print("  ★신뢰 불가 — 결과를 채택하기 전에 재실행/resume 검토")
            for k, v in why(d).most_common(): print("    %3d  %s" % (v, k))
            return 1
        return 0

    if args:  # 특정 run 상세
        rid = args[0]
        d = R.get(rid) or R.get([k for k in R if k.startswith(rid)][0] if [k for k in R if k.startswith(rid)] else "")
        if not d: print("run 없음:", rid); return 2
        a, r, _ = stat(d)
        inprog = running(d, a, r)
        print(line(os.path.basename(d), a, r, inprog=inprog)); print()
        if inprog:
            print("  ⏳ 마지막 활동 %.0f초 전 — 아직 도는 중이라 미완 사유 분류는 의미가 없다."
                  % idle_age(d))
            print("  경로:", d.replace(os.path.expanduser("~"), "~"))
            return 3
        w = why(d)
        if w:
            print("  미완 사유:")
            for k, v in w.most_common(): print("    %3d  %s" % (v, k))
        print("  경로:", d.replace(os.path.expanduser("~"), "~"))
        return 0

    rows = []
    for rid, d in R.items():
        a, r, mt = stat(d)
        if a: rows.append((mt, rid, a, r, running(d, a, r)))
    rows.sort(reverse=True)
    show = rows if "--all" in sys.argv else rows[:20]

    # 진행 중인 run은 통계·위험 판정에서 뺀다 — 아직 결과가 없는 게 정상이라 섞으면 지표가 흐려진다
    fin = [x for x in rows if not x[4]]
    inp = [x for x in rows if x[4]]
    ta = sum(x[2] for x in fin); tr = sum(x[3] for x in fin)
    print("전체 %d런(완료 %d · 진행 중 %d) · 스폰 %d · 결과 %d · 미완 %d (%.1f%%)"
          % (len(rows), len(fin), len(inp), ta, tr, ta - tr, 100 * (ta - tr) / max(ta, 1)))
    bad = [x for x in fin if x[2] >= 20 and x[3] < x[2] * THRESH]
    print("완료율 %d%% 미만(20+ 스폰, 진행 중 제외): %d건" % (THRESH * 100, len(bad)))
    print()
    for mt, rid, a, r, ip in show: print(line(rid, a, r, inprog=ip))
    if bad and "--all" not in sys.argv:
        print()
        print("★위험 run (상세는 wf-health.py <run_id>):")
        for mt, rid, a, r, ip in sorted(bad, key=lambda x: -(x[2] - x[3]))[:8]:
            print(line(rid, a, r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
