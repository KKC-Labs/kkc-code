#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wf-pending.py: 한 세션의 「끝나지 않은 워크플로」를 디스크에서 찾는다(읽기 전용).
계정 전환 · 셀 재시작은 claude 를 다시 띄운다. 대화는 `--resume` 으로 이어지지만 그 프로세스 안에서 돌던 워크플로는 멈춘다.
이 도구는 그런 런을 찾아 「지금 살아 있는 런」과 「이어 달릴 수 있는 런(resumeFromRunId)」을 가른다.
판정:
  · 끝난 런은 완료 기록 `<세션>/workflows/<runId>.json` 을 남긴다(사람이 멈춘 것도).
  · 완료 기록이 없는 런은 지금 그 claude 프로세스 안에 살아 있거나(도는 중 · 한도로 멈춤) 셀이 다시 뜨면서 죽은 것이다.
  · 둘은 「그 런의 마지막 활동이 지금 claude 프로세스가 뜬 뒤인가」로 가른다.
  · 죽은 런도 같은 세션(sid)으로 다시 열었으면 이어 달릴 수 있다. 끝난 에이전트는 캐시로 건너뛰고 시작만 한 에이전트는 처음부터 돈다.
  · 한도로 멈춘 런은 기다려도 이어 가지 않는다. 한도가 풀리면 워크플로가 그 자리를 새 에이전트로 처음부터 다시 돌린다.
    그래서 다시 띄우면 잃는 것이 있는 런은 일하는 중인 런뿐이다(`--working`).
사용:
  wf-pending.py --session <sid | 세션 폴더 | 트랜스크립트(.jsonl)> [--pstart <epoch> | --pane-pid <pid>] [--max-age <시간>] [--json | --brief | --alive]
    --pstart E     마지막 활동 ≥ E 인 런만 = 살아 있는 런(다시 띄우면 멈춘다). E = 그 셀 claude 프로세스가 뜬 시각
    --pane-pid P   tmux 판 pid 에서 claude 프로세스를 찾아 그 시작 시각을 --pstart 로 쓴다(못 찾으면 판정 불가 rc 2)
    (둘 다 없으면)  완료 기록 없는 런 전부. 방금 다시 뜬 세션에서 부르면 「죽었지만 이어 달릴 수 있는 런」이다
    --max-age N    마지막 활동이 N 시간보다 오래된 런은 뺀다(기본 48 · 0 = 제한 없음). 살아 있는 런 판정(--pstart)에는 쓰지 않는다
    --alive        살아 있는 런이 있으면 rc 0(한 줄 요약) · 없으면 rc 1 · 판정 불가 rc 2
    --working      (--alive 와 함께) 한도로 멈춘 런은 빼고 본다 = 다시 띄우면 잃는 것이 있는 런만.
                   계정 전환 · 전체 재시작은 이쪽을 쓴다 · 밤 재시작은 --alive 만
    --brief        재개 브리핑에 넣을 글(없으면 아무것도 안 찍고 rc 1)
    --json         목록을 JSON 한 줄로
