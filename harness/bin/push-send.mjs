import { readFileSync, writeFileSync, appendFileSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
const DIR = dirname(fileURLToPath(import.meta.url));
const SUBS = join(DIR, "secrets", "push-subs.json");
const LOG = join(DIR, "push-log.jsonl");
let payload = "";
for await (const c of process.stdin) payload += c;
let p = {};
try { p = JSON.parse(payload.trim() || "{}") || {}; } catch {}
if (!p.title) p.title = "Claude Code";
let MASKED = "none";
try {
  const { maskSensitive } = await import("./sensitive.mjs");
  for (const k of ["title", "body"]) if (typeof p[k] === "string") { const m = maskSensitive(p[k]); if (m !== p[k]) { p[k] = m; MASKED = "yes"; } else if (MASKED === "none") MASKED = "no"; }
} catch {}

const KINDS = new Set(["done", "ask", "alarm"]);
const TAGS = new Set(["qa-update-watch"]);
function kindOf(o) {
  const k = String(o.kind || "");
  if (k) return k;
  const t = String(o.title || "");   // kind 를 안 싣는 옛 훅 사본(배포 순서가 어긋나도 완료 알림은 산다)
  if (/^(✅ )?완료( —| ·)/.test(t)) return "done";
  if (/^(⏳ )?입력 필요( —| ·)/.test(t)) return "ask";
  return "";
}
function log(rec) {
  try {
    try {   // 256KB 를 넘으면 뒤 절반만 남긴다(쌓이는 것엔 회수 경로를 같이)
      if (statSync(LOG).size > 262144) {
        const s = readFileSync(LOG, "utf8"); const cut = s.indexOf("\n", s.length >> 1);
        writeFileSync(LOG, cut >= 0 ? s.slice(cut + 1) : "");
      }
    } catch {}
    appendFileSync(LOG, JSON.stringify(Object.assign({ ts: Date.now() }, rec)) + "\n");
  } catch {}
}
const kind = kindOf(p);
const allow = KINDS.has(kind) || TAGS.has(String(p.tag || ""));
const rec = { kind: kind || "?", tag: String(p.tag || "").slice(0, 40), title: String(p.title).slice(0, 80), mask: MASKED };
if (kind === "ask" || kind === "done") p.icon = "./push-" + kind + ".png";
delete p.kind;   // 폰(서비스 워커)으로 가는 내용은 예전과 똑같이
if (!allow) {
  log(Object.assign(rec, { res: "held" }));
  process.stdout.write(JSON.stringify({ sent: 0, held: "kind", kind: rec.kind }));
  process.exit(0);
}
if (process.env.KKC_PUSH_DRYRUN) {   // 시험용: 보내지 않고 보낼 내용만 찍는다(tests/push-gate.test.py)
  log(Object.assign(rec, { res: "dry" }));
  process.stdout.write(JSON.stringify({ sent: 0, dry: true, kind: rec.kind, payload: p }));
  process.exit(0);
}
const webpush = (await import("web-push")).default;   // 막는 길은 모듈 없이도 돈다(시험·판정이 발송 준비와 엮이지 않게)
const VAPID = JSON.parse(readFileSync(join(DIR, "secrets", "vapid.json"), "utf8"));
webpush.setVapidDetails(process.env.KKC_VAPID_SUBJECT || "mailto:webpush@localhost", VAPID.publicKey, VAPID.privateKey);   // 공개판: 연락처는 설정으로(푸시 서비스가 문제 있을 때 연락할 곳)
const body = JSON.stringify(p);
let subs = [];
try { subs = JSON.parse(readFileSync(SUBS, "utf8")); } catch {}
const alive = []; let sent = 0, dead = 0;
await Promise.allSettled(subs.map(async (s) => {
  try { await webpush.sendNotification(s.sub, body, { TTL: 3600, urgency: "high" }); alive.push(s); sent++; }
  catch (e) { if (e.statusCode === 410 || e.statusCode === 404) dead++; else alive.push(s); }
}));
try { writeFileSync(SUBS, JSON.stringify(alive)); } catch {}
try { writeFileSync(join(DIR, "last-send.json"), JSON.stringify({ ts: Date.now(), sent, dead, total: subs.length })); } catch {}
log(Object.assign(rec, { res: "sent", sent, dead, total: subs.length }));
process.stdout.write(JSON.stringify({ sent, dead, total: subs.length }));
