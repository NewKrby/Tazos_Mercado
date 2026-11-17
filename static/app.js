"use strict";
const $ = (s, el = document) => el.querySelector(s);
const main = $("#main");
const RAR = { "común": "comun", "raro": "raro", "épico": "epico", "legendario": "legendario" };
const RCOL = { comun: "#94a8c4", raro: "#35c2a1", epico: "#b07cff", legendario: "#ffb547" };
const state = { token: localStorage.getItem("token"), user: null };

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (n) => "$" + Number(n).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const when = (t) => new Date(t + "Z").toLocaleString("es-MX", { dateStyle: "medium", timeStyle: "short" });
const short = (h) => h.slice(0, 8) + "…" + h.slice(-6);

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch("/api" + path, {
    method,
    headers: { "Content-Type": "application/json", ...(state.token ? { Authorization: "Bearer " + state.token } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) {
    if (res.status === 401 && state.token && data.code === "sin_sesion") { setSession(null, null); }
    const msg = Array.isArray(data.detail) ? "Revisa los datos: alguno no es válido." : (data.message || "Algo salió mal.");
    throw Object.assign(new Error(msg), { code: data.code, status: res.status });
  }
  return data;
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), kind === "bad" ? 7000 : 4000);
}
const fail = (e) => toast(e.message, "bad");

function disc(color, label = "", size = 124) {
  const id = "g" + Math.random().toString(36).slice(2, 8);
  return `<svg class="disc" viewBox="0 0 120 120" width="${size}" height="${size}" aria-hidden="true">
    <defs><radialGradient id="${id}" cx="35%" cy="30%" r="75%"><stop offset="0" stop-color="#fff" stop-opacity=".55"/><stop offset=".45" stop-color="${color}"/><stop offset="1" stop-color="#000" stop-opacity=".45"/></radialGradient></defs>
    <circle cx="60" cy="60" r="57" fill="${color}"/>
    <circle cx="60" cy="60" r="57" fill="url(#${id})"/>
    <circle cx="60" cy="60" r="50" fill="none" stroke="#12172b" stroke-opacity=".55" stroke-width="3" stroke-dasharray="3.2 3.2"/>
    <circle cx="60" cy="60" r="36" fill="#12172b" fill-opacity=".28"/>
    <text x="60" y="68" text-anchor="middle" font-size="24" font-weight="800" fill="#fff" font-family="ui-rounded,system-ui,sans-serif">${esc(label)}</text></svg>`;
}
function coin(t, size = 124, always = false) {
  const rk = RAR[t.rarity], col = RCOL[rk];
  const front = t.image ? `<img src="${esc(t.image)}" alt="" draggable="false">` : disc(col, initials(t.name), size);
  const back = disc(col, t.id.replace("TZ-", "#"), size);
  const edges = [-4, -2, 0, 2, 4].map((z) => `<i class="edge" style="transform:translateZ(${z}px)"></i>`).join("");
  return `<div class="coin ${always ? "always" : ""}" style="--s:${size}px;--rim:${col}" role="img" aria-label="Tazo ${esc(t.name)}"><div class="coin-spin">${edges}<div class="face front">${front}</div><div class="face back">${back}</div></div></div>`;
}
// Al pasar el mouse (o enfocar) la ficha gira; al salir termina su vuelta para no quedar de canto.
function wireCoins(root) {
  root.querySelectorAll(".tazo").forEach((card) => {
    const spin = card.querySelector(".coin-spin");
    if (!spin) return;
    const start = () => { delete spin.dataset.stop; spin.classList.add("on"); };
    const stop = () => { spin.dataset.stop = "1"; };
    spin.addEventListener("animationiteration", () => { if (spin.dataset.stop) { spin.classList.remove("on"); delete spin.dataset.stop; } });
    card.addEventListener("pointerenter", start); card.addEventListener("pointerleave", stop);
    card.addEventListener("focusin", start); card.addEventListener("focusout", stop);
  });
}
const initials = (name) => name.split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase();

/* ---------- sesión ---------- */
function setSession(token, user) {
  state.token = token; state.user = user;
  token ? localStorage.setItem("token", token) : localStorage.removeItem("token");
  renderChrome();
}
async function restore() {
  if (!state.token) return;
  try { state.user = await api("/me"); } catch (_) { state.token = null; localStorage.removeItem("token"); }
}
function renderChrome() {
  const u = state.user, h = location.hash || "#/mercado";
  const links = [["#/mercado", "Mercado"]];
  if (u && u.role === "comprador") links.push(["#/coleccion", "Mi colección"]);
  if (u && u.role === "admin") links.push(["#/admin/resumen", "Panel del administrador"]);
  links.push(["#/cadena", "Cadena de bloques"]);
  $("#nav").innerHTML = links.map(([href, t]) => `<a href="${href}" ${h.startsWith(href.split("/").slice(0, 2).join("/")) ? 'aria-current="page"' : ""}>${t}</a>`).join("");
  $("#session").innerHTML = u
    ? `<div class="who"><b>${esc(u.name)}</b><small>${u.role === "admin" ? "Administrador" : `Saldo <b class="money">${money(u.balance)}</b>`}</small></div><button class="ghost small" id="logout">Salir</button>`
    : `<button id="open-login">Entrar</button>`;
  $("#logout")?.addEventListener("click", async () => { try { await api("/logout", { method: "POST" }); } catch (_) {} setSession(null, null); location.hash = "#/mercado"; route(); });
  $("#open-login")?.addEventListener("click", loginModal);
}
async function refreshBalance() { try { state.user = await api("/me"); renderChrome(); } catch (_) {} }

