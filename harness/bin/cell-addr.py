#!/usr/bin/env python3
"""cell-addr: 셀(tmux 창) 이름으로 그 셀 claude 의 세션 메시지 주소(uds:/tmp/cc-socks/<pid>.sock)를 찾는다.
셀끼리 글을 보내는 정본은 SendMessage(세션 메시지)다. 입력창을 거치지 않아 사용자 글과 섞이지 않고, 바쁜 셀은 받아 두었다가 읽는다.
주소는 셀 claude 의 프로세스 번호라 셀이 다시 뜨면 바뀐다. 외우지 말고 보낼 때마다 이걸로 찾는다.
쓰는 법:
  cell-addr "셀 이름"     → uds:/tmp/cc-socks/<pid>.sock   (그대로 SendMessage 의 to 에 넣는다)
  cell-addr               → 전 셀 표(번호 · 이름 · 주소)
  cell-addr --json        → 전 셀 JSON
  이름은 정확히 → 대소문자 · 띄어쓰기 무시 → 한 셀에만 맞는 부분 이름 순으로 찾는다(둘 이상 맞으면 후보를 보이고 rc 1).
rc: 0 = 찾음 · 1 = 그 셀이 없음 · claude 가 안 돎 · 소켓 없음 · 이름이 애매함 · 2 = tmux 를 못 읽음(판정 불가)
이 도구는 주소만 찾는다. 보내지 않는다.
"""
import json, os, re, subprocess, sys

TMUX = next((p for p in ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux") if os.path.exists(p)), "tmux")
SOCK = os.environ.get("CELL_ADDR_TMUX_SOCK") or "claude-web"
SESS = os.environ.get("CELL_ADDR_SESSION") or "claude"
SOCKDIR = os.environ.get("CELL_ADDR_SOCKDIR") or "/tmp/cc-socks"
CL = re.compile(r"(^|/)claude$|/claude/versions/[^/]+$")   # agent-hook.js·서버와 같은 이름 규칙(버전 경로로 뜬 것도 claude)


def cells():
    """창마다 (번호, 이름, 첫 팬 pid). tmux 를 못 읽으면 None."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-s", "-t", SESS, "-F", "#{window_index}\t#{pane_index}\t#{pane_pid}\t#{window_name}"],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    first = {}
    for ln in r.stdout.splitlines():
        f = ln.split("\t", 3)
        if len(f) != 4 or not f[0].isdigit() or not f[1].isdigit():
            continue
        k = int(f[0])
        if k not in first or int(f[1]) < first[k][0]:     # 셀은 창의 첫 팬(도우미·분할 팬이 아니라)
            first[k] = (int(f[1]), f[2], f[3])
    return [(k, v[2], v[1]) for k, v in sorted(first.items())]


def procs():
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return {}
    P = {}
    for ln in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(.*?)\s*$", ln)
        if m:
            P[m.group(1)] = (m.group(2), m.group(3))
    return P


def claude_of(pane_pid, P):
    """그 팬 아래(3단까지) 첫 claude 프로세스 번호 — 셀 껍데기(resume-cell.sh) 밑에 claude 가 하나 돈다."""
    if pane_pid in P and CL.search(P[pane_pid][1]):          # 창이 claude 로 바로 뜬 경우(껍데기 없이)
        return pane_pid
    kids = {}
    for pid, (pp, _) in P.items():
        kids.setdefault(pp, []).append(pid)
    lvl = [pane_pid]
    for _ in range(3):
        nxt = []
        for p in lvl:
            for c in sorted(kids.get(p, []), key=int):
                if CL.search(P[c][1]):
                    return c
                nxt.append(c)
        lvl = nxt
    return ""


def addr_of(pid):
    s = os.path.join(SOCKDIR, "%s.sock" % pid)
    try:
        import stat
        return ("uds:" + s) if pid and stat.S_ISSOCK(os.stat(s).st_mode) else ""
    except Exception:
        return ""


def table():
    W = cells()
    if W is None:
        return None
    P = procs()
    rows = []
    for idx, name, pp in W:
        c = claude_of(pp, P)
        rows.append({"i": idx, "name": name, "pid": c, "addr": addr_of(c)})
    return rows


def pick(rows, q):
    norm = lambda s: re.sub(r"[\s_\-/]+", "", s).casefold()
    for test in (lambda r: r["name"] == q, lambda r: norm(r["name"]) == norm(q), lambda r: norm(q) in norm(r["name"])):
        hit = [r for r in rows if test(r)]
        if hit:
            return hit
    return []


def main(argv):
    rows = table()
    if rows is None:
        print("tmux(%s · %s)를 못 읽었다 — 판정할 수 없다" % (SOCK, SESS), file=sys.stderr)
        return 2
    args = [a for a in argv if not a.startswith("--")]
    if "--json" in argv and not args:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    if not args:
        for r in rows:
            print("%-3s %-14s %s" % (r["i"], r["name"], r["addr"] or "(claude 안 돎·소켓 없음)"))
        return 0
    hit = pick(rows, " ".join(args))
    if not hit:
        print("그런 셀이 없다: %s · 셀: %s" % (" ".join(args), ", ".join(r["name"] for r in rows)), file=sys.stderr)
        return 1
    if len(hit) > 1:
        print("이름이 여럿에 맞는다 — 정확히 적어 주세요: %s" % ", ".join(r["name"] for r in hit), file=sys.stderr)
        return 1
    r = hit[0]
    if not r["addr"]:
        print("「%s」 셀에 claude 가 안 돌거나 소켓이 없다(다시 뜨는 중일 수 있다 · 잠시 뒤 다시)" % r["name"], file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False) if "--json" in argv else r["addr"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
