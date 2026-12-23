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
setTimeout(done, 4000).unref?.();                    // stdin 이 안 닫히는 경우 대비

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

function restore(short, why) {
  const pane = process.env.TMUX_PANE, tmuxEnv = process.env.TMUX || "";
  const sock = tmuxEnv.split(",")[0];
  if (!pane || !sock) return "no-pane";
  const quiet = fs.existsSync(path.join(HOME, ".kkc-code/model-switch-quiet"));
  const note = String(why || "").replace(/["`$\\]/g, "");
  const flash = quiet ? "" :
    `/opt/homebrew/bin/tmux -S "${sock}" display-message -t "${pane}" -d 6000 "⚠️ 안전장치 강등 — ${String(note).replace(/#/g, "##")} · /model ${String(short).replace(/#/g, "##")} 로 올립니다" 2>/dev/null`;
  const sh = `
${flash}
for i in $(seq 1 60); do
  scr="$(/opt/homebrew/bin/tmux -S "${sock}" capture-pane -p -t "${pane}" 2>/dev/null)"
  # 선택창(질문 · 권한 · 한도)이 떠 있으면 치지 않는다 — 글자가 선택창으로 들어가 사람 대신 고른다
  if printf '%s\n' "$scr" | tail -8 | grep -qiE "Enter to (select|confirm)|Esc to cancel|to navigate"; then sleep 1; continue; fi
  if printf '%s\n' "$scr" | grep -qE "bypass permissions on|for agents"; then
    /opt/homebrew/bin/tmux -S "${sock}" send-keys -t "${pane}" "/model ${short}" 2>/dev/null; sleep 0.4
    /opt/homebrew/bin/tmux -S "${sock}" send-keys -t "${pane}" Enter 2>/dev/null
    # ★확인창 넘기기 (2026-09-02 실사고: 창12 가 여기서 멈췄다). 강등 직후엔 프롬프트 캐시가 따뜻하므로
    #   Claude Code 가 "Switch model? … 1. Yes, switch / 2. No, go back" 을 띄운다. 기본 선택이 1 이라
    #   Enter 한 번이면 확정. 사람이 있는 셀은 사람이 넘겼지만 무인 셀은 여기서 영원히 멈춘다.
    #   확인창이 안 뜨는 경우(캐시 없음)도 있으므로 최대 12초만 기다리고 없으면 그냥 끝낸다.
    conf="none"
    for j in $(seq 1 12); do
      sleep 1
      if /opt/homebrew/bin/tmux -S "${sock}" capture-pane -p -t "${pane}" 2>/dev/null | grep -q "Switch model?"; then
        /opt/homebrew/bin/tmux -S "${sock}" send-keys -t "${pane}" Enter 2>/dev/null; conf="confirmed"; break
      fi
    done
    echo "$(date '+%Y-%m-%dT%H:%M:%S') restored /model ${short} pane=${pane} dialog=\${conf}" >> "${LOG}.restore"
    exit 0
  fi
  sleep 1
done
echo "$(date '+%Y-%m-%dT%H:%M:%S') gave up (pane not ready 60s) pane=${pane}" >> "${LOG}.restore"`;
  try {
    const c = spawn("/bin/zsh", ["-c", sh], { detached: true, stdio: "ignore" });
    c.unref(); return "spawned";
  } catch (_) { return "spawn-failed"; }
}

let buf = "";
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
      if (d === "restore")       { tgt = short;        action = restore(tgt, why); }
      else if (d === "escalate") { tgt = ESCALATE_TO;  action = restore(tgt, why + " · fable 복구 2회 실패"); rec.escalated = true; }
      else action = d;
    } else if (downgrade && fs.existsSync(OFF)) action = "alert(restore-off)";
    rec.action = action;
    process.stdout.write(`[model-switch-watch] 모델이 ${src} 로 ${from} → ${to} 자동 전환됐다(안전장치 강등). `
      + (action === "spawned"
          ? (rec.escalated
              ? `원래 모델 복구가 두 번 다 안 붙어서 **최신 ${ESCALATE_TO} 로 올렸다** — 4.8 에 방치하지 않는 정책이다. 사용자에게 "fable 복구가 안 먹어 opus 최신으로 올렸다"고 알리고, 강등이 반복되면 **지금 문맥에 안전장치를 건드리는 표현이 남아 있는 것**이니 /compact 를 권할 것.`
              : `/model ${tgt} 자동 복구를 시도했다 — 사용자에게 강등·복구를 알릴 것.`)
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
