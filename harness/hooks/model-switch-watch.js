#!/usr/bin/env node

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn, execFileSync } = require("child_process");
try { require(path.join(__dirname, 'cell-pane-env.js'))(); } catch (e) {}

const HOME = os.homedir();
const LOG = path.join(HOME, "Library/Logs/kkc-code/model-switch.log");
const OFF = path.join(HOME, ".kkc-code/model-restore-off");
const MARKD = path.join(HOME, ".claude/work-status");
const COOLDOWN_S = 600;

function done() { process.exit(0); }                 // ★항상 0 — 훅 실패가 세션을 막으면 안 된다
if (!process.env.WEBTERM_NOTIFY || /^sdk-/.test(process.env.CLAUDE_CODE_ENTRYPOINT || "")) done();
// 훅이 띄운 분리 실행자로 다시 불린 것인가(--type-model). 그때는 stdin 을 읽지 않고 4초 끊기도 걸지 않는다
const TYPER = process.argv[2] === "--type-model";
// stdin 이 안 닫히는 경우 대비
if (!TYPER) setTimeout(done, 4000).unref?.();

function log(rec) {
  try { fs.mkdirSync(path.dirname(LOG), { recursive: true }); fs.appendFileSync(LOG, JSON.stringify(rec) + "\n"); } catch (_) {}
}

// 강등 판정 — 표기는 바이너리 실측(claude-opus-4-8, claude-opus-4-8[1m], claude-opus-5, claude-fable-5-1 …)
function is5(m) { return /^claude-(fable|opus|mythos|sonnet)-5\b/.test(m || ""); }
function isOpus4(m) { return /^claude-opus-4-\d/.test(m || ""); }
// from_model → /model 인자. 모르는 이름이면 복구하지 않는다(엉뚱한 모델을 타이핑하지 않게).
function shortName(m) {
  if (/^claude-fable-5/.test(m)) return "fable";
  if (/^claude-opus-5/.test(m)) return "opus";
  if (/^claude-sonnet-5/.test(m)) return "sonnet";
  return "";
}

const FABLE_TRIES = 2;     // 원래 모델(대개 fable)로 되돌리는 횟수
const ESCALATE_TO = "opus";// 그 뒤로는 최신 opus 로 올린다
const MIN_GAP_S   = 90;    // 연속 행동 최소 간격 — 몇 초 사이에 몇 번씩 치는 폭주만 막는다
const HARD_CAP    = 10;    // 하루 총 행동 상한(세션별). 그래도 안 되면 사람이 봐야 하는 상황이다
function _dayKey() { const d = new Date(Date.now() + 9 * 3600e3); return d.toISOString().slice(0, 10); }  // KST 날짜
//   반환: "restore"(원래 모델로) | "escalate"(최신 opus 로) | "toosoon" | "hardcap" | "cooldown"
function restoreDecision(sid) {
  try {
    fs.mkdirSync(MARKD, { recursive: true });
    const k = (sid || "nosid").slice(0, 8);
    const rf = path.join(MARKD, `.model-restore-${k}`);        // 마지막 행동 시각
    const cf = path.join(MARKD, `.model-restore-count-${k}`);   // "YYYY-MM-DD N" (KST 날짜별 행동 횟수)
    const now = Date.now() / 1000;

    let day = _dayKey(), cnt = 0;
    try {
      const parts = fs.readFileSync(cf, "utf8").trim().split(/\s+/);
      if (parts[0] === day) cnt = parseInt(parts[1], 10) || 0;
    } catch (_) {}
    if (cnt >= HARD_CAP) return "hardcap";

    let last = 0; try { last = parseFloat(fs.readFileSync(rf, "utf8")); } catch (_) {}
    if (last && now - last < MIN_GAP_S) return "toosoon";

    fs.writeFileSync(rf, String(now));
    try { fs.writeFileSync(cf, `${day} ${cnt + 1}`); } catch (_) {}
    return cnt < FABLE_TRIES ? "restore" : "escalate";
  } catch (_) { return "cooldown"; }
}
const SELF_S = 120;        // 복구 시각으로부터 이 안에 온 command 전환은 훅 자신이 친 /model 이다
function rearm(sid) {  // 사용자가 직접 5계열로 되돌리면 백오프·복구시각 둘 다 리셋 → 다음 강등은 새 1회 복구를 받는다
  const k = (sid || "nosid").slice(0, 8);
  try {
    const last = parseFloat(fs.readFileSync(path.join(MARKD, `.model-restore-${k}`), "utf8"));
    if (last && (Date.now() / 1000) - last < SELF_S) return "self";
  } catch (_) {}
  for (const n of [`.model-restore-backoff-${k}`, `.model-restore-${k}`]) {
    try { fs.unlinkSync(path.join(MARKD, n)); } catch (_) {}
  }
  return "rearmed";
}

