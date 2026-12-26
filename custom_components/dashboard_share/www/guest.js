import {language,translator,languages} from "./language.js";
const $=s=>document.querySelector(s);
const login=$("#login"), dashboard=$("#dashboard"), notice=$("#notice"), menu=$("dialog");
let token="", account="", current="", serial=0, timer, live, t;
for (const [code,name] of languages) $("#lang").add(new Option(name,code));
// A personal link carries the name and a secret behind the "#". Browsers keep that
// part to themselves, so it never shows up in the logs of a server or proxy.
let key="";
function invitation() {
  const [name,secret=""]=location.hash.slice(1).split("/");
  key=secret;
  login.elements.username.defaultValue=name;
  login.elements.username.readOnly=!!secret;
  login.reset();
}
invitation();
window.addEventListener("hashchange",invitation);
function localize(locale) {
  $("#lang").value=document.documentElement.lang=locale;
  t=translator(locale);
  $("#close").ariaLabel=t("close");
  $("#lang").ariaLabel=t("language");
  $("h1").textContent=t("access");
  $("#guest-help").textContent=t("guest_help");
  $("label span").textContent=t("username");
  $("label:nth-of-type(2) span").textContent=t("password");
  $("label:nth-of-type(3) span").textContent=t("remember_me");
  $("#login button").textContent=t("sign_in");
  $("#logout").textContent=t("sign_out");
  notice.textContent="";
}
localize(language(new URLSearchParams(location.search).get("lang") ?? navigator.language));
$("#lang").onchange=()=>localize($("#lang").value);
// Requests of a page that is gone have nobody left to answer.
let leaving=new AbortController();
function leave() {
  leaving.abort();
  leaving=new AbortController();
  clearTimeout(timer);
  return ++serial;
}
function reset(message="") {
  leave();
  token=account=current="";
  delete window.dashboardShare;
  live=panel=null;
  wake();
  menu.close();
  $("#mount").replaceChildren();
  $("nav").replaceChildren();
  $("#tools").replaceChildren();
  $("#status").textContent="";
  dashboard.hidden=true;
  $("main").hidden=$("header").hidden=false;
  login.reset();
  notice.textContent=message;
  later();
}
function button(text,fn) {
  const el=document.createElement("button");
  el.textContent=text; el.type="button"; el.onclick=fn;
  el.className="secondary";
  return el;
}
function report() {
  $("#status").textContent=t("unsupported");
}
const reads=["history","forecast","statistics","calendar"];
// Return the answer, or throw an error that names the reason in the guest's language.
async function request(op, body={}, sent=token) {
  const seq=serial, long=reads.includes(op);
  const limit=AbortSignal.timeout(long?60000:15000);
  let response, data;
  try {
    response=await fetch("/api/dashboard_share/session", {
      method:"POST",keepalive:op==="logout",cache:"no-store",
      // Only these requests exchange the key of a remembered device.
      credentials:["login","resume","logout"].includes(op)?"same-origin":"omit",
      signal:long && AbortSignal.any?.([limit,leaving.signal]) || limit,
      headers:{"Content-Type":"application/json","X-Guest-Session":sent},
      body:JSON.stringify({...body,op,lang:$("#lang").value,board:current,revision:body.revision??live?.revision})
    });
    data=await response.json();
    if (response.ok && seq===serial) return data;
  } catch (error) {
    // No network, or Home Assistant is restarting and something else answers. A long
    // read can also take more time than a proxy allows, which says nothing about others.
    const slow=long && (response || error.name==="TimeoutError");
    data={code:slow?"slow":"offline",message:t("disconnected")};
  }
  const error=Object.assign(new Error(data.message||t("denied")),{code:data.code});
  if (seq===serial && sent && error.code==="expired" && op!=="logout" && op!=="resume") {
    const renewed=sent!==token || await renew();
    if (seq===serial && renewed) return request(op,body);
    if (seq===serial) reset(error.message);
  } else if (seq===serial && live && error.code==="offline") online(false);
  if (seq!==serial) error.code="closed";
  throw error;
}
// Sessions end after a while and with every restart. A remembered device goes on, but
// never as another account than the one that signed in.
let renewal;
async function resume() {
  const data=await request("resume",{username:account||login.elements.username.defaultValue});
  token=data.token;
  account=data.username;
}
const renew=()=>renewal??=resume().then(()=>true,error=>{
  if (error.code==="expired" || error.code==="login_failed") return false;
  throw error;
}).finally(()=>{renewal=null});
// Phones lose their network and Home Assistant restarts. Keep the page meanwhile.
let connected=true, pause=0, quick=0, panel;
const waiting=[];
const wake=()=>{for (const go of waiting.splice(0)) go()};
function online(up) {
  if (up) {
    pause=0;
    wake();
  }
  if (connected===up) return;
  connected=up;
  if (!up) {
    clearTimeout(timer);
    timer=setTimeout(poll,500);
  }
  if (panel) panel.connected(up);
  // The dashboard was still loading when the connection broke. Start over.
  else if (up) select(current);
}
function again(step, error) {
  if (["offline","inactive","too_many"].includes(error.code)) {
    clearTimeout(timer);
    pause=Math.min(pause*2||2000,15000);
    timer=setTimeout(step,pause);
  } else if (error.code!=="closed" && error.code!=="expired") reset(error.message);
}
async function poll() {
  if (!live) return;
  const seq=serial;
  clearTimeout(timer);
  try {
    const result=await request("update",{templates:panel?.templates()});
    online(true);
    if (seq!==serial) return;
    if (result.config_id!==live.config_id) return select(current);
    panel?.update(result.states,result.rendered);
    clearTimeout(timer);
    timer=setTimeout(poll,document.hidden?60000:quick>0?1000:4000);
    quick--;
  } catch (error) { again(poll,error); }
}
for (const [target,type] of [[window,"online"],[document,"visibilitychange"]])
  target.addEventListener(type,()=>{if (live && !document.hidden) poll()});
