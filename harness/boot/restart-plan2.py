#!/usr/bin/env python3
"""전 셀 재시작 계획. /099 절차를 그대로 구현한다(내 트랜스크립트 제외·꼬리만 grep·이중신호 폴백)."""
import subprocess, os, re, json, time
TM="/opt/homebrew/bin/tmux"; HOME=os.path.expanduser("~")
ME_SID=os.environ.get("ME_SID") or os.environ.get("CLAUDE_CODE_SESSION_ID","")
SELF=int(os.environ.get("SELF_WIN","2"))
SOCKN=os.environ.get("KKC_TMUX_SOCK") or "claude-web"      # 시험이 격리 소켓으로 돌릴 수 있게(평소엔 안 준다)
def tm(*a): return subprocess.run([TM,"-L",SOCKN,*a],capture_output=True,text=True,timeout=15).stdout
def cap(w,s=None,e=False): return tm(*(["capture-pane","-p"]+(["-e"] if e else [])+(["-S",str(s)] if s else [])+["-t","claude:"+w]))
_CSI=re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")
def plain(c): return _CSI.sub("",c)
def busy(c): return ("esc to interrupt" in c) or ("Claude's current work" in c)
def typed(raw):
    ""
    cells=[]; dim=inv=False; i=0
    while i<len(raw):
        m=_CSI.match(raw,i)
        if m:
            if m.group(2)=="m":
                ps=m.group(1).split(";") if m.group(1) else ["0"]; k=0
                while k<len(ps):
                    p=ps[k] or "0"
                    if p in ("38","48","58") and k+1<len(ps): k+=3 if ps[k+1]=="5" else (5 if ps[k+1]=="2" else 1); continue      # 색 지정 뒤 숫자 — 그 안의 2 · 7 을 옅음 · 반전으로 읽지 않게
                    if p=="0": dim=inv=False
                    elif p=="2": dim=True
                    elif p=="22": dim=False
                    elif p=="7": inv=True
                    elif p=="27": inv=False
                    k+=1
            i=m.end(); continue
        if raw[i]!="\x1b": cells.append((raw[i],dim,inv))
        i+=1
    return "".join(ch for j,(ch,d,v) in enumerate(cells) if not d and not (v and j+1<len(cells) and cells[j+1][1]))
def inbox(c):
    ""
    L=c.splitlines(); r=[i for i,l in enumerate(L) if plain(l).strip().count("─")>=20]
    return "" if len(r)<2 else "\n".join(typed(l) for l in L[r[-2]+1:r[-1]]).strip().lstrip("❯").strip()
def pdir(cwd):
    k=re.sub(r"[^A-Za-z0-9]","-",cwd.lstrip("/")); return os.path.join(HOME,".claude","projects","-"+k if k else "-")
def _own(line,s):
    ""
    try: o=json.loads(line)
    except Exception: return False
    c=(o.get("message") or {}).get("content")
    if o.get("type")=="user" and isinstance(c,str): return s in c
    if o.get("type") not in ("assistant","user") or not isinstance(c,list): return False
    return any(isinstance(b,dict) and b.get("type")=="text" and s in (b.get("text") or "") for b in c)
def tailhas(f,s):
    p=subprocess.Popen(["tail","-c","20000000",f],stdout=subprocess.PIPE)
    g=subprocess.Popen(["grep","-a","-F","--",s],stdin=p.stdout,stdout=subprocess.PIPE); p.stdout.close()
    ok=False
    for ln in g.stdout:
        if _own(ln.decode("utf-8","replace"),s): ok=True; break
    g.stdout.close(); g.wait(); p.wait()
    return ok
_TCACHE={}
def title_ok(f,name):
    ""
    k=(f,name)
    if k in _TCACHE: return _TCACHE[k]
    p=subprocess.Popen(["tail","-c","20000000",f],stdout=subprocess.PIPE)
    r=subprocess.run(["grep","-a","-o","-E",'"type":"custom-title","customTitle":"[^"]*"'],stdin=p.stdout,capture_output=True); p.stdout.close(); p.wait()
    mine=other=0
    def _is(t,nm): return t==nm or t.startswith(nm+"-")
    for l in r.stdout.decode("utf-8","replace").splitlines():
        t=l.split('"customTitle":"',1)[-1][:-1]
        if _is(t,name): mine+=1
        elif any(_is(t,o) for o in NAMES if o!=name): other+=1
    _TCACHE[k]=(mine>=other)
    return _TCACHE[k]
# 화면에만 있고 트랜스크립트엔 없는 것들 — 이걸 후보로 쓰면 영영 못 맞춘다.
_UI = re.compile(r"^(Read|Wrote|Listed|Referenced file|Skills restored|Update installed"
                 r"|Bash\(|Search\(|Grep\(|Glob\(|Edit\(|Write\(|Task\(|Todo)")
_BRIEF = ("갱신을 미루면","완료로 보이는","톤·형식은","추측으로 이어가지","이어가기 전 확인",
          "작업 디렉토리:","브리핑 끝","훅이 파일에서 직접")