종료코드: 0 = 찾음 · 1 = 없음 · 2 = 판정 불가(세션 폴더를 못 찾음 · 프로세스 시작을 못 잼)
서버(webterm-keys.py 의 _wf_running)도 같은 규칙을 쓴다.
"""
import glob, json, os, re, subprocess, sys, time

HOME = os.path.expanduser("~")
LIMIT_RE = re.compile(r"hit your [a-z0-9-]+ limit|usage limit reached", re.I)
FRESH_S = 300          # 이 안에 기록이 쓰였으면 「도는 중」, 넘으면 「조용함」(한도로 멈춘 런은 조용하다)


def sess_dir(arg):
    """sid · 세션 폴더 · 트랜스크립트 경로 → 세션 폴더(없으면 '')."""
    if not arg: return ""
    a = os.path.expanduser(arg)
    if os.path.isdir(a): return a.rstrip("/")
    if a.endswith(".jsonl"): return a[:-6] if os.path.isdir(a[:-6]) else ""
    for f in glob.glob(os.path.join(HOME, ".claude", "projects", "*", os.path.basename(a) + ".jsonl")):
        if os.path.isdir(f[:-6]): return f[:-6]
    return ""


def claude_start_from_ps(ps_text, pane_pid):
    """`ps -axo pid=,ppid=,lstart=,comm=` 출력에서 판(pane_pid) 아래 가장 가까운 claude 프로세스의 시작 epoch. 없으면 None."""
    kids, info = {}, {}
    for ln in (ps_text or "").splitlines():
        f = ln.split(None, 7)
        if len(f) < 8: continue
        kids.setdefault(f[1], []).append(f[0]); info[f[0]] = (" ".join(f[2:7]), f[7])
    def is_claude(comm): return os.path.basename(comm.strip()) == "claude" or "/claude/versions/" in comm
    def when(pid):
        try: return time.mktime(time.strptime(info[pid][0], "%a %b %d %H:%M:%S %Y"))
        except Exception: return None
    p = str(pane_pid).strip()
    if not p.isdigit() or int(p) <= 1: return None   # 0·1 은 판이 아니다 — 그 아래 전체에서 남의 claude 를 집는다
    if p in info and is_claude(info[p][1]): return when(p)
    q, seen = [p], set()
    for _ in range(4):                               # 너비 우선 — 판 셸 → (resume-cell.sh) → claude(더 깊이 훑으면 claude 가 띄운 다른 claude 를 집는다)
        nxt = []
        for x in q:
            for k in kids.get(x, []):
                if k in seen: continue
                seen.add(k)
                if is_claude(info[k][1]): return when(k)
                nxt.append(k)
        q = nxt
        if not q: break
    return None


def claude_start(pane_pid):
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,lstart=,comm="], capture_output=True, text=True, timeout=8,
                            env=dict(os.environ, LC_ALL="C", LANG="C")).stdout
    except Exception: return None
    return claude_start_from_ps(ps, pane_pid)


def _tail_limit(path):
    """에이전트 기록의 끝이 한도 안내로 끝났나(한도로 죽은 에이전트의 표식) — 서버 _wf_tail_limit 과 같은 규칙.
    한도 안내는 늘 합성 글이다: 끝 줄이 message.model == "<synthetic>" 이고 apiError 에 limit 이 들었거나(새 판) 짧은 「You've hit your … limit」 글(옛 판).
    ★본문 글자로 재지 않는다 — 속도 제한 코드를 읽던 에이전트의 끝 줄에도 「rate limit」은 나온다(전 런 5,306개 기록: 이 규칙 밖의 한도 줄 0)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 16000)); t = f.read().decode("utf-8", "replace")
        o = json.loads(t.strip().splitlines()[-1])
        m = o.get("message") or {}
        if m.get("model") != "<synthetic>": return False
        if "limit" in str(o.get("apiError") or ""): return True
        c = m.get("content")
        s = c if isinstance(c, str) else " ".join((b.get("text") or "") for b in (c or []) if isinstance(b, dict))
        return len(s) < 200 and bool(LIMIT_RE.search(s))
    except Exception: return False


def pending(sdir, pstart=None, max_age_h=48, now=None):
    """완료 기록이 없는 런 목록(마지막 활동이 최근인 것부터). pstart 를 주면 **살아 있는 런**만."""
    now = now or time.time(); out = []
    for j in glob.glob(os.path.join(sdir, "subagents", "workflows", "wf_*", "journal.jsonl")):
        rd = os.path.dirname(j); rid = os.path.basename(rd)
        if os.path.exists(os.path.join(sdir, "workflows", rid + ".json")): continue          # 끝난 런(완료 · 실패 · 멈춤)
        ags = glob.glob(os.path.join(rd, "agent-*.jsonl"))
        try: last = max([os.path.getmtime(j)] + [os.path.getmtime(a) for a in ags])
        except Exception: continue
        if pstart is not None:
            if last < pstart: continue                                                       # 프로세스가 다시 뜨기 전의 런 = 죽은 잔재
        elif max_age_h and now - last > max_age_h * 3600: continue
        started = done = 0
        try:
            for l in open(j, encoding="utf-8", errors="replace"):
                if '"result"' in l: done += 1
                elif '"started"' in l: started += 1
        except Exception: pass
        sc = glob.glob(os.path.join(sdir, "workflows", "scripts", "*" + rid + ".js"))
        newest = max(ags, key=os.path.getmtime) if ags else ""
        out.append({"runId": rid, "agents": len(ags), "started": started, "done": done, "last": int(last), "idleSec": int(now - last),
                    "stalled": (now - last) > FRESH_S, "limit": _tail_limit(newest) if newest else False,
                    "script": sc[0] if sc else "", "journal": j})
    out.sort(key=lambda x: -x["last"])
    return out


