"use strict";

/* ---------------- identity ---------------- */
const AVATARS = ["🦊","🐱","🐶","🐼","🐰","🦁","🐯","🐸","🐵","🦉","🐺","🦄","🐙","🦋","🌸","🍀","⭐","🌙","🔥","🍉","🍓","☕","🎧","🚀"];
const NAME_A = ["快乐的","摸鱼的","夜行的","发呆的","干饭的","躺平的","暴走的","温柔的","神秘的","打工的","熬夜的","佛系的"];
const NAME_B = ["牛马","猫咪","熊猫","狐狸","兔子","企鹅","海豹","仓鼠","鲸鱼","小鹿","刺猬","考拉"];
const rand = (arr) => arr[Math.floor(Math.random() * arr.length)];
const randomIdentity = () => ({
  user_id: (crypto.randomUUID ? crypto.randomUUID() : Date.now() + "-" + Math.random().toString(16).slice(2)),
  nickname: rand(NAME_A) + rand(NAME_B) + Math.floor(Math.random() * 90 + 10),
  avatar: rand(AVATARS),
});
let me;
try { me = JSON.parse(localStorage.getItem("anonchat_identity")) || null; } catch { me = null; }
if (!me || !me.user_id) { me = randomIdentity(); saveIdentity(); }
function saveIdentity() { localStorage.setItem("anonchat_identity", JSON.stringify(me)); }

/* ---------------- state ---------------- */
const rooms = new Map();       // code -> {code,name,type,unread,mentionCount,preview,avatar}
let onlineUsers = [];
let currentRoom = "lobby";
let replyTarget = null;
let pendingMentions = [];      // [{user_id, nickname}]
let oldestMsgId = null;
let hasMore = false;
const seenMsgIds = new Set();
let soundOn = localStorage.getItem("anonchat_sound") !== "off";
let myStickers = [];
try { myStickers = JSON.parse(localStorage.getItem("anonchat_stickers")) || []; } catch { myStickers = []; }

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function toast(text) {
  const t = $("toast"); t.textContent = text; t.classList.remove("hidden");
  clearTimeout(t._timer); t._timer = setTimeout(() => t.classList.add("hidden"), 2600);
}
function beep() {
  if (!soundOn) return;
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 880; g.gain.value = 0.06;
    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.15);
  } catch {}
}

/* ---------------- rooms ---------------- */
function upsertRoom(room) {
  const old = rooms.get(room.code) || { unread: 0, mentionCount: 0, preview: "" };
  rooms.set(room.code, { ...old, ...room });
  renderRooms();
}
function saveDMs() {
  const dms = [...rooms.values()].filter((r) => r.type === "dm")
    .map(({ code, name, avatar, other_id }) => ({ code, name, avatar, other_id }));
  localStorage.setItem("anonchat_dms", JSON.stringify(dms));
}
function loadDMs() {
  try {
    (JSON.parse(localStorage.getItem("anonchat_dms")) || []).forEach((r) =>
      rooms.set(r.code, { ...r, type: "dm", unread: 0, mentionCount: 0, preview: "" }));
  } catch {}
}
function roomIcon(room) {
  if (room.type === "public") return "🌐";
  if (room.type === "dm") return room.avatar || "💬";
  return "👥";
}
function renderRooms() {
  const list = $("room-list"); list.innerHTML = "";
  const sorted = [...rooms.values()].sort((a, b) =>
    (a.type === "public" ? -1 : b.type === "public" ? 1 : 0));
  for (const room of sorted) {
    const btn = document.createElement("button");
    btn.className = "room-item" + (room.code === currentRoom ? " active" : "");
    const badge = room.unread
      ? `<span class="badge${room.mentionCount ? " mention" : ""}">${room.mentionCount ? "@" : ""}${room.unread > 99 ? "99+" : room.unread}</span>`
      : "";
    btn.innerHTML = `
      <span class="avatar">${esc(roomIcon(room))}</span>
      <span class="room-main">
        <div class="room-title">${esc(room.name)}</div>
        <div class="room-preview">${esc(room.preview || (room.type === "group" ? "邀请码 " + room.code : room.type === "dm" ? "私聊" : "所有人都能聊"))}</div>
      </span>${badge}`;
    btn.onclick = () => switchRoom(room.code);
    list.appendChild(btn);
  }
  updateTitleBadge();
}
function updateTitleBadge() {
  const total = [...rooms.values()].reduce((n, r) => n + (r.unread || 0), 0);
  document.title = (total ? `(${total}) ` : "") + "匿名聊天室";
}
function renderOnline() {
  $("online-count").textContent = `(${onlineUsers.length})`;
  const list = $("online-list"); list.innerHTML = "";
  for (const u of onlineUsers) {
    const btn = document.createElement("button");
    btn.className = "online-item";
    const roomName = rooms.get(u.room)?.name || "";
    btn.innerHTML = `<span class="avatar">${esc(u.avatar)}</span>
      <span>${esc(u.nickname)}${u.user_id === me.user_id ? "（我）" : ""}</span>
      <span class="where">${esc(roomName)}</span>`;
    btn.title = u.user_id === me.user_id ? "这是你自己" : "点击私聊";
    btn.onclick = () => { if (u.user_id !== me.user_id) startDM(u); };
    list.appendChild(btn);
  }
}
async function loadRooms() {
  try {
    const res = await fetch("/api/rooms");
    const data = await res.json();
    (data.rooms || []).forEach(upsertRoom);
    onlineUsers = data.online || onlineUsers;
    renderOnline();
  } catch {}
}
async function startDM(other) {
  const res = await fetch("/api/dm", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...me, other_id: other.user_id }),
  });
  const data = await res.json();
  if (!res.ok) return toast(data.error || "私聊创建失败");
  upsertRoom({ code: data.room.code, name: other.nickname, type: "dm", avatar: other.avatar, other_id: other.user_id });
  saveDMs();
  switchRoom(data.room.code);
}

