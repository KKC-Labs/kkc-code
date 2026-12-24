#!/usr/bin/env python3
"""codex-resume.py — 보류된 codex 세션 하나를 이어받는다. 허브 60초 틱이 **분리 실행**으로 부른다.

⛔허브 틱에서 직접 돌리지 말 것 — `codex exec resume` 는 몇 분씩 걸려 틱을 통째로 붙잡는다
  (레이아웃 저장·알림 같은 다른 주기 작업이 그동안 멈춘다). 그래서 `detach-run.py` 로 떼어 놓는다.
판정은 **출력**으로 한다(rc 아님 — 한도·모델거부는 rc=0 으로 온다).
또 한도면 다음 리셋 시각으로 미루고 기록을 남겨 둔다(최대 3회, 그 뒤 `.gaveup`).

사용: codex-resume.py <보류기록.json>
"""
import datetime as dt, json, os, re, subprocess, sys, time

HOME = os.path.expanduser("~")
LOG = os.path.join(HOME, ".claude/work-status/codex-resume.log")
LIMIT = re.compile(r"\b429\b|rate limit|too many requests|usage limit", re.I)
AGAIN = re.compile(r"[Tt]ry again at\s+([^\n\"\\]{3,48})")   # ⛔쉼표를 빼지 말 것 — 실제 문구가 "Sep 21st, 2026 3:38 AM" 이라 잘린다

def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception: pass

def parse_when(txt):
    ""
    m = AGAIN.search(txt)
    if not m: return None
    s = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", m.group(1).strip().rstrip("."), flags=re.I)
    now = dt.datetime.now()
    for fmt in ("%b %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p", "%b %d, %Y %H:%M", "%Y-%m-%d %H:%M"):
        try: return dt.datetime.strptime(s, fmt).timestamp()
        except ValueError: pass
    for fmt in ("%I:%M %p", "%H:%M", "%I%p"):          # 시각만 온 경우(옛 형식 대비)
        try:
            t = dt.datetime.strptime(s, fmt).time()
            c = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
            if c <= now: c += dt.timedelta(days=1)
            return c.timestamp()
        except ValueError: pass
    return time.time() + 3600   # 못 읽으면 1시간 뒤 다시 본다

def save(p, rec):
    ""
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(rec, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)

def limit_text(txt):
    ""
    hit = []
    for s in (txt or "").splitlines():
        s = s.strip()
        if s.startswith("{"):
            try: o = json.loads(s)
            except Exception: continue
            if not isinstance(o, dict) or o.get("type") not in ("turn.failed", "error"): continue
            e = o.get("error"); s = str((e.get("message") if isinstance(e, dict) else e) or o.get("message") or "")
        elif not re.match(r"(?:stream )?error\b[^:]{0,40}:", s, re.I): continue
        if LIMIT.search(s): hit.append(s)
    return "\n".join(hit[-3:])

def main():
    if len(sys.argv) < 2: return 2
    p = sys.argv[1]
    try: rec = json.load(open(p, encoding="utf-8"))
    except Exception as e:
        log("기록을 못 읽음 %s: %s" % (p, e)); return 2
    sid, out = rec.get("sid"), rec.get("out")
    if not sid: log("세션 id 없음 — 폐기 %s" % p); os.replace(p, p + ".gaveup"); return 2
    os.environ["PATH"] = "%s/.local/bin:/opt/homebrew/bin:/usr/local/bin:%s" % (HOME, os.environ.get("PATH", ""))
    _h = str(rec.get("home") or "")                                    # 🔑 처음 돌 때의 codex 계정 폴더 — 그사이 허브에서 계정을 바꿨어도 그 세션이 있는 곳에서 잇는다
    os.environ["CODEX_HOME"] = _h if _h and os.path.isfile(os.path.join(_h, "auth.json")) else os.path.join(HOME, ".codex")
    work = "/tmp/codex-resume-%s" % sid[:8]
    os.makedirs(work, exist_ok=True)
    log("이어받기 시작 세션=%s 시도=%s" % (sid[:8], rec.get("tries")))
    cmd = ["codex", "exec", "resume", "--skip-git-repo-check", sid, "-o", out,
           "이어서 계속해줘. 앞서 하던 것을 그대로 마저 끝내라."]
    t0 = time.time()
    try:
        r = subprocess.run(["perl", "-e", "alarm 2700; exec @ARGV"] + cmd,
                           cwd=work, capture_output=True, text=True)
        txt = (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        log("실행 실패: %s" % e); return 2
    got = os.path.getsize(out) if out and os.path.exists(out) and os.path.getmtime(out) >= t0 - 2 else 0
    lim = "" if got > 0 else limit_text(txt)
    if lim:
        now = time.time(); when = parse_when(lim)
        if when:
            rec["tries"] = max(0, int(rec.get("tries") or 1) - 1)   # 기다린 것은 실패가 아니다 — 3회 예산을 안 깎는다
            if when - now > 6 * 3600: rec["auto"], rec["weekly"] = False, True
        rec["resume_at"] = when or now + 3600                       # 풀리는 시각을 안 알려 주면 1시간 뒤(횟수는 센다 — 끝없이 되풀이하지 않게)
        rec["launched_at"] = 0
        save(p, rec)
        log("또 한도 — %s 로 미룸%s (세션 %s)" % (time.strftime("%m-%d %H:%M", time.localtime(rec["resume_at"])), " · 주간 한도라 자동으로 안 이음" if rec.get("weekly") else "", sid[:8]))
        return 3
    if got > 0:
        rec["done_at"] = time.time(); rec["bytes"] = got
        save(p + ".done", rec)
        try: os.unlink(p)
        except Exception: pass
        log("✅ 이어받아 끝냄 세션=%s → %s (%dB)" % (sid[:8], out, got))
        return 0
    log("❌ 한도는 아닌데 결과가 비었다 세션=%s · 출력끝: %s" % (sid[:8], txt[-200:].replace("\n", " ")))
    rec["resume_at"] = time.time() + 1800
    save(p, rec)
    return 4

if __name__ == "__main__":
    sys.exit(main())
