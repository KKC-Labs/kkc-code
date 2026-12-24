#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wf-harvest.py: 한도 · 중단으로 멈춘 워크플로의 작업을 디스크에서 건져 낸다.
워크플로가 세션 한도에 걸리면 최종 결과는 비어도, 에이전트 기록 파일에는 그때까지의 조사 · 발견이
그대로 남아 있다(마지막 줄만 한도 안내다). 이 도구는 그것을 파일로 모은다.
이어 달리기(Workflow 의 resumeFromRunId)는 같은 세션(sid)에서만 된다. 셀 재시작 · 계정 전환이 `--resume <sid>` 로
같은 세션을 다시 열면 그 뒤에도 이어 달릴 수 있다(다시 뜬 셀에는 hooks/wf-pending.py 가 알려 준다).
이 도구는 시작만 하고 못 끝낸 에이전트의 조사를 건질 때, 그리고 sid 가 달라진 새 세션에서 쓴다.
새 세션에서는 이어 달리기 대신 「건지기 → 남은 것만 새로 실행」이 맞다.
사용:
  python3 wf-harvest.py --list [--days 7]      # 최근 런과 완료율 · 멈춘 까닭
  python3 wf-harvest.py --harvest <runId>      # 그 런의 작업을 파일로 건져 낸다
  python3 wf-harvest.py --harvest --latest     # 가장 최근 런