/* ---------- modal ---------- */
function openModal(html) { $("#modal-body").innerHTML = html; $("#modal").hidden = false; ($("#modal-body input, #modal-body button") || $("#modal-close")).focus(); }
function closeModal() { $("#modal").hidden = true; }
$("#modal-close").addEventListener("click", closeModal);
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

function loginModal(mode = "login") {
  const reg = mode === "register";
  openModal(`<h2 id="modal-title">${reg ? "Crear cuenta de comprador" : "Entrar al mercado"}</h2>
    <form class="form" id="auth-form">
      ${reg ? `<label>Nombre<input name="name" required maxlength="40" autocomplete="name"></label>` : ""}
      <label>Usuario<input name="username" required autocomplete="username"></label>
      <label>Contraseña<input name="password" type="password" required minlength="${reg ? 6 : 1}" autocomplete="${reg ? "new-password" : "current-password"}"></label>
      <button>${reg ? "Crear cuenta" : "Entrar"}</button>
      <button type="button" class="ghost" id="switch">${reg ? "Ya tengo cuenta" : "Crear una cuenta nueva"}</button>
      ${reg ? '<p class="note">Empiezas con $500.00 de saldo virtual. No se usa dinero real.</p>' : `<p class="note">Cuentas de ejemplo: <b>ana</b>, <b>luis</b>, <b>marta</b> o <b>pablo</b> (contraseña <b>demo123</b>) y <b>admin</b> (contraseña <b>admin123</b>).</p>`}
    </form>`);
  $("#switch").onclick = () => loginModal(reg ? "login" : "register");
  $("#auth-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      const r = await api(reg ? "/register" : "/login", { method: "POST", body: f });
      setSession(r.token, r.user); closeModal(); toast(`Hola, ${r.user.name}.`, "ok");
      location.hash = r.user.role === "admin" ? "#/admin/resumen" : "#/mercado"; route();
    } catch (err) { fail(err); }
  };
}

/* ---------- tarjetas ---------- */
function tazoCard(t, ctx = "market") {
  const rk = RAR[t.rarity];
  const mine = t.mine, u = state.user;
  let price = "";
  if (t.for_sale) price = `<div class="price">${money(t.price)}</div>`;
  else if (ctx === "mine") price = `<div class="price"><small>Precio de salida ${money(t.base_price)}</small></div>`;
  let actions = `<button class="ghost small" data-hist="${t.id}">Ver historial</button>`;
  if (ctx === "market" && t.for_sale && !mine) {
    actions = u && u.role === "comprador"
      ? `<button class="small" data-buy="${t.id}" data-price="${t.price}">Comprar</button>` + actions
      : u ? actions : `<button class="small" data-login>Entra para comprar</button>` + actions;
  }
  if (mine && t.for_sale) actions = `<button class="ghost small" data-unlist="${t.id}">Quitar de la venta</button>` + actions;
  if (mine && !t.for_sale) actions = `<button class="small" data-sell="${t.id}">Vender</button>` + actions;
  const prev = t.previous_owner ? `Dueño anterior: <b>${esc(t.previous_owner_name)}</b>` : "Nunca ha cambiado de dueño";
  return `<article class="card tazo">
    ${coin(t)}
    <h3>${esc(t.name)}</h3>
    <div class="meta">${esc(t.id)} · ${esc(t.series)}</div>
    <div class="row" style="justify-content:center"><span class="pill ${rk}">${esc(t.rarity)}</span>
      ${t.for_sale ? `<span class="pill ${t.sale_kind === "reventa" ? "resale" : "primary"}">${t.sale_kind === "reventa" ? "Reventa" : "Venta del mercado"}</span>` : ""}</div>
    ${price}
    ${ctx === "market" ? `<div class="prev">${t.sale_kind === "reventa" ? `Vendedor: <b>${esc(t.owner_name)}</b><br>` : ""}${prev}</div>` : `<div class="prev">${prev}</div>`}
    <div class="actions">${actions}</div></article>`;
}