def brief(rows):
    """재개 브리핑에 넣을 글 — 다시 뜬 셀이 처음부터 다시 돌리지 않게."""
    L = ["⏸ **이 세션에 끝나지 않은 워크플로가 %d개 있다** — 셀이 다시 뜨면서(계정 전환 · 재시작) 멈춘 것이다. **처음부터 다시 돌리지 말 것.**" % len(rows)]
    for r in rows[:4]:
        L.append("   · `%s` — 에이전트 %d개 중 끝난 것 %d · 마지막 활동 %s%s%s" % (
            r["runId"], max(r["agents"], r["started"]), r["done"], time.strftime("%m-%d %H:%M", time.localtime(r["last"])),
            " · 한도로 멈춤" if r["limit"] else "", (" · 스크립트 `%s`" % r["script"].replace(HOME, "~")) if r["script"] else " · 스크립트 경로는 대화 기록의 그 Workflow 결과(Script file:)에"))
    if len(rows) > 4: L.append("   · …외 %d개(`python3 ~/.kkc-code/wf-pending.py --session <sid>`)" % (len(rows) - 4))
    L.append("   ▶이어 달리기: `Workflow({scriptPath: \"<스크립트>\", resumeFromRunId: \"<runId>\"})` — **끝난 에이전트는 다시 돌지 않는다**")
    L.append("     (스크립트와 프롬프트를 바꾸지 않았을 때 · 시작만 하고 못 끝낸 에이전트는 처음부터 돈다 · 사용자가 시킨 워크플로의 연장이다).")
    L.append("     못 끝낸 에이전트가 하던 조사는 `python3 ~/.kkc-code/wf-harvest.py --harvest <runId>` 로 건져 참고할 수 있다.")
    if any(r["limit"] for r in rows):
        L.append("     ★한도로 죽은 에이전트는 한도가 풀려도 이어 가지 않고 처음부터 다시 돈다 — 한꺼번에 많이 돌려 곧바로 다시 한도에 걸릴 런이면")
        L.append("       건진 것을 먼저 읽고, 남은 것만 좁혀서(동시 수를 줄여) 돌릴 것.")
    L.append("     이미 이어 달렸거나 더는 필요 없는 런이면 무시한다.")
    return "\n".join(L)


def main(argv):
    a = {"session": "", "pstart": None, "pane": "", "age": 48.0, "mode": "text", "working": False}
    i = 0
    while i < len(argv):
        k = argv[i]
        if k == "--session" and i + 1 < len(argv): a["session"] = argv[i + 1]; i += 2
        elif k == "--pstart" and i + 1 < len(argv):
            try: a["pstart"] = float(argv[i + 1])
            except Exception: print("--pstart 는 epoch 숫자여야 한다 — 판정 불가"); return 2
            i += 2
        elif k == "--pane-pid" and i + 1 < len(argv): a["pane"] = argv[i + 1]; i += 2
        elif k == "--max-age" and i + 1 < len(argv):
            try: a["age"] = float(argv[i + 1])
            except Exception: print("--max-age 는 숫자여야 한다 — 판정 불가"); return 2
            i += 2
        elif k in ("--json", "--brief", "--alive"): a["mode"] = k[2:]; i += 1
        elif k == "--working": a["working"] = True; i += 1
        else: print(__doc__); return 2
    sd = sess_dir(a["session"])
    if not sd:
        if a["mode"] != "brief": print("세션 폴더를 못 찾았다(%s) — **판정할 수 없다**" % (a["session"] or "인자 없음"))
        return 2
    if a["pane"]:
        a["pstart"] = claude_start(a["pane"])
        if a["pstart"] is None:
            if a["mode"] != "brief": print("판 pid %s 아래에서 claude 프로세스를 못 찾았다 — **판정할 수 없다**" % a["pane"])
            return 2
    if a["mode"] == "alive" and a["pstart"] is None:
        print("--alive 에는 --pstart 또는 --pane-pid 가 있어야 한다 — **판정할 수 없다**"); return 2
    rows = pending(sd, a["pstart"], a["age"])
    if a["working"]: rows = [r for r in rows if not (r["stalled"] and r["limit"])]      # 한도로 멈춘 런은 뺀다 — 다시 띄워도 잃는 것이 없다
    if a["mode"] == "json": print(json.dumps(rows, ensure_ascii=False)); return 0 if rows else 1
    if not rows:
        if a["mode"] != "brief": print("끝나지 않은 워크플로 없음" + (" (살아 있는 런 기준)" if a["pstart"] is not None else ""))
        return 1
    if a["mode"] == "brief": print(brief(rows)); return 0
    for r in rows:
        print("%s · 에이전트 %d · 끝난 것 %d · %s%s · 마지막 활동 %s%s" % (
            r["runId"], max(r["agents"], r["started"]), r["done"], "조용 %d분" % (r["idleSec"] // 60) if r["stalled"] else "도는 중",
            " · 한도로 멈춤" if r["limit"] else "", time.strftime("%m-%d %H:%M", time.localtime(r["last"])),
            (" · " + r["script"].replace(HOME, "~")) if r["script"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
