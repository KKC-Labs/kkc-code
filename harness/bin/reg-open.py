#!/usr/bin/env python3
"""KKC CODE 첫 패스키 등록 주소 열기 — 이 맥의 터미널에서 한 번 돌린다.

15분 동안만 열리는 첫 등록 창을 만들고, 그 창에 맞는 일회용 번호가 든 주소를 이 터미널에만 찍는다.
번호를 모르는 기기(같은 네트워크 · 테일넷의 다른 기기)는 그 15분 사이에 허브에 닿아도 먼저 등록하지 못한다.
패스키가 이미 있으면 아무것도 하지 않는다(하나 더 등록은 잠금을 푼 뒤 허브 설정에서).

  python3 ~/.kkc-code/reg-open.py              등록 창을 열고 주소를 찍는다
  python3 ~/.kkc-code/reg-open.py --code-only  번호만 찍는다(설치 도구가 끝에 주소를 직접 찍을 때)

rc: 0 열었음 · 1 패스키가 이미 있음(또는 패스키 파일을 못 읽음) · 2 열 수 없음(상태 폴더에 못 씀)
"""
import json
import os
import plistlib
import secrets
import sys

HOME = os.path.expanduser("~")
SUP = os.environ.get("KKC_SUP") or os.path.join(HOME, "Library", "Application Support", "kkc-code")
PLIST = os.environ.get("KKC_HUB_PLIST") or os.path.join(HOME, "Library", "LaunchAgents", "com.kkc-code.webhub.plist")
FLAG = os.path.join(SUP, "webterm-allow-register")
CRED = os.path.join(SUP, "webterm-passkey.json")


def addresses():
    """등록을 받는 주소 — 설치가 서비스 설정에 적은 패스키 주소(WT_WAORIGINS · 테일스케일이 있으면 폰 주소)를 그대로 쓴다."""
    env = {}
    try:
        with open(PLIST, "rb") as f:
            env = plistlib.load(f).get("EnvironmentVariables") or {}
    except Exception:
        pass
    wao = [o.strip().rstrip("/") for o in str(env.get("WT_WAORIGINS") or "").split(",") if o.strip()]
    return wao or ["http://localhost:" + str(env.get("WT_PORT") or "9090")]


def passkey_state():
    """"none" = 첫 등록 · "have" = 이미 있음 · "broken" = 파일을 못 읽음(서버도 첫 등록으로 보지 않는다 · 덮지 않게)."""
    try:
        with open(CRED, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return "none"
    except Exception:
        return "broken"
    return "have" if d else "none"


def write_flag(code):
    """번호를 표식 파일에 쓴다(이 사용자만 읽게 0600 · 다 쓴 뒤 바꿔 끼움). 파일을 새로 쓰므로 15분은 지금부터 다시 센다."""
    os.makedirs(SUP, mode=0o700, exist_ok=True)
    tmp = "%s.tmp-%d" % (FLAG, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code + "\n")
        os.replace(tmp, FLAG)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0
    st = passkey_state()
    if st == "have":
        print("패스키가 이미 있습니다. 하나 더 등록은 잠금을 푼 뒤 허브 설정에서 합니다.", file=sys.stderr)
        return 1
    if st == "broken":
        print("패스키 파일을 읽지 못해 등록 창을 열지 않습니다(덮어쓰지 않게): %s" % CRED, file=sys.stderr)
        return 1
    code = secrets.token_urlsafe(18)
    try:
        write_flag(code)
    except OSError as e:
        print("등록 창을 열지 못했습니다: %s" % e, file=sys.stderr)
        return 2
    if "--code-only" in argv:
        print(code)
        return 0
    print("15분 안에 이 주소를 브라우저로 여세요(이 터미널에만 나오는 일회용 주소입니다):")
    for o in addresses():
        print("  %s/#reg=%s" % (o, code))
    print("15분이 지나면 이 명령을 다시 돌려 새 주소를 받습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