function wireCards(root, reload) {
  wireCoins(root);
  root.querySelectorAll("[data-hist]").forEach((b) => (b.onclick = () => showHistory(b.dataset.hist)));
  root.querySelectorAll("[data-login]").forEach((b) => (b.onclick = () => loginModal()));
  root.querySelectorAll("[data-buy]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`¿Comprar ${b.dataset.buy} por ${money(b.dataset.price)}?`)) return;
    b.disabled = true; b.textContent = "Registrando en la cadena…"; b.classList.add("mining");
    try { const r = await api(`/tazos/${b.dataset.buy}/buy`, { method: "POST" }); toast(`Compraste ${r.tazo.name}. Quedó en el bloque #${r.block.index}.`, "ok"); await refreshBalance(); }
    catch (e) { fail(e); }
    reload();
  }));
  root.querySelectorAll("[data-sell]").forEach((b) => (b.onclick = () => sellModal(b.dataset.sell, reload)));
  root.querySelectorAll("[data-unlist]").forEach((b) => (b.onclick = async () => {
    try { await api(`/tazos/${b.dataset.unlist}/listing`, { method: "DELETE" }); toast("Quitaste el tazo de la venta.", "ok"); } catch (e) { fail(e); }
    reload();
  }));
}

function sellModal(tid, reload) {
  openModal(`<h2 id="modal-title">Poner ${esc(tid)} a la venta</h2>
    <form class="form" id="sell-form"><label>Precio en pesos<input name="price" type="number" step="0.01" min="0.01" required></label>
    <button>Publicar</button><p class="note">Otros compradores lo verán en el mercado como reventa y quedará tu nombre como dueño anterior cuando lo compren.</p></form>`);
  $("#sell-form").onsubmit = async (e) => {
    e.preventDefault();
    try { await api(`/tazos/${tid}/listing`, { method: "POST", body: { price: parseFloat(new FormData(e.target).get("price")) } }); closeModal(); toast("Tazo publicado.", "ok"); }
    catch (err) { fail(err); }
    reload();
  };
}

