#!/usr/bin/env python3
"""limit-sampler.py: 계정별 사용 한도(5시간 · 주간 · 모델별)를 시간순으로 모은다.
사용
  python3 limit-sampler.py            # 한 번 모으기(launchd 가 정해진 간격으로 부른다)
  python3 limit-sampler.py --status   # 지금 상태를 표로
  python3 limit-sampler.py --rate     # 모은 표본으로 소모율 · 예상 소진 시각
"""
import json, os, sys, time, datetime, io, subprocess

HOME = os.path.expanduser("~")
BASE = os.path.join(HOME, ".kkc-code", "cc-profiles")
WSDIR = os.path.join(HOME, ".claude", "work-status")
OUT = os.path.join(WSDIR, ".limit-samples.jsonl")
STATE = os.path.join(WSDIR, ".limit-samples.state.json")
HEARTBEAT_S = 1800          # 변화가 없어도 이 주기로는 한 줄 남긴다
ROTATE_BYTES = 20 * 1024 * 1024
KST = datetime.timezone(datetime.timedelta(hours=9))


def _rz(s):
    """리셋 시각을 분 단위로 줄인다. 마이크로초·오프셋이 한 줄의 절반을 먹는데
    소모율 분석에 그 정밀도는 쓸모가 없다(하루 0.9MB → 0.6MB)."""
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(
            datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    except Exception:
        return str(s)[:16]


def profiles():
    """계정이 붙어 있는 프로필만. `active` 파일·계정 없는 디렉토리는 제외한다."""
    out = []
    try:
        for n in sorted(os.listdir(BASE)):
            p = os.path.join(BASE, n)
            if not os.path.isdir(p):
                continue
            f = os.path.join(p, ".claude.json")
            if not os.path.exists(f):
                continue
            out.append((n, f))
    except Exception:
        pass
    return out


def read_profile(name, path):
    """한 프로필의 한도 스냅샷. 못 읽으면 None(그 프로필만 건너뛴다)."""
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:
        return None
    oa = d.get("oauthAccount") or {}
    cu = d.get("cachedUsageUtilization") or {}
    u = cu.get("utilization") or {}
    lims = []
    for L in (u.get("limits") or []):
        if not isinstance(L, dict):
            continue
        kind = L.get("kind") or "?"
        sc = L.get("scope") or {}
        m = (sc.get("model") or {}) if isinstance(sc, dict) else {}
        nm = m.get("display_name")
        if nm:
            kind = kind + ":" + nm
        lims.append([kind, L.get("percent"), L.get("severity"),
                     1 if L.get("is_active") else 0, _rz(L.get("resets_at"))])
    if not lims:
        # limits[] 가 없는 옛 형식이면 평평한 필드로라도 남긴다
        for k, tag in (("five_hour", "session"), ("seven_day", "weekly_all")):
            b = u.get(k) or {}
            if b.get("utilization") is not None:
                lims.append([tag + "~flat", b.get("utilization"), None, 0, b.get("resets_at")])
    if not lims:
        return None
    snap = {
        "p": name,
        "tier": oa.get("organizationRateLimitTier") or oa.get("userRateLimitTier") or oa.get("seatTier"),
        "uuid": (oa.get("accountUuid") or "")[:8],
        "f": cu.get("fetchedAtMs") or 0,
        "L": lims,
    }
    # extra_usage 는 통째로 적으면 한 줄의 절반을 먹는데(대부분 상수) 정작 쓸 값은 하나다.
    # 켜져 있을 때만 사용률 숫자로 남긴다.
    xu = u.get("extra_usage")
    if isinstance(xu, dict) and xu.get("is_enabled"):
        snap["x"] = xu.get("utilization")
    return snap


def load_state():
    try:
        return json.load(open(STATE, encoding="utf-8"))
    except Exception:
        return {}


def save_state(s):
    try:
        os.makedirs(WSDIR, exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh: fh.write(json.dumps(s, ensure_ascii=False))
        os.replace(tmp, STATE)
    except Exception:
        pass


def rotate_if_big():
    try:
        if os.path.getsize(OUT) > ROTATE_BYTES:
            os.replace(OUT, OUT + ".1")
    except Exception:
        pass


def collect():
    now = int(time.time())
    st = load_state()
    rows = []
    for name, path in profiles():
        snap = read_profile(name, path)
        if not snap:
            continue
        # 중복 억제 키: 서버 관측시각 + 한도값 전체. 둘 다 같으면 같은 관측이다.
        key = "%s|%s" % (snap["f"], json.dumps(snap["L"], ensure_ascii=False, sort_keys=True))
        prev = st.get(name) or {}
        changed = prev.get("key") != key
        stale = (now - int(prev.get("ts") or 0)) >= HEARTBEAT_S
        if not (changed or stale):
            continue
        snap["t"] = now
        if not changed:
            snap["hb"] = 1          # 하트비트(값 변화 없음) — 기울기 계산에서 제외하기 쉽게
        rows.append(snap)
        st[name] = {"key": key, "ts": now}
    if rows:
        rotate_if_big()
        try:
            os.makedirs(WSDIR, exist_ok=True)
            with open(OUT, "a", encoding="utf-8") as fh:
                for r in rows:
                    fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
        except Exception:
            return 0
        save_state(st)
    return len(rows)


def kst(s):
    if not s:
        return "-"
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(KST).strftime("%m-%d %H:%M")
    except Exception:
        return "?"


def cmd_status():
    now = time.time() * 1000
    print("%-11s %-24s %-9s %s" % ("프로필", "요금제", "관측나이", "한도"))
    for name, path in profiles():
        s = read_profile(name, path)
        if not s:
            print("  %-11s (한도정보 없음)" % name)
            continue
        age = int((now - (s["f"] or 0)) / 1000)
        tier = (s["tier"] or "?").replace("default_claude_", "").replace("default_", "")
        print("%-11s %-24s %6ds   %s" % (name, tier, age,
              "  ".join("%s%s %s%% %s→%s" % ("●" if L[3] else "·", L[0], L[1], L[2], kst(L[4])) for L in s["L"])))


def cmd_rate():
    """모은 표본으로 계정별 소모율(%/시간)과 예상 소진시각.

    ★기울기는 fetchedAtMs 가 **서로 다른** 관측 사이에서만 잰다.
    ★percent 가 줄어든 구간은 리셋이므로 버린다(음수 소모율은 없다).
    """
    try:
        lines = open(OUT, encoding="utf-8").read().splitlines()
    except Exception:
        print("표본 파일이 아직 없습니다:", OUT)
        return
    by = {}
    for l in lines:
        try:
            o = json.loads(l)
        except Exception:
            continue
        for L in o.get("L") or []:
            k = (o.get("p"), L[0])
            by.setdefault(k, []).append((o.get("f") or 0, L[1], L[2], L[4], o.get("tier")))
    print("표본 %d줄 · 계정×한도 %d갈래\n" % (len(lines), len(by)))
    print("%-11s %-22s %6s %8s %10s  %s" % ("프로필", "한도", "현재%", "표본", "소모율/h", "예상 소진"))
    for (p, kind), pts in sorted(by.items()):
        seen = {}
        for f, pct, sev, rst, tier in pts:
            if f and pct is not None:
                seen[f] = pct                       # 같은 fetchedAtMs 는 같은 관측
        fs = sorted(seen)
        if len(fs) < 2:
            print("%-11s %-22s %5s%% %8d %10s  (표본 부족)" % (p, kind, pts[-1][1], len(fs), "-"))
            continue
        up = 0.0; hrs = 0.0
        for a, b in zip(fs, fs[1:]):
            d = seen[b] - seen[a]
            if d < 0:                               # 리셋 구간은 버린다
                continue
            up += d; hrs += (b - a) / 3600000.0
        rate = (up / hrs) if hrs > 0.05 else None
        cur = seen[fs[-1]]
        eta = "-"
        if rate and rate > 0.01 and cur is not None:
            h = (100 - cur) / rate
            eta = (datetime.datetime.now(KST) + datetime.timedelta(hours=h)).strftime("%m-%d %H:%M")
            eta += " (%.1fh)" % h
        print("%-11s %-22s %5s%% %8d %10s  %s" % (
            p, kind, cur, len(fs), ("%.2f%%" % rate) if rate else "-", eta))


_SR_OUT = os.path.join(WSDIR, ".switch-ready.json")
_SR_SOON_H = 24.0     # 주간 소진까지 이 시간 미만이면 '임박'
_SR_WATCH_H = 72.0    # 이 시간 미만이면 '주의'
TMUX = "/opt/homebrew/bin/tmux"


def _cells():
    """tmux 창 목록 → [(창번호, 셀이름)]. tmux 가 없거나 죽었으면 빈 목록(조용히)."""
    try:
        r = subprocess.run([TMUX, "-L", "claude-web", "list-windows", "-a",
                            "-F", "#{window_index}\t#{window_name}"],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0:
            return []
        out = []
        for l in (r.stdout or "").splitlines():
            p = l.split("\t")
            if p and p[0].isdigit():
                out.append((p[0], p[1] if len(p) > 1 else ""))
        return out
    except Exception:
        return []


def _cell_prof(name):
    """셀이 쓰는 프로필 — 고정맵 우선, 없으면 active. 백엔드(_fbsw_week_pct)와 같은 규칙."""
    try:
        mp = os.path.join(BASE, "cc-cell-profiles.map")
        if os.path.exists(mp):
            for l in io.open(mp, encoding="utf-8"):
                if not l.strip() or l.lstrip().startswith("#"):
                    continue
                pp = l.rstrip("\n").split("\t")
                if len(pp) >= 2 and pp[0].strip() == name:
                    return pp[1].strip()
    except Exception:
        pass
    try:
        return io.open(os.path.join(BASE, "active"), encoding="utf-8").read().strip()
    except Exception:
        return ""


def _layout_sid(win, name):
    """그 창의 sid — 재부팅 복원이 쓰는 layout.json 이 진실원이다(이름변경 내성 수정 반영본).
       못 찾으면 '' → 지금 전환을 눌러도 respawn 이 안 된다는 뜻이라 준비에서 경고한다."""
    for f in ("Library/Application Support/kkc-code/webterm-layout.json",
              "Library/Application Support/webterm/webterm-layout.json"):
        try:
            for w in json.load(io.open(os.path.join(HOME, f), encoding="utf-8")):
                if str(w.get("i")) == str(win) and str(w.get("n", "")) == str(name):
                    return w.get("sid") or ""
        except Exception:
            continue
    return ""


def _rates():
    """표본에서 (프로필, 한도종류) → %/시간. cmd_rate 와 같은 규칙(다른 관측 사이에서만, 리셋 구간 버림)."""
    by = {}
    try:
        for l in io.open(OUT, encoding="utf-8"):
            try:
                o = json.loads(l)
            except Exception:
                continue
            for L in o.get("L") or []:
                by.setdefault((o.get("p"), L[0]), {})[o.get("f") or 0] = L[1]
    except Exception:
        return {}
    rate = {}
    for k, seen in by.items():
        fs = sorted(x for x in seen if x)
        up = hrs = 0.0
        for a, b in zip(fs, fs[1:]):
            d = (seen[b] or 0) - (seen[a] or 0)
            if d < 0:
                continue            # 리셋
            up += d
            hrs += (b - a) / 3600000.0
        if hrs > 0.05:
            rate[k] = up / hrs
    return rate


def _snap_all():
    out = {}
    for name, path in profiles():
        s = read_profile(name, path)
        if s:
            out[name] = s
    return out


def _lim(snap, kind):
    for L in (snap.get("L") or []):
        if L[0] == kind:
            return {"pct": L[1], "severity": L[2], "active": bool(L[3]), "resets": L[4]}
    return None


def switch_ready():
    """셀별 '지금 바꿔야 하나 / 바꾸면 되나 / 어디로' 를 파일에 남긴다. 아무것도 바꾸지 않는다."""
    snaps = _snap_all()
    rate = _rates()
    now = time.time()

    # 대체 후보: 주간 여유가 많은 순. 같은 계정(uuid)은 리밋을 공유하므로 후보가 아니다.
    def cands(cur_prof):
        cur_uuid = (snaps.get(cur_prof) or {}).get("uuid")
        rows = []
        for n, sn in snaps.items():
            if n == cur_prof or (cur_uuid and sn.get("uuid") == cur_uuid):
                continue
            wa = _lim(sn, "weekly_all") or {}
            se = _lim(sn, "session") or {}
            r = rate.get((n, "weekly_all"))
            eta = ((100 - (wa.get("pct") or 0)) / r) if (r and r > 0.005) else None
            rows.append({"prof": n, "tier": (sn.get("tier") or "").replace("default_claude_", "").replace("default_", ""),
                         "weekly": wa.get("pct"), "session": se.get("pct"),
                         "weeklyRatePerH": round(r, 3) if r else None,
                         "weeklyEtaH": round(eta, 1) if eta else None})
        rows.sort(key=lambda x: (x["weekly"] if x["weekly"] is not None else 999,
                                 x["session"] if x["session"] is not None else 999))
        return rows[:4]

    cells = []
    for win, name in _cells():
        prof = _cell_prof(name)
        sn = snaps.get(prof)
        if not sn:
            continue
        wa = _lim(sn, "weekly_all") or {}
        r = rate.get((prof, "weekly_all"))
        eta = ((100 - (wa.get("pct") or 0)) / r) if (r and r > 0.005) else None
        sev = wa.get("severity")
        if sev == "critical" or (eta is not None and eta < _SR_SOON_H):
            urg = "soon"
        elif (wa.get("pct") or 0) >= 80 or (eta is not None and eta < _SR_WATCH_H):
            urg = "watch"
        else:
            urg = "ok"
        sid = _layout_sid(win, name)
        e = {"win": win, "cell": name, "prof": prof, "sid": sid[:8] if sid else "",
             "sidOk": bool(sid), "urgency": urg,
             "weekly": {"pct": wa.get("pct"), "severity": sev, "resets": wa.get("resets"),
                        "ratePerH": round(r, 3) if r else None,
                        "etaH": round(eta, 1) if eta else None}}
        if urg != "ok":
            e["candidates"] = cands(prof)
            if not sid:
                e["warn"] = ("sid 를 못 찾는다 — 지금 계정 전환을 눌러도 respawn 이 안 되고 "
                             "맵만 바뀐다(다음 재시작부터 적용). 셀을 한 번 재시작해 sid 를 확정할 것.")
        cells.append(e)

    doc = {"ts": int(now), "when": time.strftime("%F %T"),
           "note": "관측 전용 — 계정을 바꾸지 않는다. 바꾸는 것은 사람이 한다.",
           "soon": [c["cell"] for c in cells if c["urgency"] == "soon"],
           "watch": [c["cell"] for c in cells if c["urgency"] == "watch"],
           "cells": cells}
    try:
        tmp = _SR_OUT + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as fh: fh.write(json.dumps(doc, ensure_ascii=False, indent=1))
        os.replace(tmp, _SR_OUT)
    except Exception:
        pass
    return doc


def cmd_ready():
    d = switch_ready()
    print("전환 준비 — %s   (임박 %d · 주의 %d)" % (d["when"], len(d["soon"]), len(d["watch"])))
    print("%-12s %-11s %-7s %6s %9s %8s  %s" % ("셀", "계정", "긴급도", "주간%", "소모율/h", "소진까지", "sid"))
    for c in d["cells"]:
        w = c["weekly"]
        mark = {"soon": "🔴임박", "watch": "🟠주의", "ok": "  ok"}[c["urgency"]]
        print("%-12s %-11s %-7s %5s%% %8s %8s  %s" % (
            c["cell"][:12], c["prof"][:11], mark, w["pct"],
            (str(w["ratePerH"]) + "%") if w["ratePerH"] else "-",
            (str(w["etaH"]) + "h") if w["etaH"] else "-",
            (c["sid"] or "❌없음")))
        if c.get("warn"):
            print("      ⚠️ " + c["warn"])
        for k in (c.get("candidates") or [])[:3]:
            print("      → %-11s %-9s 주간 %s%% · 5h %s%%" % (k["prof"], k["tier"], k["weekly"], k["session"]))


_FC_OUT = os.path.join(WSDIR, ".limit-forecast.json")
_FC_EVERY = 600
_FC_WINDOW_H = 12.0
_FC_MIN_H = 1.0       # 한 시간 넘게 지켜본 계정만
_FC_TAIL = 4 * 1024 * 1024


def forecast(force=False, now=None):
    now = time.time() if now is None else now
    try:
        if not force and now - os.path.getmtime(_FC_OUT) < _FC_EVERY:
            return None
    except OSError:
        pass
    try:
        with open(OUT, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - _FC_TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    if n > _FC_TAIL:
        lines = lines[1:]                 # 잘린 첫 줄은 버린다
    cut = (now - _FC_WINDOW_H * 3600) * 1000
    by, last = {}, {}
    for l in lines:
        try:
            o = json.loads(l)
        except Exception:
            continue
        fms = o.get("f") or 0
        for L in o.get("L") or []:
            if not L or L[0] != "weekly_all" or L[1] is None:
                continue
            p = o.get("p")
            if fms >= cut:
                by.setdefault(p, {})[fms] = L[1]      # 같은 fetchedAtMs 는 같은 관측
            last[p] = (L[1], L[4] if len(L) > 4 else None)
    out = {}
    for p, (pct, rst) in last.items():
        seen = by.get(p) or {}
        fs = sorted(seen)
        up = hrs = 0.0
        for a, b in zip(fs, fs[1:]):
            d = seen[b] - seen[a]
            if d < 0:
                continue                  # 리셋
            up += d; hrs += (b - a) / 3600000.0
        if hrs < _FC_MIN_H:
            continue
        rate = up / hrs
        e = {"pct": pct, "rate": round(rate, 3), "rst": None}
        try:
            if rst:
                e["rst"] = int(datetime.datetime.strptime(str(rst), "%Y-%m-%dT%H:%MZ").replace(tzinfo=datetime.timezone.utc).timestamp())
        except Exception:
            pass
        if rate > 0.01 and pct < 100:
            e["eta"] = int(now + (100 - pct) / rate * 3600)
        out[p] = e
    try:
        tmp = _FC_OUT + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"ts": int(now), "p": out}, f)
        os.replace(tmp, _FC_OUT)
    except OSError:
        return None
    return out


if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else ""
    if a == "--status":
        cmd_status()
    elif a == "--rate":
        cmd_rate()
    elif a == "--ready":
        cmd_ready()
    else:
        n = collect()
        # ★생존 표식 — 행을 안 썼어도 남긴다.
        #   표본은 "값이 바뀔 때만" 쓰므로 파일이 안 자라는 게 정상이다. 그래서 표본 파일로는
        #   "수집기가 살아 있나"를 판정할 수 없다(2026-08 교훈: 백그라운드 생존은 pid 가 아니라
        #   산출물로 판정하되, 그 산출물이 조건부면 판정 자체가 안 된다).
        try:
            open(os.path.join(WSDIR, ".limit-sampler.alive"), "w").write("%d %d\n" % (int(time.time()), n))
        except Exception:
            pass
        try:
            forecast()                    # 📉 10분에 한 번 주간 한도 소진 예측을 파일로(허브 사용량 화면)
        except Exception:
            pass
        if a == "-v":
            print("wrote", n, "rows")
