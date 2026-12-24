#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wf-health.py: 워크플로 런의 진짜 완료율을 재서 거짓 초록을 잡는다.
워크플로는 에이전트가 한도 · 오류로 대량 실패해도 「완료」로 끝난다. 결과를 쓰기 전에 이걸로 완료율을 본다.
완료율 = 스크립트가 부른 자리 가운데 결과가 나온 자리. 이어 달리며 다시 돈 에이전트는 같은 자리로 센다.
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


def record(d):
    """끝난 런의 완료 기록에서 마지막 실행이 부른 자리들 [(agentId, 끝났나)]. 없거나 못 믿으면 None.
       기록이 journal 보다 오래됐으면 그 뒤에 이어 달린 것이라(끝나면 새로 쓴다) 쓰지 않는다."""
    sess = os.path.dirname(os.path.dirname(os.path.dirname(d)))
    f = os.path.join(sess, "workflows", os.path.basename(d) + ".json")
    try:
        if os.path.getmtime(f) < os.path.getmtime(os.path.join(d, "journal.jsonl")) - 5: return None
        with open(f, encoding="utf-8") as fh: prog = json.load(fh).get("workflowProgress") or []
        ag = [(p.get("agentId") or "", p.get("state") == "done") for p in prog if p.get("type") == "workflow_agent"]
    except Exception:
        return None
    return ag or None