결과는 ~/.claude/workflow-harvest/<runId>/ 에 남는다(세션과 무관한 곳이라 다음 세션도 읽는다).
"""
import glob, importlib.util, json, os, re, sys, time

HOME = os.path.expanduser("~")
# 전 프로필을 훑되 runId로 중복을 접는다 — projects가 공용이라 같은 런이 프로필 수만큼 보인다.
PAT = os.path.join(HOME, ".kkc-code", "cc-profiles", "*", "projects", "*", "*",
                   "subagents", "workflows", "wf_*")
OUT = os.path.join(HOME, ".claude", "workflow-harvest")
LIMIT_RE = re.compile(r"hit your [\w -]{1,24}limit|usage limit reached|rate.?limit", re.I)


def _health():
    """옆의 wf-health.py: 「몇 자리 중 몇 자리가 끝났나」는 그쪽 셈 하나만 쓴다."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wf-health.py")
    spec = importlib.util.spec_from_file_location("wf_health", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


HEALTH = _health()


def runs():
    """runId → 디렉토리(중복 제거). 같은 런이 여러 프로필에 보이면 아무거나 하나면 된다."""
    out = {}
    for d in glob.glob(PAT):
        out.setdefault(os.path.basename(d), d)
    return out


WROTE = ("Write", "Edit", "NotebookEdit")
ARGKEY = ("file_path", "path", "command", "pattern", "query", "url", "prompt")


def agent_texts(path):
    """에이전트 한 명에게서 **재사용 가능한 것**을 뽑는다.
       ★실측: assistant text는 268B뿐인데 thinking 99,766B · tool_use 106,237B ·
         tool_result 282,043B였다. 에이전트는 말로 서술하지 않고 **도구로 일한다.**
         그래서 text만 보면 "건질 게 없다"는 정반대 결론이 난다(내 첫 판이 그랬다).
       뽑는 것: ①**도구 원장**(무엇을 조사하고 무엇을 만들었나 — 실질적으로 가장 값지다)
                ②★**이미 디스크에 쓴 파일 목록** + 현존 여부 ③assistant text(작다).
       ★못 뽑는 것 — **thinking은 디스크에 내용이 없다.** 블록은 남지만 `thinking: ''`에 signature만
         있다. 바이트만 보면 99KB라 "분석이 여기 있다"고 착각하기 쉬운데 전부 서명이다.
         → **에이전트의 추론은 회수 불가**다. 그래서 이 도구는 사후 보험일 뿐이고, 진짜 해법은
         워크플로를 짤 때 각 에이전트가 **결과를 파일로 먼저 떨구게** 하는 것이다.
       안 뽑는 것: tool_result 본문(대부분 읽어온 파일 내용이라 크고, 원본에서 다시 읽으면 된다)."""
    prompt, says, killed = "", [], False
    tools, wrote, tr_bytes = [], [], 0
    try:
        for ln in open(path, encoding="utf-8"):
            ln = ln.strip()
            if not ln: continue
            try: e = json.loads(ln)
            except Exception: continue
            m = e.get("message") or {}
            c = m.get("content")
            if e.get("type") == "user" and not prompt:
                if isinstance(c, str): prompt = c
                elif isinstance(c, list):
                    prompt = "".join(x.get("text", "") for x in c if isinstance(x, dict))
            if e.get("type") == "user" and isinstance(c, list):
                for x in c:
                    if isinstance(x, dict) and x.get("type") == "tool_result":
                        tr_bytes += len(json.dumps(x, ensure_ascii=False))
            if e.get("type") == "assistant" and isinstance(c, list):
                for x in c:
                    if not isinstance(x, dict): continue
                    if x.get("type") == "text" and x.get("text", "").strip():
                        says.append(("말", x["text"]))
                        # 한도 안내는 Claude Code 가 넣는 합성 줄이고 늘 마지막 말이다. rate limit 을 이야기한 보통 글은 멈춘 것이 아니다
                        killed = m.get("model") == "<synthetic>" and bool(LIMIT_RE.search(x["text"]))
                    elif x.get("type") == "thinking" and (x.get("thinking") or "").strip():
                        says.append(("생각", x["thinking"]))
                    elif x.get("type") == "tool_use":
                        nm = x.get("name", "?"); inp = x.get("input") or {}
                        arg = ""
                        for k in ARGKEY:
                            if isinstance(inp.get(k), str): arg = inp[k]; break
                        tools.append("%s: %s" % (nm, arg[:160].replace("\n", " ")))
                        if nm in WROTE and isinstance(inp.get("file_path"), str):
                            wrote.append(inp["file_path"])
    except Exception as ex:
        says.append(("오류", "(읽기 실패: %s)" % ex))
    return {"prompt": prompt, "says": says, "killed": killed,
            "tools": tools, "wrote": sorted(set(wrote)), "tr_bytes": tr_bytes}


def stat(d):
    """(에이전트 파일들, wf-health 의 자리 셈)"""
    return sorted(glob.glob(os.path.join(d, "agent-*.jsonl"))), HEALTH.slots(d)


def do_list(days):
    now = time.time()
    rows = []
    for rid, d in runs().items():
        ag, s = stat(d)
        if not ag: continue
        n, res = s["n"], s["done"]
        mt = max([os.path.getmtime(f) for f in ag] or [os.path.getmtime(d)])
        if days and (now - mt) > days * 86400: continue
        # 못 끝낸 자리의 앞 3명만 표본: 리미트는 전원 동시에 맞는다(파일 이름순 앞 3명은 이미 끝낸 에이전트일 수 있었다)
        killed = any(agent_texts(os.path.join(d, "agent-%s.jsonl" % a))["killed"] for a in s["dead"][:3])
        body = sum(os.path.getsize(f) for f in ag)
        rows.append((mt, rid, n, res, killed, body, d))
    rows.sort(reverse=True)
    if not rows:
        print("최근 %d일 안에 워크플로 런이 없다." % days); return 0
    print("── 최근 워크플로 런 (%d건) · 결과<자리 이면 회수 대상" % len(rows))
    for mt, rid, n, res, killed, body, d in rows:
        pct = (res * 100 // n) if n else 0
        flag = "🔴리미트사망" if killed and res < n else ("⚠️미완" if res < n else "✅")
        print("  %s  %-22s 자리%-3d 결과%-3d %3d%%  %-10s 본문 %5.1fMB"
              % (time.strftime("%m-%d %H:%M", time.localtime(mt)), rid, n, res, pct, flag, body / 1e6))
        proj = d.split("/projects/")[1].split("/")[0] if "/projects/" in d else "?"
        print("      %s" % proj)
    print("\n회수: python3 wf-harvest.py --harvest <runId>")
    return 0


def do_harvest(rid):
    rs = runs()
    if rid in ("--latest", "latest"):
        cand = [(max([os.path.getmtime(f) for f in glob.glob(os.path.join(d, "agent-*.jsonl"))] or [0]), k)
                for k, d in rs.items()]
        cand = [c for c in cand if c[0]]
        if not cand: print("런이 없다."); return 1
        rid = max(cand)[1]
    d = rs.get(rid)
    if not d:
        # 접두사로도 찾아준다(런아이디를 손으로 다 치기 어렵다)
        hits = [k for k in rs if k.startswith(rid) or rid in k]
        if len(hits) == 1: rid, d = hits[0], rs[hits[0]]
        else:
            print("못 찾음: %s  (후보 %d개)" % (rid, len(hits))); return 1

    ag, s = stat(d)
    n, res = s["n"], s["done"]
    dst = os.path.join(OUT, rid)
    os.makedirs(os.path.join(dst, "agents"), exist_ok=True)
    idx = ["# 워크플로 회수 — %s" % rid, "",
           "원본: `%s`" % d.replace(HOME, "~"),
           "자리 %d개 · 끝난 자리 %d개 (%d%%) · 에이전트 %d명" % (n, res, (res * 100 // n) if n else 0, len(ag)),
           "회수 시각: (이 파일 mtime)", "",
           "> ★이건 **끝난 결과가 아니라 중단 시점까지의 작업**이다. 최종 종합은 없을 수 있다.",
           "> 남은 일만 새로 돌리면 되고, 여기 있는 것을 다시 조사하지 말 것.", ""]
    got, allwrote = 0, []
    for f in ag:
        aid = os.path.basename(f)[6:-6]
        r = agent_texts(f)
        body = "\n\n---\n\n".join("### [%s]\n%s" % (kind, t) for kind, t in r["says"])
        if not body.strip() and not r["tools"]: continue
        got += 1
        allwrote += r["wrote"]
        with open(os.path.join(dst, "agents", "%s.md" % aid), "w", encoding="utf-8") as fh:
            fh.write("# agent %s\n\n## 받은 지시\n\n%s\n" % (aid, r["prompt"][:6000]))
            if r["wrote"]:
                fh.write("\n## ★이 에이전트가 이미 디스크에 쓴 파일\n\n"
                         + "\n".join("- `%s` %s" % (w, "(있음)" if os.path.exists(w) else "(사라짐)")
                                     for w in r["wrote"]) + "\n")
            fh.write("\n## 도구 원장 (무엇을 했나 · %d회)\n\n%s\n"
                     % (len(r["tools"]), "\n".join("%3d. %s" % (i + 1, t) for i, t in enumerate(r["tools"]))))
            fh.write("\n## 생각·발언 전문\n\n%s\n" % body)
        alive_n = sum(1 for w in r["wrote"] if os.path.exists(w))
        idx.append("## %s%s — 도구 %d회 · 발언 %.1fKB%s"
                   % (aid, " 🔴리미트로 중단" if r["killed"] else "",
                      len(r["tools"]), len(body.encode()) / 1024,
                      " · 쓴 파일 %d개(현존 %d)" % (len(r["wrote"]), alive_n) if r["wrote"] else ""))
        idx.append("지시: %s" % (r["prompt"][:200].replace("\n", " ") or "(못 읽음)"))
        idx.append("전문: `agents/%s.md` — 도구 원장이 이 에이전트가 실제로 한 일이다" % aid)
        idx.append("")
    if allwrote:
        alive = [w for w in sorted(set(allwrote)) if os.path.exists(w)]
        idx[6:6] = ["## ★이미 만들어져 디스크에 남은 산출물 %d개 — **다시 만들지 말 것**" % len(alive),
                    ""] + ["- `%s`" % w for w in alive] + [""]
    open(os.path.join(dst, "RECOVERED.md"), "w", encoding="utf-8").write("\n".join(idx))
    print("✅ 회수: %d/%d명 · 이미 쓴 파일 %d개" % (got, len(ag), len(set(allwrote))))
    print("   %s" % os.path.join(dst, "RECOVERED.md").replace(HOME, "~"))
    print("   ★다음 세션에서도 읽힌다 — 세션 폴더가 아니라 ~/.claude/workflow-harvest 아래다.")
    return 0


def main():
    a = sys.argv[1:]
    days = 7
    if "--days" in a:
        try: days = int(a[a.index("--days") + 1])
        except Exception: pass
    if not a or "--list" in a:
        return do_list(days)
    if a[0] == "--harvest":
        return do_harvest(a[1] if len(a) > 1 else "--latest")
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main())