const soon=()=>{if (live) {clearTimeout(timer);timer=setTimeout(poll,50)}};
// Show the result of an action at once, also of devices that report it a little later.
const act=op=>args=>request(op,args).finally(()=>{quick=3;poll()});
// A browser opens only a few connections. Read three things at a time and leave some
// for new values and actions.
let free=3;
const turns=[];
async function read(op, args) {
  const seq=serial;
  if (free) free--;
  else await new Promise(go=>turns.push(go));
  try {
    // Like Home Assistant's own connection, hold reads back until it is there again.
    while (seq===serial) {
      try { return await request(op,args); }
      catch (error) { if (error.code!=="offline") throw error; }
      await new Promise(go=>waiting.push(go));
    }
    throw Object.assign(new Error(t("disconnected")),{code:"closed"});
  } finally {
    if (turns.length) turns.shift()(); else free++;
  }
}
const operations=Object.fromEntries([...reads.map(op=>[op,read]),
  ...["info","config","offer","candidate","events","close"].map(op=>["camera_"+op,request])]);
const tell=error=>{$("#status").textContent=error.message};
// Only the server can delete the key of this device. Without a network, tell it later.
const debt="dashboard_share_sign_out";
const owes=()=>{try { return !!localStorage.getItem(debt); } catch { return false; }};
async function signOut(session="") {
  try { localStorage.setItem(debt,"1"); } catch { /* Storage is blocked. */ }
  await request("logout",{forget:true},session);
  try { localStorage.removeItem(debt); } catch { /* Storage is blocked. */ }
}
$("#logout").onclick=()=>{
  const session=token;
  reset();
  signOut(session).catch(error=>{if (error.code!=="closed") notice.textContent=error.message});
};
$("#close").onclick=()=>menu.close();
$("#options").onclick=()=>{
  menu.showModal();
  if (live?.edit==="original") offerEdits().catch(tell);
};
async function offerEdits() {
  const data=await request("read");
  const tools=$("#tools");
  tools.replaceChildren();
  const hint=document.createElement("p");
  hint.textContent=t("original_warning");
  tools.append(hint);
  for (const item of data.items.filter(item=>item.editable)) {
    const row=document.createElement("div");
    row.className="actions";
    row.append(item.name);
    const save=(op,values)=>request(op,{...values,revision:data.revision,index:item.index})
      .then(()=>select(current)).catch(tell);
    row.append(button(t("rename"),()=>{
      const name=prompt(t("card_name"),item.name);
      if(name && name!==item.name) save("rename",{label:item.label,name});
    }));
    for (const [dir,symbol] of [["up","↑"],["down","↓"]]) if(item[dir]!==undefined)
      row.append(button(symbol,()=>save("move",{other:item[dir]})));
    tools.append(row);
  }
}
window.addEventListener("pagehide",()=>{if(token) request("logout").catch(()=>{});reset()});
login.onsubmit=async ev=>{
  ev.preventDefault();
  const btn=login.querySelector("button");
  btn.disabled=true;
  const credentials={...Object.fromEntries(new FormData(login)),key,remember:login.elements.remember.checked};
  try {
    if (owes()) await signOut();
    token=(await request("login",credentials)).token;
    account=credentials.username.trim().toLowerCase();
    await enter();
  } catch (error) {
    if (error.code!=="closed") notice.textContent=error.message;
  } finally {
    btn.disabled=false;
    login.reset();
  }
};
async function enter() {
  const entries=Object.entries((await request("list")).boards);
  if(!entries.length) return reset(t("no_shares"));
  $("nav").replaceChildren(...entries.map(([key,title])=>button(title,()=>select(key))));
  await select(entries[0][0]);
}
// Ask for a password only if the browser does not hold the key of a remembered device.
function start() {
  clearTimeout(timer);
  login.hidden=true;
  (owes() ? signOut() : resume().then(enter)).catch(error=>{
    if (error.code==="closed") return;
    if (!["expired","login_failed"].includes(error.code)) notice.textContent=error.message;
    later();
  }).finally(()=>{login.hidden=false});
}
// A tablet on the wall goes on by itself when its next access time begins.
function later() {
  clearTimeout(timer);
  timer=setTimeout(()=>login.contains(document.activeElement)?later():start(),300000);
}
start();
window.addEventListener("pageshow",ev=>{if(ev.persisted) start()});
let place="";
async function select(key) {
  const seq=leave();
  // Stay on the open tab when the same dashboard loads again after a change.
  if (key!==current) place="";
  else if (panel) place=$("#mount iframe").contentWindow.location.pathname;
  current=key;
  live=panel=null;
  connected=true;
  wake();
  menu.close();
  $("#mount").replaceChildren();
  $("#tools").replaceChildren();
  $("#status").textContent="";
  try { live=await request("open"); }
  catch (error) {
    if (seq!==serial) return;
    notice.textContent=error.message;
    return again(()=>select(key),error);
  }
  pause=0;
  notice.textContent="";
  $("main").hidden=$("header").hidden=true;
  dashboard.hidden=false;
  const frame=document.createElement("iframe");
  frame.title=live.title;
  window.dashboardShare=win=>{
    if(win!==frame.contentWindow||seq!==serial) throw Error("Expired");
    return {fetchData:(op,args)=>operations[op](op,args),initial:{...structuredClone(live),place},locale:$("#lang").value,
      service:act("control"),perform:act("action"),subscribe:listener=>{panel=listener},refresh:soon,report};
  };
  frame.src="/api/dashboard_share/panel.html";
  $("#mount").append(frame);
  timer=setTimeout(poll,4000);
}
