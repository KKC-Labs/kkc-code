#!/usr/bin/env python3
"""alt-watch.py: 셀이 대체 화면(alternate screen)에 갇히는 순간을 잡는다.
tmux 판이 대체 화면에 머무르면 그 셀의 출력이 스크롤백에 쌓이지 않아, 화면에서 밀려난 글이 되돌릴 수 없이 사라진다.
이 도구는 몇 초마다 전 셀을 보고, 갇힌 순간의 화면과 직전 스크롤백을 남긴 뒤 빠져나오게 한다.
"""
import subprocess, time, os, sys

TM = "/opt/homebrew/bin/tmux"
SOCK = os.environ.get("ALT_WATCH_SOCK") or "claude-web"
LOG = os.environ.get("ALT_WATCH_LOG") or os.path.expanduser("~/Library/Logs/alt-watch.log")
os.makedirs(os.path.dirname(LOG), exist_ok=True)


def say(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))


def tmux(*args, timeout=6):
    try:
        return subprocess.run([TM, "-u", "-L", SOCK] + list(args), capture_output=True, text=True,
                              timeout=timeout).stdout
    except Exception:
        return ""


def snapshot():
    ""
    out = tmux("list-windows", "-a",
               "-F", "#{window_id}|#{window_index}|#{alternate_on}|#{pane_tty}|#{pane_current_command}|#{window_name}")
    rows = []
    for line in out.strip().split("\n"):
        p = line.split("|", 5)      # 이름은 맨 뒤: 이름에 「|」 가 있어도 칸이 밀리지 않는다
        if len(p) == 6 and p[0].startswith("@"):
            rows.append({"id": p[0], "i": p[1], "alt": p[2], "tty": p[3], "cmd": p[4], "name": p[5]})
    return rows


def main():
    say("=== alt-watch 시작 (pid %d) ===" % os.getpid())
    prev = {}
    while True:
        for w in snapshot():
            k, alt = w["id"], w["alt"]
            was = prev.get(k)
            if was == "0" and alt == "1":
                say("★진입 창%s(%s) cmd=%s tty=%s" % (w["i"], w["name"], w["cmd"], w["tty"]))
                say("  --- 진입 직후 화면(대체버퍼) ---")
                cur = [l for l in tmux("capture-pane", "-p", "-t", w["id"]).split("\n") if l.strip()]
                for l in cur[-12:]:
                    say("    " + l[:150])
                say("  --- 진입 직전 스크롤백 꼬리(무엇을 하다 들어갔나) ---")
                back = [l for l in tmux("capture-pane", "-p", "-S", "-80", "-E", "-1", "-t", w["id"]).split("\n") if l.strip()]
                for l in back[-20:]:
                    say("    " + l[:150])
                if w["tty"].startswith("/dev/"):
                    try:
                        with open(w["tty"], "wb", buffering=0) as tf:
                            tf.write(b"\x1b[?1049l")
                        time.sleep(1)
                        na = tmux("display", "-p", "-t", w["id"], "#{alternate_on}").strip()
                        say("  → 자동 탈출: alt=%s" % na)
                        alt = na or alt
                    except Exception as e:
                        say("  → 탈출 실패: %s" % e)
            elif was == "1" and alt == "0":
                say("  복귀 창%s(%s)" % (w["i"], w["name"]))
            prev[k] = alt
        time.sleep(3)


if __name__ == "__main__":
    main()
