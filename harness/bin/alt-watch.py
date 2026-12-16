#!/usr/bin/env python3
"""alt-watch.py: 셀이 대체 화면(alternate screen)에 갇히는 순간을 잡는다.
tmux 판이 대체 화면에 머무르면 그 셀의 출력이 스크롤백에 쌓이지 않아, 화면에서 밀려난 글이 되돌릴 수 없이 사라진다.
이 도구는 몇 초마다 전 셀을 보고, 갇힌 순간의 화면과 직전 스크롤백을 남긴 뒤 빠져나오게 한다.
"""
import subprocess, time, os, sys

TM = "/opt/homebrew/bin/tmux"
LOG = os.path.expanduser("~/Library/Logs/alt-watch.log")
os.makedirs(os.path.dirname(LOG), exist_ok=True)


def say(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))


def tmux(*args, timeout=6):
    try:
        return subprocess.run([TM] + list(args), capture_output=True, text=True,
                              timeout=timeout).stdout
    except Exception:
        return ""


def snapshot():
    out = tmux("list-windows", "-a",
               "-F", "#{window_index}|#{window_name}|#{alternate_on}|#{pane_tty}|#{pane_current_command}")
    rows = []
    for line in out.strip().split("\n"):
        p = line.split("|")
        if len(p) >= 5 and p[0]:
            rows.append({"i": p[0], "name": p[1], "alt": p[2], "tty": p[3], "cmd": p[4]})
    return rows


def main():
    say("=== alt-watch 시작 (pid %d) ===" % os.getpid())
    prev = {}
    while True:
        for w in snapshot():
            k, alt = w["i"], w["alt"]
            was = prev.get(k)
            if was == "0" and alt == "1":
                say("★진입 창%s(%s) cmd=%s tty=%s" % (w["i"], w["name"], w["cmd"], w["tty"]))
                say("  --- 진입 직후 화면(대체버퍼) ---")
                cur = [l for l in tmux("capture-pane", "-p", "-t", w["i"]).split("\n") if l.strip()]
                for l in cur[-12:]:
                    say("    " + l[:150])
                say("  --- 진입 직전 스크롤백 꼬리(무엇을 하다 들어갔나) ---")
                back = [l for l in tmux("capture-pane", "-p", "-S", "-80", "-E", "-1", "-t", w["i"]).split("\n") if l.strip()]
                for l in back[-20:]:
                    say("    " + l[:150])
                if w["tty"].startswith("/dev/"):
                    try:
                        with open(w["tty"], "wb", buffering=0) as tf:
                            tf.write(b"\x1b[?1049l")
                        time.sleep(1)
                        na = tmux("display", "-p", "-t", w["i"], "#{alternate_on}").strip()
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
