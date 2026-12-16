#!/usr/bin/env python3
"""compact-ask: 허브에 「이 셀 지금 압축해 주세요」 부탁을 남긴다. 경고 문턱 전에 스스로 정리를 끝낸 셀이 부른다.
사용: python3 ~/.kkc-code/compact-ask.py [까닭 한 줄]   → 그다음 턴을 끝낸다(「정리 끝났습니다 …, 자동 압축을 기다립니다.」)
rc: 0 = 남김(이 셀은 자동 압축이 켜져 있다) · 1 = 남겼지만 이 셀은 자동 압축이 꺼져 있다(허브가 안 친다 → 사용자에게 /compact 부탁)
    2 = 판정 불가(tmux 셀 밖이라 셀 이름을 모른다 · 표식 안 남김)
"""
import json, os, re, shutil, subprocess, sys, time

HOME = os.path.expanduser("~")
pane = os.environ.get("TMUX_PANE", "")
if not pane or not os.environ.get("TMUX"):
    print("판정 불가: 허브 셀(tmux) 안에서만 쓴다 — 표식을 안 남겼다"); sys.exit(2)
tmux = shutil.which("tmux") or next((p for p in ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux") if os.path.exists(p)), "")
try:
    name = subprocess.run([tmux, "display", "-p", "-t", pane, "#{window_name}"], capture_output=True, text=True, timeout=5).stdout.strip()
except Exception:
    name = ""
cn = re.sub(r"-{2,}", "-", re.sub(r"[ /\[\]]", "-", name)).strip("-")      # 경보 훅·허브 _ac_cn 과 같은 꼴
if not cn:
    print("판정 불가: 셀(창) 이름을 못 읽었다 — 표식을 안 남겼다"); sys.exit(2)
ws = os.path.join(HOME, ".claude", "work-status")
os.makedirs(ws, exist_ok=True)
f = os.path.join(ws, ".compact-ask-" + cn)
tmp = f + ".tmp%d" % os.getpid()
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump({"t": time.time(), "name": name, "pane": pane, "why": " ".join(sys.argv[1:])[:200]}, fh, ensure_ascii=False)
os.replace(tmp, f)

armed = None                                                             # 허브 자동 압축이 이 셀에 걸려 있나(경보 훅과 같은 두 자리)
if not os.path.exists(os.path.join(HOME, ".kkc-code", "autocompact.off")):
    for acf in (os.path.join(HOME, "Library", "Application Support", "kkc-code", "webterm-autocompact.json"),
                os.path.join(HOME, "Library", "Application Support", "webterm", "webterm-autocompact.json")):
        try:
            d = json.load(open(acf, encoding="utf-8"))
        except Exception:
            continue
        c = (d.get("cells") or {}).get(name)
        armed = bool(d.get("on", True) and isinstance(c, dict) and c.get("left"))
        break
else:
    armed = False
if armed:
    print("허브에 압축 부탁을 남겼다(%s). 이 턴을 끝내면 허브가 쉬는 것을 두 번 확인하고 /compact 와 이어가는 말을 넣는다." % name)
    sys.exit(0)
print("부탁은 남겼지만 이 셀(%s)은 허브 자동 압축이 %s — 허브가 안 친다. 사용자께 「/compact 부탁드립니다」라고 할 것."
      % (name, "꺼져 있다" if armed is False else "켜져 있는지 확인하지 못했다"))
sys.exit(1)
