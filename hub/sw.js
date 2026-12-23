var C = "wt-v483";
var ASSETS = ["./","./index.html","./vendor/xterm.js","./vendor/addon-unicode11.js","./vendor/xterm.css","./vendor/addon-fit.js",
  "./vendor/addon-search.js","./vendor/addon-weblinks.js","./manifest.json","./icon-192.png","./icon-512.png","./icon-app-192.png","./icon-app-512.png",
  "./apple-touch-icon.png","./badge.png","./push-ask.png","./push-done.png","./push-warn.png","./wordmark.png","./favicon-32.png","./favicon-16.png","./favicon.ico"];
self.addEventListener("install", function(e){ e.waitUntil(caches.open(C).then(function(c){ return c.addAll(ASSETS); }).then(function(){ return self.skipWaiting(); })); });
var SHARE_C = "wt-share", SHARE_MAX = 2 * 1024 * 1024 * 1024, SHARE_KEEP = 10 * 60 * 1000;   // 상한 = 허브 첨부 상한(UP_MAX · 서버 MAX_UPLOAD) · 안 꺼낸 공유는 10분 뒤 지운다
function shareIn(req){
  var base = self.location.origin, ref = req.referrer || "", id = "";
  try { if (ref && ref !== "about:client" && new URL(ref).origin !== base) return Promise.resolve(Response.redirect(base + "/", 303)); } catch (x) { return Promise.resolve(Response.redirect(base + "/", 303)); }
  var fail = function(why){ return Response.redirect(base + "/#share=" + (why || "fail"), 303); };
  return req.formData().then(function(fd){
    var now = Date.now(); id = now.toString(36) + "-" + Math.random().toString(36).slice(2, 8);
    var fs = fd.getAll("files").filter(function(f){ return f && typeof f === "object" && f.size > 0; });
    var meta = { id: id, t: now, title: String(fd.get("title") || ""), text: String(fd.get("text") || ""), url: String(fd.get("url") || ""), files: [] };
    if (!fs.length && !(meta.title || meta.text || meta.url)) return fail();
    if (fs.reduce(function(a, f){ return a + f.size; }, 0) > SHARE_MAX) return fail("big");   // ⑪ 너무 큰 것은 캐시에 쓰기 전에 거른다
    return caches.open(SHARE_C).then(function(c){
      return c.keys().then(function(ks){ return Promise.all(ks.map(function(k){   // 10분 넘게 안 꺼낸 공유만 치운다(다른 공유는 그대로)
          var m = /\/__share\/([a-z0-9]+)-[a-z0-9]*\//.exec(k.url), t = m ? parseInt(m[1], 36) : 0;
          if (!(t > now - SHARE_KEEP)) return c.delete(k); })); })
        .then(function(){ return Promise.all(fs.map(function(f, i){
          meta.files.push({ name: f.name || "", type: f.type || "", size: f.size });
          return c.put(new Request(base + "/__share/" + id + "/" + i), new Response(f, { headers: { "Content-Type": f.type || "application/octet-stream" } })); })); })
        .then(function(){ return c.put(new Request(base + "/__share/" + id + "/meta"), new Response(JSON.stringify(meta), { headers: { "Content-Type": "application/json" } })); })   // meta 는 맨 끝 — 허브는 meta 가 있어야 꺼낸다
        .catch(function(e){   // 저장이 반쯤 실패(저장 공간 부족 등)하면 이 공유가 쓴 것을 지우고 실패로
          return c.keys().then(function(ks){ return Promise.all(ks.map(function(k){ if (k.url.indexOf("/__share/" + id + "/") >= 0) return c.delete(k); })); }).then(function(){ throw e; }, function(){ throw e; }); });
    }).then(function(){ return Response.redirect(base + "/#share=" + id, 303); });
  }).catch(function(){ return fail(); });
}
self.addEventListener("activate", function(e){ e.waitUntil(caches.keys().then(function(ks){ return Promise.all(ks.map(function(k){ if(k!==C && k!==SHARE_C && k!==LANG_C) return caches.delete(k); })); }).then(function(){ return self.clients.claim(); })); });
self.addEventListener("fetch", function(e){
  if (e.request.method === "POST") {   // 📤 공유로 받기만 — 그 밖의 POST 는 예전처럼 손대지 않는다
    var su = new URL(e.request.url);
    if (su.origin === self.location.origin && su.pathname === "/share-in") e.respondWith(shareIn(e.request));
    return;
  }
  if (e.request.method !== "GET") return;
  var u = new URL(e.request.url);
  if (u.origin !== self.location.origin) return;                 // mac keysend / cross-origin: untouched
  if (u.pathname === "/win" || u.pathname === "/k" || u.pathname === "/font" || u.pathname === "/log") return; // dynamic control: never cache
  if (u.pathname === "/cellload" || u.pathname === "/record" || u.pathname === "/file" || u.pathname === "/files" || u.pathname === "/say" || u.pathname === "/agent-state" || u.pathname === "/health" || u.pathname === "/ops-log" || u.pathname === "/layout" || u.pathname === "/revive") return;   // ★파일 다운로드(대용량 바이너리)·동적 API는 SW가 절대 건드리지 않는다 — 가로채면 폰에서 "Failed to fetch"(대용량 응답 SW 통과 실패)
  if (u.pathname.indexOf("/vendor/") >= 0 || u.pathname.indexOf(".png") >= 0 || u.pathname.indexOf(".woff") >= 0 || u.pathname.indexOf("manifest") >= 0) {
    // stale-while-revalidate: 캐시 즉시 반환 + 백그라운드 재검증·갱신 → vendor/폰트 교체가 C를 안 올려도 다음 로드에 자동 반영(영구 stale 방지)
    e.respondWith(caches.open(C).then(function(c){ return c.match(e.request).then(function(r){
      var net = fetch(e.request).then(function(resp){ if(resp && resp.ok) c.put(e.request, resp.clone()); return resp; }).catch(function(){ return r; });
      return r || net;
    }); }));
    return;
  }
  if (u.pathname === "/" || u.pathname.indexOf("index.html") >= 0 || u.pathname.indexOf("rescue.html") >= 0) {  // hub: network-first so updates apply, cache fallback offline
    e.respondWith(fetch(e.request).then(function(resp){ if(resp&&resp.ok&&resp.type!=="opaqueredirect"){ var rc=resp.clone(); caches.open(C).then(function(c){ c.put(e.request, rc); }); } return resp; }).catch(function(){ return caches.match(e.request); }));   // 성공응답만 캐시(500/에러 인터스티셜이 오프라인 앱셸 덮어쓰는 것 방지)
    return;
  }
});
var LANG_C = "kkc-lang";
function kkcLang(){
  return caches.open(LANG_C).then(function(c){ return c.match("/__kkc_lang"); }).then(function(r){ return r ? r.text() : ""; }).catch(function(){ return ""; })
    .then(function(l){ if (l === "ko" || l === "en") return l; var n = String((self.navigator && self.navigator.language) || "ko"); return /^ko\b/i.test(n) ? "ko" : "en"; });
}
function kkcPushEn(d){
  var o = {}; for (var k in d) o[k] = d[k];
  if (typeof o.title === "string") o.title = o.title.replace(/^입력 필요 · /, "Needs input · ").replace(/^완료 · /, "Done · ").replace(/(^|· )이 맥(?= ·|$)/, "$1This Mac");
  var B = {"Claude가 입력을 기다려요": "Claude is waiting for your input", "(응답 완료)": "(reply finished)"};
  if (typeof o.body === "string" && B[o.body]) o.body = B[o.body];
  var A = {"계속": "Continue", "답장": "Reply", "수락": "Accept"};
  if (Array.isArray(o.actions)) o.actions = o.actions.map(function(a){
    var b = {}; for (var k in a) b[k] = a[k];
    if (typeof b.title === "string") { if (A[b.title]) b.title = A[b.title]; else b.title = b.title.replace(/^(\d+)개 더 보기$/, "$1 more"); }
    if (b.placeholder === "답장 입력…") b.placeholder = "Type a reply…";
    return b; });
  return o;
}
self.addEventListener("push", function(e){
  var d={}; try{ d=e.data?e.data.json():{}; }catch(err){ d={title:"Claude Code", body:(e.data&&e.data.text())||""}; }
  e.waitUntil(kkcLang().then(function(lg){ if (lg === "en") { try { d = kkcPushEn(d); } catch (x) {} } }, function(){}).then(function(){
  var opts={ body:d.body||"", icon:/^\.\/push-(ask|done|warn)\.png$/.test(String(d.icon||""))?d.icon:"./icon-192.png", badge:"./badge.png", tag:d.tag||"kkc-claude",
    renotify:d.renotify===true, data:{ url:d.url||"/" }, requireInteraction:d.requireInteraction===true, vibrate:(d.renotify===true?[80,40,80]:[60]), actions:(Array.isArray(d.actions)?d.actions:[]) };
  return clients.matchAll({type:"window", includeUncontrolled:true}).then(function(cs){
    if (cs.some(function(c){ return c.visibilityState==="visible" && c.focused; })) return;
    return self.registration.showNotification(d.title||"Claude Code", opts);
  }).catch(function(){ return self.registration.showNotification(d.title||"Claude Code", opts); }); }));
});
self.addEventListener("notificationclick", function(e){
  e.notification.close();
  var raw=(e.notification.data&&e.notification.data.url)||"/";
  // URL allowlist (Y4): only same-origin root-relative paths; anything else -> "/"
  var target="/"; try{ var _u=new URL(raw, self.location.origin); if(_u.origin===self.location.origin) target=_u.pathname+_u.search; }catch(e){}   // 출처검증(백슬래시·프로토콜상대·절대URL 우회 차단) → 동일출처 경로만 허용
  var m=null,w=null,wid=null,wnm=null,asg=null; try{ var sp=new URL(target, self.location.origin).searchParams; m=sp.get("m"); w=sp.get("w"); wid=sp.get("wid"); wnm=sp.get("n"); asg=sp.get("assist"); }catch(err){}  // 🔔 알림 → 해당 셀
  if (!wnm) { try{ var _tg=/^kkc-[^-]+-(.+)$/.exec(String(e.notification.tag||"")); if(_tg && !/^\d+$/.test(_tg[1])) wnm=_tg[1]; }catch(err){} }
  if (e.action && e.action !== "open") {   // 🔔 잠금화면 액션 버튼 → 앱 안 열고 해당 창에 키 전송 ("open"은 아래 앱 열기로)
    var kbase = "";   // 공개판: 이 맥 한 대(알림은 같은 출처로)
    if (m && m !== "mini") return;
    var wq = (wid && /^@\d+$/.test(wid)) ? ("&win="+encodeURIComponent(wid)) : (w ? ("&win="+encodeURIComponent(w)) : "");
    if (wnm) wq += "&name="+encodeURIComponent(wnm);
    e.waitUntil((async function(){ var ok=false, msg="", moved=false;
      async function G(u){ var r=await fetch(u,{mode:"cors"}); if(r && r.status===409) moved=true; return !!(r&&r.ok); }   // 409 = 그 셀이 아니다(번호가 밀렸거나 선택창·확인창이 떠 있다)
      try{
        var xq=""; if(m==="mac"||m==="pro"){ try{ var xt=(await (await fetch("/auth/xtoken",{headers:{"X-WT":"1"}})).text()).trim(); if(xt) xq="&xt="+encodeURIComponent(xt); }catch(e){} }   // 🔐 mac/pro은 교차출처라 xtoken 첨부(이 맥은 동일출처 쿠키)
        async function K(key){ return G(kbase+"/k?key="+key+wq+xq); }
        if (e.action==="cont") { msg="계속"; ok=await K("continue"); }
        else if (e.action==="k:esc") { msg="Esc"; ok=await K("esc"); }
        else if (e.action==="k:1"||e.action==="k:2"||e.action==="k:3") { msg="선택 "+e.action.slice(2); ok=await G(kbase+"/pick?n="+e.action.slice(2)+wq+xq); }
        else if (e.action==="acc") { msg="수락"; ok=await K("right"); if(ok) await K("enter"); }   // ✓ 수락 = 제안 수락(→) + Enter
        else if (e.action==="reply" && e.reply) { msg="답장"; ok=await G(kbase+"/say?t="+encodeURIComponent(String(e.reply).slice(0,2000))+wq+xq); }   // 💬 잠금화면 인라인 답장
      }catch(err){ ok=false; }
      try{ await self.registration.showNotification(ok?(msg+" 보냄"):((msg||"답")+" 못 보냄 · 앱에서 다시 보내 주세요"), {tag:"kkc-actresult", body:(!ok&&moved)?"그사이 셀이 바뀌었어요":"", icon:ok?"./push-done.png":"./push-warn.png", badge:"./badge.png", silent:true, requireInteraction:false}); }catch(e){}   // 🔔 잠금화면 액션 결과 회신(조용한 실패 제거)
    })());
    return;
  }
  e.waitUntil((async function(){
    var all=await clients.matchAll({type:"window", includeUncontrolled:true});
    for (var i=0;i<all.length;i++){ var c=all[i]; if("focus" in c){ try{ c.postMessage({type:"navcell", m:m, w:w, wid:wid, n:wnm, asg:asg}); }catch(e2){} return c.focus(); } }
    if (clients.openWindow) return clients.openWindow(target);   // 콜드 스타트: ?m&w 실린 url로 열면 부팅 파서가 점프
  })());
});
// ===== 앱→SW: 해소된 셀의 (늦게 온) 알림 닫기 — 좀비 정리 =====
self.addEventListener("message", function(e){ var d=e.data||{}; if(d && d.type==="clearNotif" && d.tag){ e.waitUntil(self.registration.getNotifications({tag:d.tag}).then(function(ns){ ns.forEach(function(n){ try{n.close();}catch(_){} }); })); } });