/* ---------- historial (trazabilidad) ---------- */
async function showHistory(tid) {
  try {
    const h = await api(`/tazos/${tid}/history`);
    const t = h.tazo, rk = RAR[t.rarity];
    const events = h.events.map((e) => {
      const title = e.type === "MINT" ? "Creado y puesto en el mercado"
        : `${esc(e.from_name)} → ${esc(e.to_name)} por ${money(e.price)}`;
      const sub = e.type === "TRANSFER" ? (e.kind === "reventa" ? "Reventa entre usuarios" : "Compra al mercado") : "Origen del tazo";
      return `<div class="link"><div class="rail">${disc(RCOL[rk], "#" + e.block, 46)}</div><div class="body">
        <b>${title}</b><div class="note">${sub} · ${when(e.when)} · bloque #${e.block}</div>
        <div class="hash">hash ${esc(short(e.hash))} · hash previo ${esc(short(e.prev_hash))} · nonce ${e.nonce}</div></div></div>`;
    }).join("");
    openModal(`<h2 id="modal-title">Trazabilidad de ${esc(t.name)}</h2>
      <p class="note">${esc(t.id)} · ${esc(t.series)} · dueño actual: <b>${esc(t.owner_name)}</b>${t.previous_owner ? ` · dueño anterior: <b>${esc(t.previous_owner_name)}</b>` : ""}</p>
      <div class="hero">${coin(t, 150, true)}</div>
      <div class="status ${h.integrity.valid ? "ok" : "bad"}">${h.integrity.valid ? "La cadena está íntegra: este historial es confiable." : `La cadena no coincide en el bloque #${h.integrity.failed_index}. No se puede confiar en este historial.`}</div>
      <div class="chain">${events}</div>`);
  } catch (e) { fail(e); }
}

/* ---------- vistas ---------- */
async function viewMarket() {
  main.innerHTML = `<h1>Tazos a la venta</h1><p class="lead">Compra tazos nuevos del mercado o tazos que otros coleccionistas revenden. Cada compra queda registrada en la cadena de bloques.</p>
    <form class="toolbar" id="filters" role="search">
      <input type="search" name="q" placeholder="Buscar por nombre, serie o código" aria-label="Buscar">
      <label>Rareza<select name="rarity"><option value="">Todas</option><option>común</option><option>raro</option><option>épico</option><option>legendario</option></select></label>
      <label>Tipo de venta<select name="kind"><option value="">Todas</option><option value="primaria">Del mercado</option><option value="reventa">Reventa</option></select></label>
      <label>Ordenar<select name="sort"><option value="reciente">Más recientes</option><option value="precio_asc">Precio: menor a mayor</option><option value="precio_desc">Precio: mayor a menor</option><option value="nombre">Nombre</option></select></label>
    </form><div id="list" class="grid" aria-live="polite"></div>`;
  const form = $("#filters");
  const load = async () => {
    const qs = new URLSearchParams(new FormData(form)).toString();
    try {
      const { items } = await api("/market?" + qs);
      $("#list").outerHTML = `<div id="list" class="${items.length ? "grid" : ""}" aria-live="polite">${items.length ? items.map((t) => tazoCard(t)).join("") : '<div class="empty">No hay tazos con esos filtros. Prueba quitar alguno.</div>'}</div>`;
      wireCards($("#list"), load);
    } catch (e) { fail(e); }
  };
  form.addEventListener("input", load); form.addEventListener("submit", (e) => e.preventDefault());
  load();
}

async function viewCollection() {
  if (!state.user || state.user.role !== "comprador") { main.innerHTML = '<div class="empty">Entra con una cuenta de comprador para ver tu colección.</div>'; return; }
  const load = async () => {
    try {
      const d = await api("/my/collection");
      const act = d.activity.length ? `<div class="tablewrap"><table><thead><tr><th>Fecha</th><th>Movimiento</th><th>Tazo</th><th>Con</th><th class="num">Precio</th><th class="num">Bloque</th></tr></thead><tbody>${d.activity.map((a) =>
        `<tr><td>${when(a.when)}</td><td>${a.action === "compra" ? "Compra" : "Venta"}</td><td>${esc(a.tazo_name)} <span class="note">${esc(a.tazo_id)}</span></td><td>${esc(a.counterparty)}</td><td class="num ${a.action === "compra" ? "neg" : "pos"}">${a.action === "compra" ? "−" : "+"}${money(a.price)}</td><td class="num">#${a.block}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">Aún no tienes movimientos.</div>';
      main.innerHTML = `<h1>Mi colección</h1><p class="lead">Tienes ${d.items.length} tazos y ${money(d.balance)} de saldo.</p>
        <div id="mine" class="${d.items.length ? "grid" : ""}">${d.items.length ? d.items.map((t) => tazoCard(t, "mine")).join("") : '<div class="empty">Todavía no tienes tazos. Ve al <a href="#/mercado">mercado</a> y compra el primero.</div>'}</div>
        <h2 style="margin-top:32px">Mis compras y ventas</h2>${act}`;
      wireCards(main, async () => { await refreshBalance(); load(); });
    } catch (e) { fail(e); }
  };
  load();
}

function bars(days) {
  if (!days.length) return '<div class="empty">Aún no hay ventas.</div>';
  const max = Math.max(...days.map((d) => d.ventas), 1);
  return `<div class="bars" role="img" aria-label="Ventas por día">${days.map((d) =>
    `<div class="col"><b>${d.ventas}</b><div class="stack" style="height:${(d.ventas / max) * 120}px"><i style="height:${(d.primarias / d.ventas) * 100}%;background:var(--accent)"></i><i style="height:${(d.reventas / d.ventas) * 100}%;background:var(--warn)"></i></div><small>${esc(d.day.slice(5))}</small></div>`).join("")}</div>
    <div class="legend"><span><i style="background:var(--accent)"></i>Compras al mercado</span><span><i style="background:var(--warn)"></i>Reventas</span></div>`;
}

async function viewAdmin(tab) {
  if (!state.user || state.user.role !== "admin") { main.innerHTML = '<div class="empty">Esta sección es solo para el administrador. Entra con la cuenta <b>admin</b>.</div>'; return; }
  const tabs = [["resumen", "Resumen"], ["personas", "Compradores y revendedores"], ["inventario", "Inventario"], ["integridad", "Pruebas de integridad"]];
  const head = `<h1>Panel del administrador</h1><p class="lead">Quién compra, quién revende y cuánto se mueve en el mercado.</p>
    <nav class="tabs" aria-label="Secciones del panel">${tabs.map(([k, t]) => `<a href="#/admin/${k}" ${k === tab ? 'aria-current="page"' : ""}>${t}</a>`).join("")}</nav><div id="tab"></div>`;
  main.innerHTML = head;
  const box = $("#tab");
  try {
    if (tab === "resumen") {
      const a = await api("/admin/analytics"), k = a.kpis;
      box.innerHTML = `<div class="kpis">${[["Ventas", k.ventas], ["Volumen", money(k.volumen)], ["Reventas", `${k.reventas} (${k.pct_reventa}%)`], ["Tazos activos", k.tazos], ["En venta ahora", k.en_venta], ["Compradores", k.usuarios], ["Bloques", k.bloques]].map(([l, v]) => `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("")}</div>
        <div class="two"><section class="card"><h2>Ventas por día</h2>${bars(a.by_day)}</section>
        <section class="card"><h2>Tazos que más cambian de dueño</h2>${a.most_traded.length ? `<table><tbody>${a.most_traded.map((m) => `<tr><td>${esc(m.name)} <span class="note">${esc(m.tazo_id)}</span></td><td class="num">${m.transferencias} ${m.transferencias === 1 ? "venta" : "ventas"}</td><td class="num"><button class="ghost small" data-hist="${m.tazo_id}">Historial</button></td></tr>`).join("")}</tbody></table>` : '<div class="empty">Sin datos todavía.</div>'}</section></div>
        <section class="card"><h2>Últimos movimientos</h2><div class="tablewrap"><table><tbody>${a.recent.map((r) => `<tr><td class="note">#${r.block}</td><td>${esc(r.text)}</td><td><span class="pill ${r.kind === "reventa" ? "resale" : "primary"}">${r.kind === "reventa" ? "Reventa" : "Mercado"}</span></td><td class="num">${money(r.price)}</td></tr>`).join("")}</tbody></table></div></section>`;
    } else if (tab === "personas") {
      const a = await api("/admin/analytics");
      box.innerHTML = `<div class="two"><section class="card"><h2>Quién compra</h2><div class="tablewrap"><table><thead><tr><th>Comprador</th><th class="num">Compras</th><th class="num">Gastado</th><th>¿Revende?</th></tr></thead><tbody>${a.buyers.map((b) =>
        `<tr><td>${esc(b.name)}</td><td class="num">${b.compras}</td><td class="num">${money(b.gastado)}</td><td>${b.reventa ? `<span class="pill resale">Sí, ${b.ventas}</span>` : '<span class="note">No</span>'}</td></tr>`).join("")}</tbody></table></div></section>
        <section class="card"><h2>Quién revende</h2>${a.resellers.length ? `<div class="tablewrap"><table><thead><tr><th>Revendedor</th><th class="num">Ventas</th><th class="num">Ingresos</th><th class="num">Ganancia</th></tr></thead><tbody>${a.resellers.map((r) =>
        `<tr><td>${esc(r.name)}</td><td class="num">${r.ventas}</td><td class="num">${money(r.ingresos)}</td><td class="num ${r.ganancia >= 0 ? "pos" : "neg"}">${r.ganancia >= 0 ? "+" : "−"}${money(Math.abs(r.ganancia))}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">Nadie ha revendido todavía.</div>'}</section></div>
        <section class="card"><h2>Reventas con mayor ganancia o pérdida</h2><div class="tablewrap"><table><thead><tr><th>Tazo</th><th>Vendedor</th><th class="num">Lo compró en</th><th class="num">Lo vendió en</th><th class="num">Diferencia</th><th></th></tr></thead><tbody>${a.flips.map((f) =>
        `<tr><td>${esc(f.tazo_name)} <span class="note">${esc(f.tazo_id)}</span></td><td>${esc(f.seller_name)}</td><td class="num">${money(f.bought_for)}</td><td class="num">${money(f.sold_for)}</td><td class="num ${f.profit >= 0 ? "pos" : "neg"}">${f.profit >= 0 ? "+" : "−"}${money(Math.abs(f.profit))}</td><td><button class="ghost small" data-hist="${f.tazo_id}">Historial</button></td></tr>`).join("") || '<tr><td colspan="6" class="note">Sin reventas.</td></tr>'}</tbody></table></div></section>`;
    } else if (tab === "inventario") {
      const { items } = await api("/admin/inventory");
      box.innerHTML = `<div class="row" style="justify-content:space-between;margin-bottom:14px"><p class="note" style="margin:0">${items.length} tazos registrados.</p><button id="new-tazo">Crear tazo</button></div>
        <div class="card tablewrap"><table><thead><tr><th>Tazo</th><th>Rareza</th><th>Dueño</th><th>Estado</th><th class="num">Precio</th><th></th></tr></thead><tbody>${items.map((t) =>
        `<tr><td>${esc(t.name)} <span class="note">${esc(t.id)}</span></td><td><span class="pill ${RAR[t.rarity]}">${esc(t.rarity)}</span></td><td>${esc(t.owner_name)}</td><td>${t.status === "retirado" ? "Retirado" : t.for_sale ? "A la venta" : "Guardado"}</td><td class="num">${t.price ? money(t.price) : "—"}</td>
        <td class="num"><button class="ghost small" data-hist="${t.id}">Historial</button> <button class="ghost small" data-img="${t.id}">Imagen</button> ${t.status === "activo" ? `<button class="danger small" data-retire="${t.id}">Retirar</button>` : ""}</td></tr>`).join("")}</tbody></table></div>`;
      $("#new-tazo").onclick = newTazoModal;
      box.querySelectorAll("[data-img]").forEach((b) => (b.onclick = () => imageModal(items.find((t) => t.id === b.dataset.img))));
      box.querySelectorAll("[data-retire]").forEach((b) => (b.onclick = async () => {
        if (!confirm(`¿Retirar ${b.dataset.retire}? Dejará de poder comprarse y quedará registrado en la cadena.`)) return;
        try { await api(`/admin/tazos/${b.dataset.retire}`, { method: "DELETE" }); toast("Tazo retirado.", "ok"); } catch (e) { fail(e); }
        route();
      }));
    } else {
      const c = await api("/chain"), v = c.integrity;
      box.innerHTML = `<div class="status ${v.valid ? "ok" : "bad"}">${v.valid ? `Cadena íntegra: ${v.blocks} bloques verificados.` : `La cadena no coincide en el bloque #${v.failed_index}. ${esc(v.reason)} Mientras no se restaure, las compras se cancelan.`}</div>
        <section class="card" style="margin-bottom:18px"><h2>Probar qué pasa si alguien modifica un bloque</h2>
        <p class="note">Esto edita el texto de un bloque sin recalcular su hash, como si alguien tocara el JSON a mano. Verás que la app sigue funcionando pero cancela las compras.</p>
        <form class="row" id="tamper"><label>Número de bloque<input name="index" type="number" min="0" max="${v.blocks - 1}" value="${Math.min(20, v.blocks - 1)}" required></label>
        <label style="flex:1">Texto nuevo<input name="text" value="[TRANSFER] Tazo TZ-001 TRANSFERIDO DE: Ana A: Alguien más" required></label>
        <button class="danger">Alterar bloque</button><button type="button" class="ghost" id="restore">Deshacer alteración</button></form></section>
        <section class="card"><h2>Bloques</h2><div class="blocks">${c.blocks.slice().reverse().slice(0, 40).map((b) => blockHtml(b, v)).join("")}</div></section>`;
      $("#tamper").onsubmit = async (e) => { e.preventDefault(); const f = new FormData(e.target); try { await api("/admin/demo/tamper", { method: "POST", body: { index: +f.get("index"), text: f.get("text") } }); toast("Bloque alterado. Revisa el estado de la cadena.", "bad"); } catch (er) { fail(er); } route(); };
      $("#restore").onclick = async () => { try { await api("/admin/demo/restore", { method: "POST" }); toast("Alteración deshecha.", "ok"); } catch (er) { fail(er); } route(); };
    }
    wireCards(box, route);
  } catch (e) { fail(e); }
}

function blockHtml(b, v) {
  const bad = !v.valid && v.failed_index === b.index;
  return `<div class="block ${bad ? "bad" : ""}"><header><span>Bloque #${b.index}${bad ? " — no coincide" : ""}</span><span class="note">${when(b.timestamp)}</span></header>
    <div>${esc(b.data)}</div><div class="hash">hash <span class="${bad ? "" : "hot"}">${esc(b.hash)}</span></div><div class="hash">hash previo ${esc(b.prev_hash)} · nonce ${b.nonce}</div>
    <details class="jsonview"><summary>Ver bloque en JSON</summary><pre>${esc(JSON.stringify(b, null, 2))}</pre></details></div>`;
}

// Recorta al centro en cuadrado y reduce a 512 px: la ficha es redonda y así pesa poco.
function squareImage(file, size = 512) {
  return new Promise((resolve, reject) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const c = document.createElement("canvas"); c.width = c.height = size;
      const m = Math.min(img.width, img.height);
      c.getContext("2d").drawImage(img, (img.width - m) / 2, (img.height - m) / 2, m, m, 0, 0, size, size);
      URL.revokeObjectURL(url); resolve(c.toDataURL("image/webp", 0.9));
    };
    img.onerror = () => reject(new Error("No se pudo leer esa imagen. Usa PNG, JPG, WEBP o GIF."));
    img.src = url;
  });
}

function imageModal(t) {
  openModal(`<h2 id="modal-title">Imagen de ${esc(t.name)}</h2>
    <div class="imgrow"><div id="preview">${coin(t, 140, true)}</div>
    <form class="form" id="img-form"><label>Elige una imagen<input name="file" type="file" accept="image/png,image/jpeg,image/webp,image/gif" required></label>
    <button>Guardar imagen</button>${t.image ? '<button type="button" class="ghost" id="img-remove">Quitar imagen</button>' : ""}
    <p class="note">Se recorta en cuadrado desde el centro y se muestra en la cara frontal de la ficha. No modifica la cadena de bloques.</p></form></div>`);
  const input = $("#img-form [name=file]");
  input.onchange = () => { const f = input.files[0]; if (f) $("#preview").innerHTML = coin({ ...t, image: URL.createObjectURL(f) }, 140, true); };
  $("#img-form").onsubmit = async (e) => {
    e.preventDefault();
    try { await api(`/admin/tazos/${t.id}/image`, { method: "POST", body: { data: await squareImage(input.files[0]) } }); closeModal(); toast("Imagen actualizada.", "ok"); route(); }
    catch (er) { fail(er); }
  };
  $("#img-remove")?.addEventListener("click", async () => { try { await api(`/admin/tazos/${t.id}/image`, { method: "DELETE" }); closeModal(); toast("Imagen quitada.", "ok"); route(); } catch (er) { fail(er); } });
}

function newTazoModal() {
  openModal(`<h2 id="modal-title">Crear un tazo nuevo</h2><form class="form" id="nt">
    <label>Nombre<input name="name" required maxlength="40"></label><label>Serie<input name="series" required maxlength="30"></label>
    <label>Rareza<select name="rarity"><option>común</option><option>raro</option><option>épico</option><option>legendario</option></select></label>
    <label>Precio de salida<input name="price" type="number" step="0.01" min="0.01" required></label>
    <label>Color<input name="color" type="color" value="#6d5bd0"></label>
    <label>Imagen (opcional)<input name="image" type="file" accept="image/png,image/jpeg,image/webp,image/gif"></label><button>Crear y registrar en la cadena</button></form>`);
  $("#nt").onsubmit = async (e) => {
    e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); const file = f.image; delete f.image; f.price = parseFloat(f.price);
    try {
      const t = await api("/admin/tazos", { method: "POST", body: f });
      if (file && file.size) await api(`/admin/tazos/${t.id}/image`, { method: "POST", body: { data: await squareImage(file) } });
      closeModal(); toast(`Creaste ${t.id}.`, "ok"); route();
    } catch (er) { fail(er); }
  };
}

/* ---------- laboratorio de minado ---------- */
const miningRuns = [];
const zerosHtml = (h, d) => `<span class="zeros">${esc(h.slice(0, d))}</span>${esc(h.slice(d))}`;
const fmtTime = (sec) => (sec < 1 ? `${Math.round(sec * 1000)} ms` : `${sec.toFixed(2)} s`);
const fmtNum = (n) => Number(n).toLocaleString("es-MX", { maximumFractionDigits: 0 });

function miningLab(blocks) {
  return `<section class="card lab" aria-labelledby="lab-title"><h2 id="lab-title">Laboratorio de minado</h2>
    <p class="note">Minar es probar números (el <b>nonce</b>) hasta que el hash del bloque empiece con ceros. La <b>dificultad</b> es cuántos ceros se piden: cada cero extra hace que se necesite unas 16 veces más trabajo. Es un bloque de práctica: <b>no se guarda en la cadena</b>.</p>
    <form class="row" id="mine-form">
      <label style="flex:1;min-width:240px">Bloque a minar<select name="block_index" id="mine-block"><option value="">Bloque nuevo de práctica (el siguiente de la cadena)</option>${blocks.map((b) => `<option value="${b.index}">Bloque #${b.index} — ${esc(b.data.length > 46 ? b.data.slice(0, 46) + "…" : b.data)}</option>`).join("")}</select></label>
      <label>Dificultad<select name="difficulty">
        <option value="1">1 cero (instantáneo)</option><option value="2">2 ceros</option><option value="3">3 ceros</option>
        <option value="4" selected>4 ceros (la que usa el mercado)</option><option value="5">5 ceros (≈ segundos)</option><option value="6">6 ceros (puede tardar medio minuto)</option></select></label>
      <label style="flex:1;min-width:220px">Texto del bloque<input name="data" value="[PRACTICA] Bloque de prueba de minado" maxlength="200" required></label>
      <button id="mine-btn">Minar bloque</button></form>
    <div id="mine-out" aria-live="polite"></div></section>`;
}

function mineResult(r) {
  const b = r.block;
  return `<div class="status ${r.verified ? "ok" : "bad"}">${r.verified ? "Bloque minado. Se recalculó el hash y coincide, y cumple la dificultad." : "El hash no cumple la dificultad."}</div>
    <div class="kpis"><div class="kpi"><b>${fmtTime(r.seconds)}</b><span>Tiempo que tardó</span></div>
      <div class="kpi"><b>${fmtNum(r.attempts)}</b><span>Intentos (nonce ${fmtNum(b.nonce)})</span></div>
      <div class="kpi"><b>${r.hashes_per_second ? fmtNum(r.hashes_per_second / 1000) + " kH/s" : "—"}</b><span>Velocidad</span></div>
      <div class="kpi"><b>~${fmtNum(r.expected_attempts)}</b><span>Intentos esperados con ${b.difficulty} ${b.difficulty === 1 ? "cero" : "ceros"}</span></div></div>
    ${compareHtml(r)}
    <h3>Hash encontrado</h3><div class="hash big">${zerosHtml(b.hash, b.difficulty)}</div>
    <h3 style="margin-top:14px">Lo que quedó guardado en el bloque</h3>
    <pre class="jsonpre">${esc(JSON.stringify(b, null, 2))}</pre>`;
}

function compareHtml(r) {
  if (!r.original) return "";
  const o = r.original, b = r.block;
  const verdict = !r.changed
    ? `<div class="status ok">Salió exactamente el mismo hash y nonce que ya tenía el bloque #${b.index}. Minar es determinista: con los mismos datos y la misma dificultad siempre se llega al mismo resultado, y por eso la cadena no se rompe.</div>`
    : `<div class="status bad">El hash cambió. En una cadena real, ${r.next_block ? `el bloque #${r.next_block.block} guarda como hash previo <span class="hash">${esc(short(r.next_block.prev_hash))}</span> (el original) y ya no coincidiría: la cadena se rompería desde el bloque #${r.next_block.block}` : "este es el último bloque, pero el siguiente que se agregue ya apuntaría a un hash distinto"}. Por eso aquí no se guardó nada.</div>`;
  return `<h3>Comparación con el bloque #${b.index} original</h3><div class="tablewrap"><table><thead><tr><th></th><th>Original</th><th>Re-minado</th></tr></thead><tbody>
    <tr><td>Dificultad</td><td>${o.difficulty}</td><td>${b.difficulty}</td></tr>
    <tr><td>Nonce</td><td class="num">${fmtNum(o.nonce)}</td><td class="num">${fmtNum(b.nonce)}</td></tr>
    <tr><td>Hash</td><td class="hash">${zerosHtml(o.hash, o.difficulty)}</td><td class="hash">${zerosHtml(b.hash, b.difficulty)}</td></tr></tbody></table></div>${verdict}`;
}

function runsTable() {
  if (!miningRuns.length) return "";
  return `<h3 style="margin-top:18px">Tus pruebas en esta sesión</h3><div class="tablewrap"><table><thead><tr><th>Prueba</th><th>Bloque</th><th class="num">Dificultad</th><th class="num">Tiempo</th><th class="num">Intentos</th><th>Hash</th></tr></thead><tbody>${miningRuns.map((m, i) =>
    `<tr><td>${i + 1}</td><td>${m.bi === null || m.bi === undefined ? "Nuevo" : "#" + m.bi}</td><td class="num">${m.d}</td><td class="num">${fmtTime(m.seconds)}</td><td class="num">${fmtNum(m.attempts)}</td><td class="hash">${esc(m.hash.slice(0, 16))}…</td></tr>`).join("")}</tbody></table></div>`;
}

function wireMining(root, blocks = []) {
  const form = $("#mine-form", root), out = $("#mine-out", root), btn = $("#mine-btn", root);
  if (!form) return;
  const sel = $("#mine-block", root);
  sel.addEventListener("change", () => {
    const blk = blocks.find((x) => String(x.index) === sel.value);
    form.elements.data.value = blk ? blk.data : "[PRACTICA] Bloque de prueba de minado";
    if (blk) form.elements.difficulty.value = String(Math.min(blk.difficulty, 6));
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form), d = +f.get("difficulty");
    const bi = f.get("block_index") === "" ? null : +f.get("block_index");
    btn.disabled = true; btn.textContent = "Minando…";
    const t0 = performance.now();
    out.innerHTML = `<p class="status ok mining" id="timer">Minando con ${d} ${d === 1 ? "cero" : "ceros"}… 0.0 s</p>`;
    const tick = setInterval(() => { const el = $("#timer"); if (el) el.textContent = `Minando con ${d} ${d === 1 ? "cero" : "ceros"}… ${((performance.now() - t0) / 1000).toFixed(1)} s`; }, 100);
    try {
      const r = await api("/mine", { method: "POST", body: { difficulty: d, data: f.get("data"), block_index: bi } });
      miningRuns.push({ d, bi, seconds: r.seconds, attempts: r.attempts, hash: r.block.hash });
      out.innerHTML = mineResult(r) + runsTable();
    } catch (er) { out.innerHTML = ""; fail(er); }
    clearInterval(tick); btn.disabled = false; btn.textContent = "Minar bloque";
  });
  if (miningRuns.length) out.innerHTML = runsTable();
}

async function viewChain() {
  try {
    const c = await api("/chain"), v = c.integrity;
    main.innerHTML = `<h1>Cadena de bloques</h1><p class="lead">Cada bloque guarda el hash del anterior. Si alguien cambia un dato, el hash deja de coincidir y las operaciones se cancelan. Dificultad de minado: ${c.difficulty} ceros.</p>
      <div class="status ${v.valid ? "ok" : "bad"}">${v.valid ? `Cadena íntegra: ${v.blocks} bloques verificados.` : `La cadena no coincide en el bloque #${v.failed_index}. ${esc(v.reason)}`}</div>
      ${miningLab(c.blocks)}
      <h2 style="margin:26px 0 12px">Bloques de la cadena</h2>
      <div class="blocks">${c.blocks.slice().reverse().slice(0, 60).map((b) => blockHtml(b, v)).join("")}</div>`;
    wireMining(main, c.blocks);
  } catch (e) { fail(e); }
}

/* ---------- rutas ---------- */
function route() {
  const h = location.hash || "#/mercado";
  closeModal(); renderChrome();
  if (h.startsWith("#/coleccion")) viewCollection();
  else if (h.startsWith("#/admin")) viewAdmin(h.split("/")[2] || "resumen");
  else if (h.startsWith("#/cadena")) viewChain();
  else viewMarket();
}
window.addEventListener("hashchange", route);
restore().then(route);