def slots(d):
    """이 런의 자리들 → {"n": 자리 수, "done": 끝난 자리 수, "dead": 못 끝낸 자리의 에이전트 id, "files": 에이전트 파일 수, "ended": 끝난 런인가}"""
    files = [os.path.basename(f)[6:-6] for f in glob.glob(os.path.join(d, "agent-*.jsonl"))]
    rec = record(d)
    if rec:
        return {"n": len(rec), "done": sum(1 for _, ok in rec if ok), "dead": [a for a, ok in rec if not ok],
                "files": len(files), "ended": True}
    # 완료 기록이 없으면(도는 중 · 죽은 런) journal 의 key 로 센다. 같은 key 를 여러 에이전트가 맡았으면 마지막 것이 그 자리의 주인이다.
    owner, done, seen = {}, set(), set()
    try:
        with open(os.path.join(d, "journal.jsonl"), encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                try: o = json.loads(ln)
                except Exception: continue
                if not isinstance(o, dict) or o.get("type") not in ("started", "result"): continue
                aid = o.get("agentId") or ""
                k = o.get("key") or aid
                if not k: continue
                seen.add(aid)
                if o["type"] == "result": done.add(k)
                if o["type"] == "started" or k not in owner: owner[k] = aid
    except Exception:
        pass
    # journal 에 한 줄도 없는 에이전트 파일은 저마다 못 끝낸 자리로 센다(journal 이 없는 옛 런 포함)
    for a in files:
        if a not in seen: owner["file:" + a] = a
    return {"n": len(owner), "done": len(done), "dead": [a for k, a in owner.items() if k not in done],
            "files": len(files), "ended": False}


def stat(d):
    """(slots 결과, mtime)"""
    j = os.path.join(d, "journal.jsonl")
    try: mt = os.path.getmtime(j if os.path.exists(j) else d)
    except Exception: mt = 0
    return slots(d), mt


def why(d, s):
    """못 끝낸 자리의 에이전트가 남긴 마지막 줄로 사유 분류."""
    sig = collections.Counter()
    for aid in s["dead"]:
        last = None
        try:
            for ln in open(os.path.join(d, "agent-%s.jsonl" % aid), encoding="utf-8", errors="replace"):
                if ln.strip(): last = ln
        except Exception: pass
        if not last: sig["빈 파일"] += 1; continue
        s_low = last.lower()
        if "[request interrupted by user" in s_low: sig["중간에 멈춤(사람이 멈춤 · 재시작)"] += 1
        elif "<synthetic>" in s_low and "limit" in s_low: sig["세션/레이트 한도"] += 1
        elif "error" in s_low: sig["에러"] += 1
        else: sig["미상"] += 1
    return sig


def idle_age(d):
    """이 run이 마지막으로 무언가를 쓴 뒤 흐른 초. 파일이 없으면 매우 큰 값."""
    newest = 0
    for f in glob.glob(os.path.join(d, "agent-*.jsonl")) + [os.path.join(d, "journal.jsonl")]:
        try: newest = max(newest, os.path.getmtime(f))
        except Exception: pass
    return (time.time() - newest) if newest else 1e9


def running(d, s):
    """못 끝낸 자리가 있는데 최근까지 쓰고 있었다 = 아직 도는 중(실패 아님).
       완료 기록이 있으면 끝난 런이라 보류하지 않는다. 끝나자마자 재면 3분 동안 「아직 도는 중」이라고 했다."""
    return not s["ended"] and s["n"] > s["done"] and idle_age(d) < IDLE_SEC


def line(rid, s, inprog=False):
    a, r = s["n"], s["done"]
    pct = (r / a * 100) if a else 0
    if inprog:
        return "  ⏳ %-22s 자리 %3d · 결과 %3d · 진행 중 — 판정 보류" % (rid, a, r)
    mark = "✅" if pct >= THRESH * 100 else ("⚠️" if pct >= 50 else "❌")
    more = " · 에이전트 %d개(이어 달림)" % s["files"] if s["files"] > a else ""
    return "  %s %-22s 자리 %3d · 결과 %3d · 완료율 %5.1f%%%s" % (mark, rid, a, r, pct, more)


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    R = runs()

    if "--check" in sys.argv and args:
        d = R.get(args[0])
        if not d: print("run 없음:", args[0]); return 2
        s, _ = stat(d)
        pct = (s["done"] / s["n"]) if s["n"] else 0
        if running(d, s):
            print(line(args[0], s, inprog=True))
            print("  ⏳ 마지막 활동 %.0f초 전 — 아직 도는 중이다. 끝난 뒤 다시 확인할 것"
                  % idle_age(d))
            return 3          # 0(정상)·1(신뢰 불가)와 구분: '아직 판정할 수 없음'
        print(line(args[0], s))
        if pct < THRESH:
            print("  ★신뢰 불가 — 결과를 채택하기 전에 재실행/resume 검토")
            for k, v in why(d, s).most_common(): print("    %3d  %s" % (v, k))
            return 1
        return 0

    if args:  # 특정 run 상세
        rid = args[0]
        d = R.get(rid) or R.get([k for k in R if k.startswith(rid)][0] if [k for k in R if k.startswith(rid)] else "")
        if not d: print("run 없음:", rid); return 2
        s, _ = stat(d)
        inprog = running(d, s)
        print(line(os.path.basename(d), s, inprog=inprog)); print()
        if inprog:
            print("  ⏳ 마지막 활동 %.0f초 전 — 아직 도는 중이라 미완 사유 분류는 의미가 없다."
                  % idle_age(d))
            print("  경로:", d.replace(os.path.expanduser("~"), "~"))
            return 3
        w = why(d, s)
        if w:
            print("  미완 사유:")
            for k, v in w.most_common(): print("    %3d  %s" % (v, k))
        print("  경로:", d.replace(os.path.expanduser("~"), "~"))
        return 0

    rows = []
    for rid, d in R.items():
        s, mt = stat(d)
        if s["n"]: rows.append((mt, rid, s, running(d, s)))
    rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
    show = rows if "--all" in sys.argv else rows[:20]

    # 진행 중인 run은 통계·위험 판정에서 뺀다 — 아직 결과가 없는 게 정상이라 섞으면 지표가 흐려진다
    fin = [x for x in rows if not x[3]]
    inp = [x for x in rows if x[3]]
    ta = sum(x[2]["n"] for x in fin); tr = sum(x[2]["done"] for x in fin)
    print("전체 %d런(완료 %d · 진행 중 %d) · 자리 %d · 결과 %d · 미완 %d (%.1f%%)"
          % (len(rows), len(fin), len(inp), ta, tr, ta - tr, 100 * (ta - tr) / max(ta, 1)))
    bad = [x for x in fin if x[2]["n"] >= 20 and x[2]["done"] < x[2]["n"] * THRESH]
    print("완료율 %d%% 미만(20자리 이상, 진행 중 제외): %d건" % (THRESH * 100, len(bad)))
    print()
    for mt, rid, s, ip in show: print(line(rid, s, inprog=ip))
    if bad and "--all" not in sys.argv:
        print()
        print("★위험 run (상세는 wf-health.py <run_id>):")
        for mt, rid, s, ip in sorted(bad, key=lambda x: -(x[2]["n"] - x[2]["done"]))[:8]:
            print(line(rid, s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
