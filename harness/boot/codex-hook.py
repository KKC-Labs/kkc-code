#!/usr/bin/env python3
# -*- coding: utf-8 -*-
""
import json, os, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.environ.get("CODEX_HOOK_GUARD") or os.path.join(HERE, "danger-guard.js")
BRIEF = os.environ.get("CODEX_HOOK_BRIEF") or os.path.join(HERE, "cc-resume-brief.sh")
LOG = os.environ.get("CODEX_HOOK_LOG") or ""
BRIEF_MAX = 12000


def log(ev, what, rc):
    if not LOG: return
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s\t%s\t%s\t%s\n" % (time.strftime("%m-%d %H:%M:%S"), ev, rc, re.sub(r"\s+", " ", what)[:160]))
    except Exception: pass


def node():
    return shutil.which("node") or next((p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if os.path.exists(p)), "")


def guard(payload):
    """danger-guard.js 에 Claude 꼴 입력 하나 → (종료코드, stderr). 가드가 없거나 못 돌면 (0, "") — 통과."""
    nb = node()
    if not (nb and os.path.isfile(GUARD)): return 0, ""
    env = dict(os.environ)
    env.setdefault("WEBTERM_NOTIFY", "1")          # 가드는 셀(허브가 띄운 판)에서만 켜진다 — 이어받기 판도 셀이다
    try:
        p = subprocess.run([nb, GUARD], input=json.dumps(payload), capture_output=True, text=True, timeout=15, env=env)
        return p.returncode, p.stderr
    except Exception: return 0, ""


def cmd_text(c):
    """codex 의 command 는 글 또는 목록(["bash","-lc","…"]) — 가드가 읽는 한 줄 글로."""
    if isinstance(c, list):
        c = [str(x) for x in c]
        if len(c) >= 3 and os.path.basename(c[0]) in ("bash", "zsh", "sh") and c[1] in ("-lc", "-c"): return c[2]
        return " ".join(c)
    return str(c or "")


def patch_paths(txt, cwd):
    out = []
    for m in re.finditer(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", str(txt or ""), re.M):
        p = os.path.expanduser(m.group(1).strip())
        out.append(p if os.path.isabs(p) else os.path.join(cwd or os.getcwd(), p))
    return out


def main():
    try: d = json.loads(sys.stdin.read() or "{}")
    except Exception: return 0
    if not isinstance(d, dict): return 0
    ev = d.get("hook_event_name") or ""
    if ev == "PreToolUse":
        tool = d.get("tool_name") or ""
        ti = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
        if tool in ("Bash", "exec_command", "shell"):
            c = cmd_text(ti.get("command") if "command" in ti else ti.get("cmd"))
            rc, err = guard({"tool_name": "Bash", "tool_input": {"command": c}, "cwd": d.get("cwd") or ""})
            log(ev, "Bash " + c, rc)
            if rc == 2:
                sys.stderr.write(err or "KKC CODE 안전가드가 막았습니다"); return 2
            return 0
        if tool == "apply_patch":
            for p in patch_paths(cmd_text(ti.get("command")), d.get("cwd")):
                rc, err = guard({"tool_name": "Write", "tool_input": {"file_path": p, "content": ""}, "cwd": d.get("cwd") or ""})
                log(ev, "apply_patch " + p, rc)
                if rc == 2:
                    sys.stderr.write(err or "KKC CODE 안전가드가 그 파일 고치기를 막았습니다"); return 2
            return 0
        log(ev, tool, 0)
        return 0
    if ev == "SessionStart":
        txt = ""
        if os.path.isfile(BRIEF):
            env = dict(os.environ); env.setdefault("CLAUDE_PROJECT_DIR", d.get("cwd") or os.getcwd())
            try:
                txt = subprocess.run(["/bin/bash", BRIEF], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=env).stdout
            except Exception: txt = ""
        log(ev, "브리핑 %d자" % len(txt), 0)
        if txt.strip():
            ctx = ("[KKC CODE 셀 브리핑 — Claude 가 이 셀에서 받는 것과 같은 상태 파일 · 사용자 말씀. 이어받기 지시서와 다르면 지시서가 먼저]\n"
                   + txt[:BRIEF_MAX])
            sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}}, ensure_ascii=False))
        return 0
    log(ev, "", 0)
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except SystemExit: raise
    except Exception: sys.exit(0)