const TMUX_BIN = "/opt/homebrew/bin/tmux";
// 입력줄이 비기를 · 친 뒤 바뀌기를 기다리는 한도(초)
const WAIT_S = 600;
const markFile = (n, sid) => path.join(MARKD, "." + n + "-" + (sid || "nosid").slice(0, 8));
function restore(short, why, sid) {
  const pane = process.env.TMUX_PANE, sock = (process.env.TMUX || "").split(",")[0];
  if (!pane || !sock) return "no-pane";
  const o = { pane, sock, short, sid, note: String(why || ""), token: process.pid + "-" + Date.now(), t0: Date.now() };
  try {
    // 앞서 기다리던 실행자가 있으면 이 표식을 보고 물러난다(둘이 같은 입력줄에 치지 않게)
    fs.writeFileSync(markFile("model-restore-run", sid), o.token);
    const c = spawn(process.execPath, [__filename, "--type-model", JSON.stringify(o)], { detached: true, stdio: "ignore" });
    c.on("error", () => {}); c.unref(); return "spawned";
  } catch (_) { return "spawn-failed"; }
}

// 입력줄 한 줄에서 **친 글**만: 옅은 추천 문구 · 안내문은 뺀다(그 첫 글자는 커서 자리라 반전으로 그려진다). 서버 wt_say.py 의 _ib_nodim 과 같은 판정.
function typedOnly(raw) {
  const cells = []; let dim = false, inv = false;
  for (let i = 0; i < raw.length;) {
    const m = raw[i] === "\x1b" && /^\x1b\[([0-9;?]*)([A-Za-z])/.exec(raw.slice(i, i + 40));
    if (m) {
      const ps = m[2] === "m" ? (m[1] || "0").split(";") : [];
      for (let k = 0; k < ps.length; k++) {
        const p = ps[k] || "0";
        // 색 지정 뒤의 숫자(5;n · 2;r;g;b)는 건너뛴다. 그 안의 2 · 7 을 옅음 · 반전으로 읽지 않게
        if (p === "38" || p === "48" || p === "58") { k += ps[k + 1] === "5" ? 2 : ps[k + 1] === "2" ? 4 : 0; continue; }
        if (p === "0") dim = inv = false; else if (p === "2") dim = true; else if (p === "22") dim = false;
        else if (p === "7") inv = true; else if (p === "27") inv = false;
      }
      i += m[0].length; continue;
    }
    if (raw[i] !== "\x1b") cells.push([raw[i], dim, inv]);
    i++;
  }
  return cells.filter((c, j) => !c[1] && !(c[2] && cells[j + 1] && cells[j + 1][1])).map((c) => c[0]).join("");
}
// 화면(capture-pane -e) → 입력줄에 친 글("" = 비었음) · null = 입력줄이 안 보인다(선택창 · 확인창 · 셸 모드). 서버 _ib_scan 과 같은 모양:
//   가로줄(제목이 끼기도 한다) · 머리 「❯」 · 가로줄 · 상태줄 몇 줄.
function inputBox(scr) {
  const raw = String(scr || "").split("\n"), vis = raw.map((l) => l.replace(/\x1b\[[0-9;?]*[A-Za-z]/g, ""));
  let le = vis.length - 1; while (le >= 0 && !vis[le].trim()) le--;
  let bot = -1;
  for (let i = le; i >= 0 && le - i <= 14; i--) if (/^─{6,}$/.test(vis[i].trim())) { bot = i; break; }
  if (bot < 0) return null;
  let top = -1;
  for (let i = bot - 1; i > bot - 80 && i >= 0; i--)
    if (/^\s*─{3,}/.test(vis[i]) || (/\s─+\s*$/.test(vis[i]) && /^\s*[❯!]/.test(vis[i + 1]))) { top = i; break; }
  if (top < 0 || top + 1 >= bot || !/^\s*❯/.test(vis[top + 1])) return null;
  const out = [];
  for (let i = top + 1; i < bot; i++) { const t = typedOnly(raw[i]); out.push(i === top + 1 ? t.replace(/^[^❯]*❯/, "") : t); }
  return out.join(" ").replace(/\s+/g, " ").trim();
}
// 그 세션이 since(ms) 뒤에 사람 손(또는 우리가 친 /model)으로 바뀌었나 → 새 모델 이름 · 아니면 "". 이 훅이 적는 기록의 끝만 읽는다.
function switchedAfter(sid, since) {
  if (!sid) return "";
  try {
    const fd = fs.openSync(LOG, "r"), size = fs.fstatSync(fd).size, len = Math.min(size, 262144), b = Buffer.alloc(len);
    fs.readSync(fd, b, 0, len, size - len); fs.closeSync(fd);
    for (const l of b.toString("utf8").split("\n").reverse()) {
      let r; try { r = JSON.parse(l); } catch (_) { continue; }
      if (Date.parse(r.ts) <= since) return "";
      if (r.event === "PostModelSwitch" && r.session === sid && (r.source === "command" || r.source === "picker")) return r.to_model || "?";
    }
  } catch (_) {}
  return "";
}
async function typeModel(o) {
  const step = o.step || 1000, cmd = "/model " + o.short, run = markFile("model-restore-run", o.sid);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const tm = (...a) => { try { return execFileSync(TMUX_BIN, ["-S", o.sock, ...a], { timeout: 4000, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }); } catch (_) { return null; } };
  const cap = () => tm("capture-pane", "-p", "-e", "-t", o.pane);
  const quiet = fs.existsSync(path.join(HOME, ".kkc-code/model-switch-quiet"));
  const flash = (note) => { if (!quiet) tm("display-message", "-t", o.pane, "-d", "6000", String(note).replace(/#/g, "##")); };
  const fin = (what) => {
    const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60e3).toISOString().slice(0, 19);
    try { fs.appendFileSync(LOG + ".restore", d + " " + what + " " + cmd + " pane=" + o.pane + " waited=" + Math.round((Date.now() - o.t0) / 1000) + "s\n"); } catch (_) {}
    try { if (fs.readFileSync(run, "utf8") === o.token) fs.unlinkSync(run); } catch (_) {}
  };
  const touch = () => { try { fs.writeFileSync(markFile("model-restore", o.sid), String(Date.now() / 1000)); } catch (_) {} };
  const mine = () => { try { return fs.readFileSync(run, "utf8") === o.token; } catch (_) { return false; } };
  const picking = (scr) => /Enter to (select|confirm)|Esc to cancel|to navigate/i.test(String(scr).replace(/\s+$/, "").split("\n").slice(-8).join("\n"));

  flash("⚠️ 안전장치 강등 — " + o.note + " · " + cmd + " 로 올립니다");
  const until = Date.now() + (o.wait || WAIT_S) * 1000;
  let typedAt = 0, ready = 0, lost = 0, told = false;
  while (!typedAt) {
    if (Date.now() > until) return fin("gave up (입력줄이 비지 않음)");
    if (!mine()) return fin("stopped (뒤에 온 복구가 맡음)");
    if (switchedAfter(o.sid, o.t0)) return fin("stopped (그사이 직접 바꿈)");
    const scr = cap();
    if (scr === null) { if (++lost >= 5) return fin("gave up (판이 없음)"); await sleep(step); continue; }
    lost = 0;
    const box = inputBox(scr);
    if (box !== "" || picking(scr)) {
      ready = 0;
      if (box && !told) { told = true; flash("쓰시던 글이 있어 기다립니다 · 보내거나 지우시면 " + cmd + " 로 되돌립니다"); }
      await sleep(step); continue;
    }
    if (++ready < 2) { await sleep(Math.min(step, 300)); continue; }
    // 스크롤해 둔 창이면 키를 copy-mode 가 먹는다(send-keys 는 rc 0)
    const mode = (tm("display-message", "-p", "-t", o.pane, "#{pane_in_mode}") || "").trim();
    if (mode && mode !== "0") { tm("send-keys", "-X", "-t", o.pane, "cancel"); await sleep(100); }
    touch();
    tm("send-keys", "-t", o.pane, "-l", "--", cmd);
    // 바쁜 기계에서는 화면이 늦게 그려진다. 3초까지 본다. 끝내 비어 보이면 다시 치지 않고 Enter 만 넣는다(빈 입력의 Enter 는 아무 일도 안 한다)
    let now = "";
    for (let i = 0; i < 10 && now === ""; i++) { await sleep(300); now = inputBox(cap()); }
    if ((now && now !== cmd) || (now === null && picking(cap()))) { ready = 0; await sleep(step); continue; }
    tm("send-keys", "-t", o.pane, "Enter");
    typedAt = Date.now();
  }
  const last = typedAt + (o.wait || WAIT_S) * 1000;
  let dialog = "none", hits = 0;
  while (Date.now() < last) {
    const to = switchedAfter(o.sid, typedAt - 1);
    if (to) return fin("restored (now=" + to + " dialog=" + dialog + ")");
    if (!mine()) return fin("stopped (뒤에 온 복구가 맡음)");
    const scr = cap(), txt = String(scr || "").replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "");
    if (hits < 3 && scr && /Switch model\?/.test(txt) && /^\s*❯\s*\d+\.\s*Yes, switch/m.test(txt) && inputBox(scr) === null) {
      touch(); tm("send-keys", "-t", o.pane, "Enter"); hits++; dialog = "confirmed";
    }
    await sleep(Date.now() - typedAt > 30000 ? step * 2 : step);
  }
  fin("unconfirmed (바뀐 기록 없음 dialog=" + dialog + ")");
}

let buf = "";
if (TYPER) {
  let o = null; try { o = JSON.parse(process.argv[3]); } catch (_) {}
  if (o && o.pane && o.sock && o.short) typeModel(o).catch((e) => log({ ts: new Date().toISOString(), event: "typer-error", err: String(e && e.stack || e) })).then(done); else done();
} else {
process.stdin.setEncoding("utf8");
process.stdin.on("data", (d) => { buf += d; if (buf.length > 200000) buf = buf.slice(0, 200000); });
process.stdin.on("error", done);
process.stdin.on("end", () => {
 try {
  let p = null;
  try { p = JSON.parse(buf); } catch (_) {}
  const ev = (p && p.hook_event_name) || process.env.CLAUDE_HOOK_EVENT || "?";
  const from = (p && p.from_model) || "", to = (p && p.to_model) || "", src = (p && p.source) || "", sid = (p && p.session_id) || "";
  const rec = { ts: new Date().toISOString(), event: ev, session: sid, from_model: from || null, to_model: to || null,
                source: src || null, cwd: process.cwd(), pane: process.env.TMUX_PANE || null, action: "log", raw: p || buf.slice(0, 8000) };

  // 사용자가 시킨 전환 — /model 이름(command) · 선택창(picker). 그 밖(auto 등)은 강등 후보.
  const byUser = src === "command" || src === "picker";
  // ①은 항상. ②③④는 Post + 비사용자 전환에서만.
  // 사용자가 직접 5계열로 되돌리면(=수동 개입) 그 셀 백오프를 해제해 다시 감시 대상으로.
  if (ev === "PostModelSwitch" && byUser && is5(to)) rec.rearm = rearm(sid);

  if (ev === "PostModelSwitch" && src && !byUser) {
    const downgrade = is5(from) && isOpus4(to);
    const short = shortName(from);
    let action = "alert", tgt = short;
    if (downgrade && short && !fs.existsSync(OFF)) {
      const d = restoreDecision(sid);
      // restore=원래 모델로 되돌린다 · escalate=최신 opus 로 올린다 · toosoon/hardcap/cooldown=이번엔 안 건드림
      const why = `${from} → ${to}`;
      if (d === "restore")       { tgt = short;        action = restore(tgt, why, sid); }
      else if (d === "escalate") { tgt = ESCALATE_TO;  action = restore(tgt, why + " · fable 복구 2회 실패", sid); rec.escalated = true; }
      else action = d;
    } else if (downgrade && fs.existsSync(OFF)) action = "alert(restore-off)";
    rec.action = action;
    process.stdout.write(`[model-switch-watch] 모델이 ${src} 로 ${from} → ${to} 자동 전환됐다(안전장치 강등). `
      + (action === "spawned"
          ? (rec.escalated
              ? `원래 모델 복구가 두 번 다 안 붙어서 **최신 ${ESCALATE_TO} 로 올렸다** — 4.8 에 방치하지 않는 정책이다. 사용자에게 "fable 복구가 안 먹어 opus 최신으로 올렸다"고 알리고, 강등이 반복되면 **지금 문맥에 안전장치를 건드리는 표현이 남아 있는 것**이니 /compact 를 권할 것.`
              : `/model ${tgt} 자동 복구를 맡겼다(입력줄에 쓰던 글이 있으면 그 글을 보내거나 지운 뒤에 친다 · 10분까지) — 사용자에게 강등·복구를 알릴 것.`)
          : action === "hardcap"
              ? `오늘 이 셀의 자동 조치 상한(${HARD_CAP}회)을 다 썼다 — 더는 건드리지 않는다. 사용자에게 "강등이 계속되니 문맥을 비우거나(/compact) 작업 내용을 바꿔야 한다"고 알릴 것.`
          : action === "toosoon"
              ? `직전 조치와 너무 가까워 이번엔 건드리지 않았다(${MIN_GAP_S}초 간격 보호).`
              : `자동 조치를 하지 않았다(${action}) — 사용자에게 알리고 /model 로 되돌릴지 물을 것.`) + "\n");
  }
  log(rec);
 } catch (e) {
  // 훅 내부 버그: 사용자 화면이 아니라 로그로만. 다음 개선의 근거가 된다.
  try { log({ ts: new Date().toISOString(), event: "hook-error", err: String(e && e.stack || e), raw: buf.slice(0, 2000) }); } catch (_) {}
 }
 done();
});
}