def prof(pp):
    pids=[pp]
    for c in subprocess.run(["pgrep","-P",pp],capture_output=True,text=True).stdout.split():
        pids.append(c); pids+=subprocess.run(["pgrep","-P",c],capture_output=True,text=True).stdout.split()
    for p in pids:
        e=subprocess.run(["ps","eww","-o","command=","-p",p],capture_output=True,text=True).stdout
        m=re.search(r"CLAUDE_CONFIG_DIR=(\S+)",e)
        if m: return os.path.basename(m.group(1))
    return ""
def psid(pp):
    for p in [pp]+subprocess.run(["pgrep","-P",pp],capture_output=True,text=True).stdout.split():
        a=subprocess.run(["ps","-ww","-o","args=","-p",p],capture_output=True,text=True).stdout
        m=re.search(r"--resume ([0-9a-f-]{36})",a)
        if m: return m.group(1)
    return ""
pins={}
try:
    for l in open(HOME+"/.kkc-code/cc-profiles/cc-cell-profiles.map",encoding="utf-8"):
        f=l.rstrip("\n").split("\t")
        if len(f)>=2: pins[f[0]]=f[1]
except FileNotFoundError: pass      # 핀이 하나도 없는 기계(맵 파일 없음) — 예전엔 여기서 죽어 계획이 통째로 안 나왔다
rows=[]
WL=tm("list-windows","-t","claude","-F","#{window_id}|#{window_index}|#{window_name}|#{pane_pid}|#{pane_current_path}").splitlines()
NAMES=set(pins)      # 셀 이름 전부(title_ok 의 「다른 셀 이름」) — 지금 창 이름 + 셀 핀 표
for _l in WL:
    try: NAMES.add(_l.split("|",2)[2].rsplit("|",2)[0])
    except IndexError: pass
for l in WL:
    try:
        wid,w,_rest=l.split("|",2); name,pp,cwd=_rest.rsplit("|",2)      # 이름에 「|」가 있어도 양 끝에서 자른다
    except ValueError: continue
    c=cap(w,e=True)
    if busy(plain(c)): rows.append([w,name,"작업중(제외)",None]); continue
    d=pdir(cwd)
    pool=[os.path.join(d,x) for x in (os.listdir(d) if os.path.isdir(d) else []) if x.endswith(".jsonl")]
    pool=[f for f in pool if os.path.basename(f)[:-6]!=ME_SID]      # ★내 트랜스크립트 제외
    _cut=time.time()-7*86400
    pool=[f for f in pool if os.path.getmtime(f)>_cut] or pool
    ss=[]; in_tool=False
    for ln in cap(w,-600).splitlines():
        st=ln.strip()
        if st.startswith("⎿"): in_tool=True; continue
        if st[:1] in ("⏺","❯","✻"): in_tool=False
        if in_tool: continue
        t=st.lstrip("⏺✻·-•>★☀️⚠️⧉ ").strip()
        if len(t)<35 or t.startswith("❯") or any(ch in t for ch in "─│⏵▰▱"): continue
        if _UI.search(t) or any(k in t for k in _BRIEF): continue
        ss.append(t[:58])
    sid=None; how=""
    ps_probe=psid(pp)
    for t in ss[::-1][:14]:
        h=[f for f in pool if tailhas(f,t)]
        h=[f for f in h if title_ok(f,name)]
        if len(h)==1: sid=os.path.basename(h[0])[:-6]; how="내용매칭"; break
        if len(h)>1 and ps_probe and any(os.path.basename(f)[:-6]==ps_probe for f in h):
            sid=ps_probe; how="내용매칭+ps교차"; break
    if not sid:   # 폴백: ps args + 최근 30분 기록된 유일 파일 일치
        ps_=psid(pp); now=time.time()
        live=[f for f in pool if now-os.path.getmtime(f)<3600]
        if ps_ and len(live)==1 and os.path.basename(live[0])[:-6]==ps_: sid=ps_; how="이중신호"
        elif ps_ and any(os.path.basename(f)[:-6]==ps_ for f in pool) and not live: sid=ps_; how="ps+단독"
    if not sid: rows.append([w,name,"sid불명(제외)",None]); continue
    p2=prof(pp); pin=pins.get(name,"")
    if pin and p2!=pin: rows.append([w,name,"계정불일치(제외) %s≠%s"%(p2,pin),None]); continue
    tag="본인(마지막)" if int(w)==SELF else "발사대상"
    rows.append([w,name,"%s[%s]"%(tag,how),[sid,cwd,inbox(c),wid]])
# ★FIRE_OUT: 야간 무인 잡이 대화형 fire-plan2.json을 덮지 않도록 출력 경로를 바꿀 수 있게 한다.
OUT=os.environ.get("FIRE_OUT") or (HOME+"/.kkc-code/fire-plan2.json")
json.dump(rows,open(OUT,"w"),ensure_ascii=False)
for w,n,s,d in rows: print("  창%-3s %-12s %-22s %s"%(w,n[:12],s,("sid="+d[0]) if d else ""))