/* ---------------- messages ---------------- */
function fmtTime(iso) {
  const d = new Date(iso); if (isNaN(d)) return "";
  const today = new Date();
  const hm = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  return d.toDateString() === today.toDateString()
    ? hm
    : `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}
function renderText(msg) {
  let html = esc(msg.content);
  html = html.replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
  for (const m of msg.mentions || []) {
    const tag = "@" + esc(m.nickname);
    html = html.split(tag).join(`<span class="mention">${tag}</span>`);
  }
  if ((msg.mentions || []).some((m) => m.user_id === "*")) {
    html = html.split("@所有人").join('<span class="mention">@所有人</span>');
  }
  return html;
}
let lastMsgTime = 0;
function messageNode(msg) {
  const mine = msg.user_id === me.user_id;
  const mentionedMe = (msg.mentions || []).some((m) => m.user_id === me.user_id || m.user_id === "*");
  const row = document.createElement("div");
  row.className = "msg-row" + (mine ? " mine" : "");
  row.dataset.id = msg.id;

  let body = "";
  if (msg.deleted) {
    body = `<div class="bubble recalled">消息已撤回</div>`;
  } else if (msg.kind === "image") {
    body = `<div class="bubble"><img class="chat-img" src="${msg.content}" alt="图片"></div>`;
  } else if (msg.kind === "sticker" && msg.content.startsWith("preset:")) {
    const [, emoji, label] = msg.content.split(":");
    body = `<div class="bubble sticker-bubble"><div class="sticker-big">${esc(emoji)}</div><div class="sticker-text">${esc(label || "")}</div></div>`;
  } else if (msg.kind === "sticker") {
    body = `<div class="bubble sticker-bubble"><img class="chat-img" src="${msg.content}" alt="表情包"></div>`;
  } else {
    const quote = msg.reply_preview ? `<div class="reply-quote">${esc(msg.reply_preview)}</div>` : "";
    body = `<div class="bubble${mentionedMe && !mine ? " mentioned-me" : ""}">${quote}${renderText(msg)}</div>`;
  }

  const reactions = {};
  (msg.reactions || []).forEach((r) => {
    reactions[r.emoji] = reactions[r.emoji] || { count: 0, mine: false };
    reactions[r.emoji].count++;
    if (r.user_id === me.user_id) reactions[r.emoji].mine = true;
  });
  const chips = Object.entries(reactions).map(([emoji, r]) =>
    `<button class="reaction-chip${r.mine ? " mine" : ""}" data-react="${esc(emoji)}">${esc(emoji)} ${r.count}</button>`).join("");

  row.innerHTML = `
    <span class="avatar">${esc(msg.avatar)}</span>
    <div class="msg-col">
      <div class="msg-name">${esc(msg.nickname)} · ${fmtTime(msg.created_at)}</div>
      ${body}
      <div class="reactions">${chips}</div>
      <div class="msg-actions">
        <button data-act="reply">↩️ 回复</button>
        ${["❤️","😂","👍","🎉","😮","😢"].map((e) => `<button data-react="${e}">${e}</button>`).join("")}
        ${!msg.deleted && (msg.kind === "image" || (msg.kind === "sticker" && msg.content.startsWith("data:")))
          ? '<button data-act="save-sticker">⭐ 收藏表情</button>' : ""}
        ${mine && !msg.deleted ? '<button data-act="recall">撤回</button>' : ""}
      </div>
    </div>`;

  row.querySelectorAll("[data-react]").forEach((b) =>
    b.onclick = () => socket.emit("react", { message_id: msg.id, emoji: b.dataset.react }));
  const replyBtn = row.querySelector('[data-act="reply"]');
  if (replyBtn) replyBtn.onclick = () => setReply(msg);
  const recallBtn = row.querySelector('[data-act="recall"]');
  if (recallBtn) recallBtn.onclick = () => socket.emit("recall", { message_id: msg.id });
  const saveBtn = row.querySelector('[data-act="save-sticker"]');
  if (saveBtn) saveBtn.onclick = () => addMySticker(msg.content);
  const img = row.querySelector("img.chat-img");
  if (img) img.onclick = () => window.open(img.src, "_blank");
  return row;
}
function appendMessage(msg, { scroll = true } = {}) {
  if (seenMsgIds.has(msg.id)) return;
  seenMsgIds.add(msg.id);
  const box = $("messages");
  const t = new Date(msg.created_at).getTime();
  if (t - lastMsgTime > 5 * 60 * 1000) {
    const div = document.createElement("div");
    div.className = "time-divider"; div.textContent = fmtTime(msg.created_at);
    box.appendChild(div);
  }
  lastMsgTime = Math.max(lastMsgTime, t);
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
  box.appendChild(messageNode(msg));
  if (scroll && (nearBottom || msg.user_id === me.user_id)) box.scrollTop = box.scrollHeight;
}
function appendSystem(text) {
  const div = document.createElement("div");
  div.className = "system-msg"; div.textContent = text;
  $("messages").appendChild(div);
}
function setReply(msg) {
  replyTarget = msg;
  const snippet = msg.kind === "text" ? msg.content.slice(0, 60) : "[图片/表情包]";
  $("reply-text").textContent = `回复 ${msg.nickname}：${snippet}`;
  $("reply-bar").classList.remove("hidden");
  $("input").focus();
}
function clearReply() { replyTarget = null; $("reply-bar").classList.add("hidden"); }
$("reply-cancel").onclick = clearReply;

async function loadMore() {
  if (!hasMore || !oldestMsgId) return;
  const res = await fetch(`/api/rooms/${encodeURIComponent(currentRoom)}/messages?before=${oldestMsgId}`);
  const data = await res.json();
  const msgs = data.messages || [];
  hasMore = msgs.length >= 50;
  if (msgs.length) oldestMsgId = msgs[0].id;
  const box = $("messages");
  const oldHeight = box.scrollHeight;
  const frag = document.createDocumentFragment();
  let prevTime = 0;
  for (const msg of msgs) {
    if (seenMsgIds.has(msg.id)) continue;
    seenMsgIds.add(msg.id);
    frag.appendChild(messageNode(msg));
  }
  const btn = box.querySelector(".load-more");
  box.insertBefore(frag, btn ? btn.nextSibling : box.firstChild);
  if (!hasMore && btn) btn.remove();
  box.scrollTop += box.scrollHeight - oldHeight;
}

/* ---------------- socket ---------------- */
const socket = io({ transports: ["websocket", "polling"] });
socket.on("connect", () => {
  $("conn-dot").className = "dot on"; $("conn-text").textContent = "在线 · 匿名";
  socket.emit("hello", me);
  socket.emit("join", { room: currentRoom });
  loadRooms();
});
socket.on("disconnect", () => {
  $("conn-dot").className = "dot off"; $("conn-text").textContent = "已断开，重连中…";
});
socket.on("presence", ({ users }) => { onlineUsers = users; renderOnline(); });
socket.on("room_created", ({ room }) => upsertRoom(room));
socket.on("history", ({ room, room_info, messages }) => {
  if (room !== currentRoom) return;
  if (room_info && room_info.type !== "dm") upsertRoom(room_info);
  const box = $("messages"); box.innerHTML = "";
  seenMsgIds.clear(); lastMsgTime = 0;
  hasMore = messages.length >= 50;
  oldestMsgId = messages.length ? messages[0].id : null;
  if (hasMore) {
    const btn = document.createElement("button");
    btn.className = "load-more"; btn.textContent = "查看更早的消息";
    btn.onclick = loadMore; box.appendChild(btn);
  }
  if (!messages.length) appendSystem("这里还没有消息，来发第一条吧 👋");
  messages.forEach((m) => appendMessage(m, { scroll: false }));
  box.scrollTop = box.scrollHeight;
  updateRoomHead();
});
socket.on("new_message", (msg) => {
  if (msg.room !== currentRoom) return;
  appendMessage(msg);
  const room = rooms.get(msg.room);
  if (room) { room.preview = previewOf(msg); renderRooms(); }
});
socket.on("activity", ({ room, from, nickname, preview, mentions }) => {
  if (from === me.user_id) return;
  const mentioned = (mentions || []).some((m) => m.user_id === me.user_id || m.user_id === "*");
  let entry = rooms.get(room);
  if (!entry) {
    // A DM or group we don't know yet: refresh room list, add placeholder for DM.
    if (room.startsWith("dm-")) {
      entry = { code: room, name: nickname, type: "dm", avatar: "💬", unread: 0, mentionCount: 0, preview: "" };
      rooms.set(room, entry); saveDMs();
    } else { loadRooms(); return; }
  }
  entry.preview = `${nickname}: ${preview}`;
  if (room !== currentRoom || document.hidden) {
    entry.unread = (entry.unread || 0) + 1;
    if (mentioned) entry.mentionCount = (entry.mentionCount || 0) + 1;
    if (mentioned || entry.type === "dm") { beep(); toast(mentioned ? `${nickname} @了你` : `${nickname} 发来私聊`); }
  }
  renderRooms();
});
socket.on("system", ({ room, text }) => { if (room === currentRoom) appendSystem(text); });
socket.on("error_msg", ({ message }) => toast(message));
socket.on("reaction_update", ({ message_id, reactions }) => {
  const row = document.querySelector(`.msg-row[data-id="${message_id}"]`);
  if (!row) return;
  const grouped = {};
  reactions.forEach((r) => {
    grouped[r.emoji] = grouped[r.emoji] || { count: 0, mine: false };
    grouped[r.emoji].count++;
    if (r.user_id === me.user_id) grouped[r.emoji].mine = true;
  });
  row.querySelector(".reactions").innerHTML = Object.entries(grouped).map(([emoji, r]) =>
    `<button class="reaction-chip${r.mine ? " mine" : ""}" data-react="${esc(emoji)}">${esc(emoji)} ${r.count}</button>`).join("");
  row.querySelectorAll(".reactions [data-react]").forEach((b) =>
    b.onclick = () => socket.emit("react", { message_id, emoji: b.dataset.react }));
});
socket.on("message_recalled", ({ message_id, room }) => {
  if (room !== currentRoom) return;
  const row = document.querySelector(`.msg-row[data-id="${message_id}"] .bubble`);
  if (row) { row.className = "bubble recalled"; row.textContent = "消息已撤回"; }
});
const typingUsers = new Map();
socket.on("typing", ({ room, user_id, nickname, typing }) => {
  if (room !== currentRoom) return;
  if (typing) typingUsers.set(user_id, nickname); else typingUsers.delete(user_id);
  const names = [...typingUsers.values()];
  $("typing-bar").textContent = names.length ? `${names.join("、")} 正在输入…` : "";
});
function previewOf(msg) {
  return msg.kind === "text" ? `${msg.nickname}: ${msg.content.slice(0, 40)}` : `${msg.nickname}: [图片/表情包]`;
}

/* ---------------- switching rooms ---------------- */
function updateRoomHead() {
  const room = rooms.get(currentRoom);
  $("room-name").textContent = room ? room.name : currentRoom;
  $("room-sub").textContent = !room ? ""
    : room.type === "public" ? "公开聊天室 · 所有人都能进来聊"
    : room.type === "dm" ? "私聊 · 只有你们两个人"
    : `群聊 · 邀请码 ${room.code}`;
}
function switchRoom(code) {
  currentRoom = code;
  const room = rooms.get(code);
  if (room) { room.unread = 0; room.mentionCount = 0; }
  history.replaceState(null, "", "#room=" + encodeURIComponent(code));
  typingUsers.clear(); $("typing-bar").textContent = "";
  clearReply();
  renderRooms(); updateRoomHead();
  socket.emit("join", { room: code });
  $("sidebar").classList.remove("open"); $("scrim").classList.remove("show");
}

/* ---------------- sending ---------------- */
function send(kind, content, mentions = []) {
  socket.emit("send_message", {
    room: currentRoom, kind, content,
    reply_to: replyTarget ? replyTarget.id : null,
    mentions,
  });
  clearReply();
}
function collectMentions(text) {
  const found = new Map(pendingMentions.map((m) => [m.user_id, m]));
  for (const u of onlineUsers) {
    if (text.includes("@" + u.nickname)) found.set(u.user_id, { user_id: u.user_id, nickname: u.nickname });
  }
  if (text.includes("@所有人")) found.set("*", { user_id: "*", nickname: "所有人" });
  return [...found.values()].filter((m) => text.includes("@" + m.nickname));
}
function sendText() {
  const input = $("input");
  const text = input.value.trim();
  if (!text) return;
  send("text", text, collectMentions(text));
  input.value = ""; pendingMentions = [];
  autoGrow(); hideMentionPop();
  socket.emit("typing", { typing: false });
}
$("send-btn").onclick = sendText;
const inputEl = $("input");
function autoGrow() {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 120) + "px";
}
let typingTimer = null;
inputEl.addEventListener("input", () => {
  autoGrow(); maybeShowMentionPop();
  socket.emit("typing", { typing: true });
  clearTimeout(typingTimer);
  typingTimer = setTimeout(() => socket.emit("typing", { typing: false }), 1800);
});
inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendText(); }
});
inputEl.addEventListener("paste", (e) => {
  const file = [...(e.clipboardData?.files || [])].find((f) => f.type.startsWith("image/"));
  if (file) { e.preventDefault(); sendImageFile(file); }
});

/* @ autocomplete */
function hideMentionPop() { $("mention-pop").classList.add("hidden"); }
function maybeShowMentionPop() {
  const pos = inputEl.selectionStart;
  const before = inputEl.value.slice(0, pos);
  const match = before.match(/@([^\s@]*)$/);
  if (!match) return hideMentionPop();
  const query = match[1];
  const candidates = [
    { user_id: "*", nickname: "所有人", avatar: "📢" },
    ...onlineUsers.filter((u) => u.user_id !== me.user_id),
  ].filter((u) => u.nickname.includes(query)).slice(0, 8);
  if (!candidates.length) return hideMentionPop();
  const pop = $("mention-pop"); pop.innerHTML = "";
  candidates.forEach((u) => {
    const btn = document.createElement("button");
    btn.className = "mention-item";
    btn.innerHTML = `<span class="avatar">${esc(u.avatar)}</span><span>${esc(u.nickname)}</span>`;
    btn.onclick = () => {
      const start = pos - match[0].length;
      inputEl.value = inputEl.value.slice(0, start) + "@" + u.nickname + " " + inputEl.value.slice(pos);
      pendingMentions.push({ user_id: u.user_id, nickname: u.nickname });
      hideMentionPop(); inputEl.focus(); autoGrow();
    };
    pop.appendChild(btn);
  });
  pop.classList.remove("hidden");
}
document.addEventListener("click", (e) => {
  if (!$("mention-pop").contains(e.target) && e.target !== inputEl) hideMentionPop();
});

/* images */
async function fileToDataURL(file, maxSize = 900, quality = 0.82) {
  if (file.type === "image/gif" && file.size < 600 * 1024) {
    return await new Promise((res, rej) => {
      const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej;
      r.readAsDataURL(file);
    });
  }
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, maxSize / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", quality);
}
async function sendImageFile(file) {
  try {
    const dataUrl = await fileToDataURL(file);
    if (dataUrl.length > 880000) return toast("图片太大了，换一张小一点的");
    send("image", dataUrl);
  } catch { toast("图片读取失败"); }
}
$("image-btn").onclick = () => $("image-input").click();
$("image-input").onchange = (e) => {
  if (e.target.files[0]) sendImageFile(e.target.files[0]);
  e.target.value = "";
};

/* ---------------- emoji & stickers ---------------- */
const EMOJIS = "😀 😁 😂 🤣 😊 😍 😘 😎 🤩 🥳 😏 😌 😴 🤤 😋 😜 🤪 😝 🤑 🤗 🤔 🤨 😐 😑 🙄 😬 🤐 😷 🤒 🤕 🥴 😵 🤯 🥺 😢 😭 😱 😤 😡 🤬 😈 💀 💩 🤡 👻 👽 🤖 🎃 😺 😸 😹 😻 😼 🙀 😿 👍 👎 👏 🙏 💪 🤝 ✌️ 🤞 🫰 ❤️ 🧡 💛 💚 💙 💜 🖤 🤍 💔 💯 💢 💥 💫 ⭐ 🌟 🔥 🎉 🎊 🎁 🏆 ⚽ 🏀 🎮 🎲 🍺 🍻 ☕ 🍔 🍟 🍕 🍜 🍰 🍓 🍉 🌸 🌻 🍀 🌙 ☀️ 🌈 ⚡ ❄️ 🐶 🐱 🐼 🐰 🦊 🐸 🐵 🦄 🐙".split(" ");
const STICKERS = [
  ["🐂","牛马打工"],["🐟","摸鱼中"],["😴","困了"],["🥱","打哈欠"],["🤣","笑死"],["😭","哭了"],
  ["🥺","求求了"],["😎","就这？"],["🙄","无语"],["😤","哼"],["🤔","让我想想"],["👍","点赞"],
  ["❤️","爱了"],["🎉","庆祝"],["🍻","干杯"],["☕","续命咖啡"],["💰","发工资啦"],["📈","涨涨涨"],
  ["🧱","搬砖中"],["🏃","下班跑路"],["🛌","躺平"],["🤯","头秃"],["🐶","单身狗"],["🌚","晚安"],
];
function buildPanels() {
  const emojiPage = $("panel-emoji");
  emojiPage.innerHTML = "";
  EMOJIS.forEach((emoji) => {
    const b = document.createElement("button");
    b.textContent = emoji;
    b.onclick = () => {
      const pos = inputEl.selectionStart;
      inputEl.value = inputEl.value.slice(0, pos) + emoji + inputEl.value.slice(pos);
      inputEl.focus(); autoGrow();
    };
    emojiPage.appendChild(b);
  });
  const stickerPage = $("panel-sticker");
  stickerPage.innerHTML = "";
  STICKERS.forEach(([emoji, label]) => {
    const b = document.createElement("button");
    b.className = "sticker-cell";
    b.innerHTML = `<span class="s-emoji">${emoji}</span><span class="s-label">${esc(label)}</span>`;
    b.onclick = () => { send("sticker", `preset:${emoji}:${label}`); };
    stickerPage.appendChild(b);
  });
  renderMyStickers();
}
function renderMyStickers() {
  const page = $("panel-mine"); page.innerHTML = "";
  const add = document.createElement("button");
  add.className = "sticker-cell";
  add.innerHTML = `<span class="s-emoji">➕</span><span class="s-label">添加表情包</span>`;
  add.onclick = () => {
    const picker = document.createElement("input");
    picker.type = "file"; picker.accept = "image/*";
    picker.onchange = async () => {
      if (!picker.files[0]) return;
      try {
        const dataUrl = await fileToDataURL(picker.files[0], 420, 0.85);
        addMySticker(dataUrl);
      } catch { toast("图片读取失败"); }
    };
    picker.click();
  };
  page.appendChild(add);
  myStickers.forEach((dataUrl, i) => {
    const b = document.createElement("button");
    b.className = "sticker-cell";
    b.innerHTML = `<img src="${dataUrl}" alt="我的表情包"><span class="s-label">点击发送 · 右键删除</span>`;
    b.onclick = () => send("sticker", dataUrl);
    b.oncontextmenu = (e) => {
      e.preventDefault();
      if (confirm("删除这个表情包？")) {
        myStickers.splice(i, 1);
        localStorage.setItem("anonchat_stickers", JSON.stringify(myStickers));
        renderMyStickers();
      }
    };
    page.appendChild(b);
  });
  if (!myStickers.length) {
    const hint = document.createElement("div");
    hint.className = "panel-hint";
    hint.textContent = "还没有自己的表情包。点上面的 ➕ 上传图片，或者在聊天里点图片消息的 ⭐ 收藏。";
    page.appendChild(hint);
  }
}
function addMySticker(dataUrl) {
  if (myStickers.includes(dataUrl)) return toast("已经收藏过了");
  myStickers.unshift(dataUrl);
  myStickers = myStickers.slice(0, 60);
  try {
    localStorage.setItem("anonchat_stickers", JSON.stringify(myStickers));
    toast("已收藏到我的表情包 ⭐");
  } catch { toast("表情包存满了，删掉几个再收藏"); myStickers.shift(); }
  renderMyStickers();
}
$("emoji-btn").onclick = () => $("panel").classList.toggle("hidden");
document.querySelectorAll(".panel-tabs button").forEach((tab) => {
  tab.onclick = () => {
    document.querySelectorAll(".panel-tabs button").forEach((t) => t.classList.toggle("active", t === tab));
    ["emoji", "sticker", "mine"].forEach((name) =>
      $("panel-" + name).classList.toggle("hidden", name !== tab.dataset.tab));
  };
});

/* ---------------- sidebar actions ---------------- */
$("create-group-btn").onclick = async () => {
  const name = prompt("给群起个名字：");
  if (!name || !name.trim()) return;
  const res = await fetch("/api/rooms", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...me, name: name.trim() }),
  });
  const data = await res.json();
  if (!res.ok) return toast(data.error || "建群失败");
  upsertRoom(data.room);
  switchRoom(data.room.code);
  toast(`群建好了，邀请码 ${data.room.code}，点右上角 📤 分享链接`);
};
$("join-group-btn").onclick = () => {
  const raw = prompt("粘贴邀请码或邀请链接：");
  if (!raw) return;
  const match = raw.match(/(grp-[a-z0-9]+|lobby)/i);
  if (!match) return toast("没识别到邀请码");
  const code = match[1].toLowerCase();
  if (!rooms.has(code)) upsertRoom({ code, name: code, type: "group" });
  switchRoom(code);
};
$("share-btn").onclick = async () => {
  const url = location.origin + location.pathname + "#room=" + encodeURIComponent(currentRoom);
  try { await navigator.clipboard.writeText(url); toast("邀请链接已复制，发给朋友就能进这个房间"); }
  catch { prompt("复制这个邀请链接：", url); }
};
$("menu-btn").onclick = () => { $("sidebar").classList.add("open"); $("scrim").classList.add("show"); };
$("scrim").onclick = () => { $("sidebar").classList.remove("open"); $("scrim").classList.remove("show"); };
$("sound-btn").textContent = soundOn ? "🔔" : "🔕";
$("sound-btn").onclick = () => {
  soundOn = !soundOn;
  localStorage.setItem("anonchat_sound", soundOn ? "on" : "off");
  $("sound-btn").textContent = soundOn ? "🔔" : "🔕";
  toast(soundOn ? "提示音已开" : "提示音已关");
};

/* ---------------- profile ---------------- */
function renderMe() {
  $("me-avatar").textContent = me.avatar;
  $("me-name").textContent = me.nickname;
}
$("me-box").onclick = () => {
  $("profile-name").value = me.nickname;
  $("profile-avatar").value = me.avatar;
  const choices = $("avatar-choices"); choices.innerHTML = "";
  AVATARS.forEach((a) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = a;
    b.onclick = () => { $("profile-avatar").value = a; };
    choices.appendChild(b);
  });
  $("profile-dialog").showModal();
};
$("profile-random").onclick = () => {
  const fresh = randomIdentity();
  $("profile-name").value = fresh.nickname;
  $("profile-avatar").value = fresh.avatar;
};
$("profile-form").addEventListener("submit", (e) => {
  if (e.submitter && e.submitter.id !== "profile-save") return;
  me.nickname = $("profile-name").value.trim().slice(0, 20) || me.nickname;
  me.avatar = $("profile-avatar").value.trim().slice(0, 8) || me.avatar;
  saveIdentity(); renderMe();
  socket.emit("update_profile", me);
  toast("匿名身份已更新");
});

/* ---------------- init ---------------- */
renderMe();
buildPanels();
loadDMs();
const hashRoom = new URLSearchParams(location.hash.slice(1)).get("room");
if (hashRoom) {
  currentRoom = hashRoom;
  if (!rooms.has(currentRoom)) {
    upsertRoom({ code: currentRoom, name: currentRoom === "lobby" ? "大厅" : currentRoom,
                 type: currentRoom.startsWith("dm-") ? "dm" : currentRoom === "lobby" ? "public" : "group" });
  }
}
renderRooms(); updateRoomHead();
loadRooms();
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    const room = rooms.get(currentRoom);
    if (room) { room.unread = 0; room.mentionCount = 0; renderRooms(); }
  }
});
