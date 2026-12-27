/*
 * Moon Gift Web UI — JavaScript murni, tanpa framework.
 *
 * Semua komunikasi memakai 10 endpoint final:
 *   GET  /api/health, GET /api/status
 *   GET/PUT /api/settings
 *   GET  /api/resources/{resource}
 *   POST /api/actions/{action}
 *   GET  /api/website/zip, POST /api/website/unzip
 *   POST /api/moonapi/{action}
 *   WS   /ws/events
 */
(() => {
  "use strict";
  const TOKEN = window.__MOON_GIFT_TOKEN__ || "";
  const THEME_KEY = "moon-gift-theme";
  const $ = (id) => document.getElementById(id);

  async function api(path, options = {}) {
    const isForm = typeof FormData !== "undefined" && options.body instanceof FormData;
    const headers = { ...(isForm ? {} : { "Content-Type": "application/json" }), ...(options.headers || {}) };
    if (TOKEN) headers["X-API-Token"] = TOKEN;
    const res = await fetch(path, { ...options, headers });
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
    if (!res.ok) {
      const message = (data && (data.error?.message || data.detail?.error?.message || data.detail?.message || data.detail)) || res.statusText;
      throw new Error(typeof message === "string" ? message : JSON.stringify(message));
    }
    return data;
  }
  const qs = (params = {}) => {
    const s = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") s.set(k, v); });
    const out = s.toString();
    return out ? `?${out}` : "";
  };
  const resource = (name, params) => api(`/api/resources/${encodeURIComponent(name)}${qs(params)}`);
  const action = (name, body = {}) => api(`/api/actions/${encodeURIComponent(name)}`, { method: "POST", body: JSON.stringify(body || {}) });
  const actionForm = (name, formData) => api(`/api/actions/${encodeURIComponent(name)}`, { method: "POST", body: formData });

  const esc = (v) => { const d = document.createElement("div"); d.textContent = v == null ? "" : String(v); return d.innerHTML; };

  const TABS = [
    { id: "dashboard", label: "Dashboard", sub: "Pantau engine, koneksi RCON, MoonAPI, dan aktivitas gift.", icon: "M3 13h8V3H3zm0 8h8v-6H3zm10 0h8V11h-8zm0-18v6h8V3z" },
    { id: "rules", label: "Rules", sub: "Tentukan command Minecraft yang dijalankan untuk setiap gift.", icon: "M4 6h16M4 12h16M4 18h10" },
    { id: "gifts", label: "Katalog gift", sub: "Daftar gift TikTok yang bisa dipakai sebagai pemicu rule.", icon: "M20 12v9H4v-9M2 7h20v5H2zM12 21V7M12 7H7.5a2.5 2.5 0 110-5C11 2 12 7 12 7zm0 0h4.5a2.5 2.5 0 100-5C13 2 12 7 12 7z" },
    { id: "simulator", label: "Simulator", sub: "Uji rule tanpa perlu live. Gift dikirim langsung ke engine.", icon: "M6 4l14 8-14 8z" },
    { id: "livechat", label: "Live chat", sub: "Pesan penonton TikTok Live yang masuk secara realtime.", icon: "M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z" },
    { id: "music", label: "Music changer", sub: "Ganti musik latar Minecraft lewat command playsound.", icon: "M9 18V5l12-2v13M9 18a3 3 0 11-6 0 3 3 0 016 0zm12-2a3 3 0 11-6 0 3 3 0 016 0z" },
    { id: "soundboard", label: "Soundboard", sub: "Efek suara cepat yang bisa diputar manual atau dipicu gift.", icon: "M11 5L6 9H2v6h4l5 4V5zm8.07 1.93a7 7 0 010 10.14M16.5 8.5a4 4 0 010 7" },
    { id: "website", label: "Dashboard user", sub: "Lihat, kelola, dan ganti dashboard user aktif tanpa keluar dari panel.", icon: "M3 5a2 2 0 012-2h14a2 2 0 012 2v14a2 2 0 01-2 2H5a2 2 0 01-2-2zm0 4h18M8 6.5h.01M11 6.5h.01" },
    { id: "logs", label: "Live feed", sub: "Event gift dan hasil command secara realtime.", icon: "M3 12h4l3-8 4 16 3-8h4" },
    { id: "settings", label: "Pengaturan", sub: "Semua konfigurasi data/settings.json termasuk RCON, MoonAPI, dan tema.", icon: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1" },
  ];
  const VARIABLES = ["{amount}", "{player}", "{count}", "{diamond}", "{gift}", "{username}"];
  const LOG_TYPES = { engine_status: "Engine", gift_event: "Gift", command_result: "Command", error: "Error", live_chat: "Chat", music_changed: "Musik", soundboard_played: "Soundboard" };

  let logs = [];
  let chats = [];
  let musicTracks = [];
  let editingTrack = null;
  let audioPlayer = null, audioInfo = null, lastPlayId = null;
  let giftOptionsLoaded = false;
  let giftsLoaded = false;
  let pendingAction = null;
  let currentTab = "dashboard";
  let currentSettings = null;
  let ws = null, wsTimer = null, shuttingDown = false;

  /* ---------- util ---------- */
  function toast(text, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = text;
    $("toasts").appendChild(el);
    setTimeout(() => el.remove(), kind === "error" ? 6000 : 3000);
  }
  async function run(btn, fn) {
    if (btn) btn.disabled = true;
    try { return await fn(); } catch (e) { toast(e.message, "error"); } finally { if (btn) btn.disabled = false; }
  }
  const clock = (ts) => { const d = new Date(ts); return isNaN(d) ? esc(ts ?? "") : d.toLocaleTimeString("id-ID", { hour12: false }); };
  function summarize(e) {
    const d = e.data || {};
    if (e.type === "gift_event") return `${d.username || "?"} mengirim ${d.repeat_count ?? d.quantity ?? 1}× ${d.gift_name || d.gift || "gift"}`;
    if (e.type === "command_result") return `${d.command || "command"} — ${d.status ?? d.success ?? ""}`;
    if (e.type === "engine_status") return `Status engine: ${d.status || JSON.stringify(d)}`;
    if (e.type === "live_chat") return `${d.username || "?"}: ${d.message || ""}`;
    if (e.type === "music_changed") return d.action === "stop" ? `Musik dihentikan${d.track ? ` (${d.track})` : ""}` : d.audio_url ? `Musik (file): ${d.track || ""}` : `Musik: ${d.track || d.sound} → ${d.command || ""}`;
    if (e.type === "soundboard_played") return `Soundboard ${d.name || d.id || ""} (${d.source || "manual"})`;
    return JSON.stringify(d);
  }
  const feedItem = (e) => `<li><span class="tag ${esc(e.type)}">${esc(LOG_TYPES[e.type] || e.type)}</span><span class="feed-text">${esc(summarize(e))}</span><time>${clock(e.timestamp)}</time></li>`;

  /* ---------- tema Light/Dark (tanpa flicker) ---------- */
  function currentTheme() { return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light"; }
  function updateThemeButton() {
    const dark = currentTheme() === "dark";
    if ($("theme-toggle-icon")) $("theme-toggle-icon").textContent = dark ? "☀️" : "🌙";
    if ($("theme-toggle-label")) $("theme-toggle-label").textContent = dark ? "Light Mode" : "Dark Mode";
  }
  function applyTheme(theme, { persistLocal = true, persistServer = false } = {}) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    if (persistLocal) { try { localStorage.setItem(THEME_KEY, next); } catch {} }
    updateThemeButton();
    if (persistServer) {
      api("/api/settings", { method: "PUT", body: JSON.stringify({ tema_dashboard: next }) })
        .then((saved) => { if (currentSettings) currentSettings.tema_dashboard = saved.tema_dashboard || next; })
        .catch((e) => toast(`Gagal menyimpan tema: ${e.message}`, "error"));
    }
  }
  function toggleTheme() { applyTheme(currentTheme() === "dark" ? "light" : "dark", { persistServer: true }); }

  /* ---------- pemutar audio browser ---------- */
  function audioSrc(url) {
    if (!TOKEN) return url;
    return `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(TOKEN)}`;
  }
  function stopAudio() {
    if (audioPlayer) { try { audioPlayer.pause(); } catch {} audioPlayer = null; }
    audioInfo = null;
    const bar = $("audio-bar"); if (bar) bar.hidden = true;
  }
  function playAudio(url, { playId = null, label = "Audio", volume = 1 } = {}) {
    if (playId && playId === lastPlayId) return;
    if (playId) lastPlayId = playId;
    stopAudio();
    const player = new Audio(audioSrc(url));
    player.volume = Math.max(0, Math.min(1, Number(volume) || 1));
    audioPlayer = player; audioInfo = { url, label };
    if ($("audio-bar")) { $("audio-bar").hidden = false; $("audio-label").textContent = `Memutar: ${label}`; }
    player.addEventListener("ended", () => { if (audioPlayer === player) stopAudio(); });
    player.play().catch((e) => toast(`Gagal memutar audio: ${e.message}`, "error"));
  }

  /* ---------- tabs ---------- */
  function setupTabs() {
    $("tabs").innerHTML = TABS.map((t) => `<button data-tab="${t.id}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${t.icon}"/></svg><span>${t.label}</span></button>`).join("");
    $("tabs").addEventListener("click", (e) => { const b = e.target.closest("button[data-tab]"); if (b) go(b.dataset.tab); });
    go("dashboard");
  }
  function go(id) {
    currentTab = id;
    const t = TABS.find((x) => x.id === id) || TABS[0];
    document.querySelectorAll("#tabs button").forEach((b) => {
      const on = b.dataset.tab === id;
      b.classList.toggle("active", on);
      on ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
    });
    document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${id}`));
    $("page-title").textContent = t.label;
    $("page-sub").textContent = t.sub;
    if (id === "dashboard") refreshStatus();
    if (id === "rules" || id === "gifts") { loadGiftOptions(); loadRules(); }
    if (id === "gifts" && !giftsLoaded) searchGifts();
    if (id === "livechat") loadLivechat();
    if (id === "music") loadMusic();
    if (id === "soundboard") loadSoundboard();
    if (id === "website") loadWebsite();
    if (id === "logs") refreshLogs();
    if (id === "settings") loadSettings().catch((e) => toast(e.message, "error"));
    window.scrollTo({ top: 0 });
  }

  /* ---------- dashboard ---------- */
  async function refreshStatus() {
    try {
      const data = await api("/api/status");
      const st = data.engine.status;
      $("engine-status").textContent = st;
      $("engine-status").className = `pill ${st}`;
      $("engine-user").textContent = data.engine.username ? `@${data.engine.username}` : "Belum ada akun terhubung";
      $("rcon-info").textContent = `${data.rcon.host}:${data.rcon.port}`;
      if (data.rcon.dry_run) {
        $("rcon-mode").textContent = "dry-run"; $("rcon-mode").className = "pill dry_run";
      } else if (data.rcon.connected) {
        $("rcon-mode").textContent = "connected"; $("rcon-mode").className = "pill live";
      } else {
        $("rcon-mode").textContent = "offline"; $("rcon-mode").className = "pill error";
      }
      const c = data.engine.counters || {};
      $("c-gifts").textContent = c.gifts_received ?? 0;
      $("c-sent").textContent = c.commands_sent ?? 0;
      $("c-failed").textContent = c.commands_failed ?? 0;
      $("c-failed").classList.toggle("bad", !!c.commands_failed);
      $("c-dropped").textContent = c.commands_dropped ?? 0;
      $("moon").className = "moon " + ({ live: "full", running: "full", error: "error", connecting: "half", starting: "half" }[st] || "new");
      if (data.moonapi && $("moonapi-status")) {
        const m = data.moonapi;
        $("moonapi-status").textContent = m.aktif ? `MoonAPI: aktif (${m.url_dasar})` : "MoonAPI: mock (nonaktif)";
        $("moonapi-status").className = `pill ${m.aktif ? "live" : "dry_run"}`;
      }
    } catch {
      $("engine-status").textContent = "error";
      $("engine-status").className = "pill error";
    }
  }
  function renderRecent() {
    const items = logs.filter((e) => e.type !== "engine_status").slice(-6).reverse();
    $("recent").innerHTML = items.map(feedItem).join("") || `<li class="empty">Belum ada event. Mulai engine atau jalankan simulator untuk melihat aktivitas.</li>`;
  }
  async function testMoonapiHealth() {
    const out = $("moonapi-result");
    const result = await api("/api/moonapi/health", { method: "POST", body: "{}" });
    if (out) { out.hidden = false; out.textContent = JSON.stringify(result, null, 2); }
    toast(result.mock ? "MoonAPI mode mock (aman)" : result.ok ? "MoonAPI sehat" : "MoonAPI belum terkonfigurasi");
  }

  /* ---------- rules ---------- */
  async function loadRules() {
    try {
      const rules = await resource("rules");
      $("rules-body").innerHTML = rules.map((r) => `
        <tr>
          <td>${esc(r.gift_name || r.gift_id)}</td>
          <td><code>${esc(r.command)}</code></td>
          <td class="num">×${esc(r.multiplier)}</td>
          <td class="num">${esc(r.cooldown_seconds)}s</td>
          <td><button class="switch ${r.enabled ? "on" : ""}" role="switch" aria-checked="${!!r.enabled}" aria-label="Aktifkan rule ${esc(r.gift_name || r.gift_id)}" data-toggle="${esc(r.id)}"><i></i></button></td>
          <td class="right"><button class="danger small" data-delete="${esc(r.id)}" data-name="${esc(r.gift_name || r.gift_id)}">Hapus</button></td>
        </tr>`).join("") || `<tr><td colspan="6" class="empty">Belum ada rule. Tambahkan rule pertama di atas.</td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }
  async function loadGiftOptions() {
    if (giftOptionsLoaded) return;
    try {
      const data = await resource("gifts", { limit: 1000 });
      $("gift-options").innerHTML = data.items.map((g) => `<option value="${esc(g.name)}"></option>`).join("");
      giftOptionsLoaded = true;
    } catch { /* katalog belum tersedia */ }
  }
  function updatePreview() {
    const cmd = $("rule-command").value || "";
    const mult = Number($("rule-multiplier").value) || 1;
    const qty = Number($("rule-minqty").value) || 1;
    const out = cmd.replaceAll("{amount}", 10 * mult * qty).replaceAll("{player}", "@p").replaceAll("{count}", qty)
      .replaceAll("{diamond}", 10).replaceAll("{gift}", $("rule-gift-name").value || "Gift").replaceAll("{username}", "user");
    $("rule-preview").innerHTML = `<span class="muted">Pratinjau</span><code>${esc(out || "/ ketik command untuk melihat hasilnya")}</code>`;
  }
  function previewMessage(text, error) {
    $("rule-preview").classList.toggle("error", !!error);
    $("rule-preview").textContent = text;
    setTimeout(() => { $("rule-preview").classList.remove("error"); updatePreview(); }, 2500);
  }

  /* ---------- gifts ---------- */
  async function searchGifts() {
    try {
      const data = await resource("gifts", { search: $("gift-search").value || "", limit: 100 });
      $("gifts-body").innerHTML = data.items.map((g) => `
        <tr><td>${esc(g.name)}</td><td class="num">${esc(g.id)}</td><td class="num">${esc(g.diamond_count ?? "—")}</td>
        <td class="right"><button class="small" data-use="${esc(g.name)}">Buat rule</button></td></tr>`).join("")
        || `<tr><td colspan="4" class="empty">Tidak ada gift yang cocok.</td></tr>`;
      giftsLoaded = true;
    } catch (e) { toast(e.message, "error"); }
  }

  /* ---------- live chat ---------- */
  const chatItem = (m) => `<li><span class="tag live_chat">Chat</span><span class="feed-text"><strong>${esc(m.username)}</strong> ${esc(m.message)}</span><time>${clock(m.timestamp)}</time></li>`;
  function renderChat() {
    $("chat-output").innerHTML = chats.slice().reverse().map(chatItem).join("") || `<li class="empty">Belum ada chat.</li>`;
  }
  async function loadLivechat() {
    try { chats = (await resource("livechat", { limit: 200 })).items || []; renderChat(); }
    catch (e) { toast(e.message, "error"); }
  }

  /* ---------- music ---------- */
  async function loadMusic() {
    try {
      const data = await resource("music");
      musicTracks = data.items || [];
      $("music-current").textContent = data.current ? `Sekarang: ${data.current}` : "Belum ada musik";
      $("music-body").innerHTML = musicTracks.map((t) => `
        <tr><td>${esc(t.label)}</td><td><code>${esc(t.id)}</code></td><td>${t.file ? `<span class="pill live">file</span> <code>${esc(t.file)}</code>` : `<code>${esc(t.sound)}</code>`}</td>
        <td class="muted">${esc(t.description || "")}</td>
        <td><button class="switch ${t.enabled ? "on" : ""}" role="switch" aria-checked="${!!t.enabled}" aria-label="Aktifkan ${esc(t.label)}" data-music-toggle="${esc(t.id)}"><i></i></button></td>
        <td class="right"><button class="small primary" data-music="${esc(t.id)}">Putar</button>
        <button class="small ghost" data-music-edit="${esc(t.id)}">Ubah</button>
        <button class="small danger" data-music-del="${esc(t.id)}" data-name="${esc(t.label)}">Hapus</button></td></tr>`).join("")
        || `<tr><td colspan="6" class="empty">Belum ada trek. Tambahkan lagu di atas.</td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }
  function resetMusicForm() {
    editingTrack = null;
    ["music-id", "music-label", "music-sound", "music-desc", "music-file"].forEach((id) => { $(id).value = ""; $(id).disabled = false; });
    $("btn-music-save").textContent = "Tambah trek"; $("btn-music-cancel").hidden = true;
  }

  /* ---------- soundboard ---------- */
  async function loadSoundboard() {
    try {
      const items = await resource("soundboard");
      $("soundboard-body").innerHTML = items.map((s) => `
        <tr><td>${esc(s.name)}</td><td>${s.file ? `<span class="pill live">file</span> <code>${esc(s.file)}</code>` : `<code>${esc(s.sound)}</code>`}</td><td class="num">${esc(s.volume)}</td><td class="num">${esc(s.pitch)}</td>
        <td>${esc(s.gift_name || "—")}</td>
        <td><button class="switch ${s.enabled ? "on" : ""}" role="switch" aria-checked="${!!s.enabled}" aria-label="Aktifkan ${esc(s.name)}" data-sound-toggle="${esc(s.id)}"><i></i></button></td>
        <td class="right"><button class="small primary" data-sound-play="${esc(s.id)}">Putar</button>
        <button class="small danger" data-sound-del="${esc(s.id)}" data-name="${esc(s.name)}">Hapus</button></td></tr>`).join("")
        || `<tr><td colspan="7" class="empty">Belum ada soundboard.</td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }

  /* ---------- website zip/unzip ---------- */
  async function downloadBlob(path, filename) {
    const headers = {};
    if (TOKEN) headers["X-API-Token"] = TOKEN;
    const res = await fetch(path, { headers });
    if (!res.ok) {
      let msg = res.statusText;
      try {
        const data = await res.json();
        msg = data.error?.message || data.detail?.message || data.detail || msg;
      } catch {}
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function renderSiteHistory(items) {
    $("site-history").innerHTML = items.map((d) => {
      const size = Number.isFinite(d.size) ? `${(d.size / 1024).toFixed(1)} KB` : "";
      const attrs = `data-id="${esc(d.id).replaceAll('"', "&quot;")}"`;
      return `<li><div><strong>${esc(d.label || d.id)}</strong><span class="muted">${size}</span></div>` +
        `<div class="site-actions"><button type="button" class="small" data-op="download" ${attrs}>Unduh</button>` +
        `<button type="button" class="small" data-op="activate" ${attrs}>Aktifkan</button>` +
        `<button type="button" class="small danger" data-op="delete" ${attrs}>Hapus</button></div></li>`;
    }).join("") || `<li class="muted">Belum ada dashboard lama.</li>`;
  }
  function reloadSitePreview() {
    const frame = $("site-preview");
    if (frame) frame.src = `/preview?v=${Date.now()}`;
  }
  async function loadWebsite() {
    if (!$("site-status")) return;
    reloadSitePreview();
    try {
      const data = await resource("website");
      renderSiteHistory(data.history || []);
      if (data.ready) {
        const shown = data.files.slice(0, 8).map(esc).join(", ") + (data.files.length > 8 ? ", …" : "");
        $("site-status").innerHTML = `<span class="pill live">aktif</span> ${esc(data.files.length)} file: <span class="mono">${shown}</span>`;
      } else {
        $("site-status").innerHTML = `<span class="pill dry_run">placeholder</span> Dashboard kustom belum diunggah — <code>/</code> masih menampilkan dashboard Moon Gift dan <code>/hub/</code> placeholder.`;
      }
      if ($("site-prompt")) $("site-prompt").value = data.prompt || "";
    } catch (e) {
      $("site-status").textContent = `Gagal memuat status website: ${e.message}`;
      $("site-history").innerHTML = `<li class="muted">Riwayat gagal dimuat.</li>`;
    }
  }

  /* ---------- logs ---------- */
  function renderLogs() {
    const filter = $("log-filter").value;
    const items = logs.filter((e) => !filter || e.type === filter).slice().reverse();
    $("log-count").textContent = `${items.length} event`;
    $("log-output").innerHTML = items.map(feedItem).join("") || `<li class="empty">Belum ada event.</li>`;
  }
  async function refreshLogs() {
    try { logs = (await resource("logs", { limit: 200 })).items; }
    catch (e) { $("log-output").innerHTML = `<li class="empty">Gagal memuat log: ${esc(e.message)}</li>`; return; }
    renderLogs(); renderRecent();
  }

  /* ---------- settings: render seluruh field schema ---------- */
  const SECRET_KEYS = new Set(["kata_sandi", "kunci_api"]);
  const READONLY_KEYS = new Set(["versi_skema"]);
  const GROUP_TITLES = {
    umum: "Umum & data",
    minecraft_rcon: "Minecraft RCON",
    server_web: "Web server",
    moonapi: "MoonAPI",
  };

  function fieldControl(path, value) {
    const leaf = path.split(".").pop();
    const id = `set-${path.replaceAll(".", "-")}`;
    if (leaf === "tema_dashboard") {
      return `<select id="${id}" data-path="${path}" data-kind="string">` +
        ["light", "dark"].map((t) => `<option value="${t}" ${value === t ? "selected" : ""}>${t}</option>`).join("") +
        `</select>`;
    }
    if (typeof value === "boolean") {
      return `<input id="${id}" class="switch" type="checkbox" role="switch" data-path="${path}" data-kind="bool" ${value ? "checked" : ""} />`;
    }
    if (typeof value === "number") {
      const ro = READONLY_KEYS.has(leaf) ? "readonly" : "";
      return `<input id="${id}" type="number" step="any" data-path="${path}" data-kind="number" value="${esc(value)}" ${ro} />`;
    }
    if (SECRET_KEYS.has(leaf)) {
      return `<input id="${id}" type="password" autocomplete="new-password" data-path="${path}" data-kind="secret" value="" placeholder="•••• (kosongkan jika tidak diubah)" />`;
    }
    const ro = READONLY_KEYS.has(leaf) ? "readonly" : "";
    return `<input id="${id}" type="text" data-path="${path}" data-kind="string" value="${esc(value ?? "")}" ${ro} />`;
  }

  let settingsGroup = "umum";
  const WORDS = { rcon: "RCON", api: "API", url: "URL", id: "ID", tiktok: "TikTok", minecraft: "Minecraft", moonapi: "MoonAPI" };
  function fieldLabel(key) {
    const text = key.split("_").map((w) => WORDS[w] || w).join(" ");
    return text.charAt(0).toUpperCase() + text.slice(1);
  }
  function showSettingsGroup(key) {
    settingsGroup = key;
    document.querySelectorAll("#settings-fields [data-group]").forEach((el) => { el.hidden = el.dataset.group !== key; });
    document.querySelectorAll("#settings-fields [data-go]").forEach((el) => { el.setAttribute("aria-pressed", String(el.dataset.go === key)); });
    $("moonapi-test").hidden = key !== "moonapi";
  }

  function renderSettings(settings) {
    const top = [];
    const groups = [];
    Object.entries(settings).forEach(([key, value]) => {
      if (value && typeof value === "object" && !Array.isArray(value)) groups.push({ key, fields: Object.entries(value) });
      else top.push([key, value]);
    });
    if (top.length) groups.unshift({ key: "umum", fields: top, top: true });
    const nav = groups.map((g) => `<button type="button" data-go="${esc(g.key)}">${esc(GROUP_TITLES[g.key] || fieldLabel(g.key))}</button>`).join("");
    const panels = groups.map((g) => `<div class="panel set-list" data-group="${esc(g.key)}">` + g.fields.map(([key, value]) => {
      const path = g.top ? key : `${g.key}.${key}`;
      return `<div class="set-row"><label for="set-${path.replaceAll(".", "-")}" title="${esc(path)}">${esc(fieldLabel(key))}</label>${fieldControl(path, value)}</div>`;
    }).join("") + `</div>`).join("");
    $("settings-fields").innerHTML = `<div class="set-nav">${nav}</div>${panels}`;
    document.querySelectorAll("#settings-fields [data-go]").forEach((el) => el.addEventListener("click", () => showSettingsGroup(el.dataset.go)));
    if (groups.length) showSettingsGroup(groups.some((g) => g.key === settingsGroup) ? settingsGroup : groups[0].key);
  }

  async function loadSettings() {
    currentSettings = await api("/api/settings");
    renderSettings(currentSettings);
  }

  function collectSettingsPatch() {
    const patch = {};
    document.querySelectorAll("#settings-fields [data-path]").forEach((el) => {
      const path = el.dataset.path;
      const kind = el.dataset.kind;
      let value;
      if (kind === "bool") value = el.checked;
      else if (kind === "number") { if (el.value === "") return; value = Number(el.value); }
      else {
        if (kind === "secret" && el.value === "") return;
        if (SECRET_KEYS.has(path.split(".").pop()) && el.value === "***") return;
        value = el.value;
      }
      const parts = path.split(".");
      let cursor = patch;
      for (let i = 0; i < parts.length - 1; i++) {
        cursor[parts[i]] = cursor[parts[i]] || {};
        cursor = cursor[parts[i]];
      }
      cursor[parts[parts.length - 1]] = value;
    });
    return patch;
  }

  /* ---------- websocket ---------- */
  function connectWS() {
    if (shuttingDown) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/events?token=${encodeURIComponent(TOKEN)}`);
    ws.onopen = () => { if (shuttingDown) return; $("conn").classList.add("on"); $("conn").lastElementChild.textContent = "Realtime tersambung"; };
    ws.onclose = () => {
      if (shuttingDown) return;
      $("conn").classList.remove("on"); $("conn").lastElementChild.textContent = "Menyambungkan ulang…"; wsTimer = setTimeout(connectWS, 3000);
    };
    ws.onmessage = (msg) => {
      let payload; try { payload = JSON.parse(msg.data); } catch { return; }
      if (payload.type === "ping") return;
      logs = [...logs, payload].slice(-500);
      renderRecent();
      if (payload.type === "live_chat") {
        chats = [...chats, payload.data || {}].slice(-200);
        if (currentTab === "livechat") renderChat();
      }
      const d = payload.data || {};
      if (payload.type === "music_changed") {
        if (d.action === "play" && d.audio_url) playAudio(d.audio_url, { playId: d.play_id, label: `Musik: ${d.track || "file"}` });
        if (d.action === "stop" && audioInfo && audioInfo.url.startsWith("/api/resources/music_audio")) stopAudio();
      }
      if (payload.type === "soundboard_played" && d.audio_url) {
        playAudio(d.audio_url, { playId: d.play_id, label: `Soundboard: ${d.name || d.id || "audio"}`, volume: d.volume ?? 1 });
      }
      if (payload.type === "music_changed" && currentTab === "music") loadMusic();
      if (currentTab === "logs") renderLogs();
      if (payload.type === "engine_status" || payload.type === "command_result") refreshStatus();
    };
  }

  /* ---------- events ---------- */
  function bind() {
    $("theme-toggle").addEventListener("click", toggleTheme);
    $("btn-refresh-status").addEventListener("click", refreshStatus);
    $("btn-start").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("engine.start", { username: $("username-input").value || null });
      toast("Engine dimulai"); refreshStatus();
    }));
    $("btn-stop").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("engine.stop"); toast("Engine dihentikan"); refreshStatus();
    }));
    $("btn-moonapi-health-dash").addEventListener("click", (e) => run(e.currentTarget, testMoonapiHealth));
    $("btn-moonapi-health").addEventListener("click", (e) => run(e.currentTarget, testMoonapiHealth));

    const openConfirm = ({ title, html, okLabel, onConfirm }) => {
      $("dlg-title").textContent = title;
      $("confirm-text").innerHTML = html;
      $("confirm-ok").textContent = okLabel;
      pendingAction = onConfirm;
      $("confirm").hidden = false; $("confirm-cancel").focus();
    };
    const closeConfirm = () => { $("confirm").hidden = true; pendingAction = null; };
    function markShutdown() {
      shuttingDown = true;
      if (wsTimer) { clearTimeout(wsTimer); wsTimer = null; }
      if (ws) { try { ws.close(); } catch {} ws = null; }
      stopAudio();
      const conn = $("conn");
      conn.classList.remove("on");
      conn.lastElementChild.textContent = "Program dimatikan";
      $("btn-shutdown").disabled = true;
      toast("Program dimatikan. Kamu boleh menutup tab ini.");
    }
    $("btn-shutdown").addEventListener("click", (e) => {
      const btn = e.currentTarget;
      openConfirm({
        title: "Matikan program?",
        html: "Engine TikTok, koneksi RCON, dan server Web UI akan dihentikan. Tutup tab ini setelahnya.",
        okLabel: "Matikan program",
        onConfirm: () => run(btn, async () => { await action("shutdown"); markShutdown(); }),
      });
    });

    $("chips").insertAdjacentHTML("beforeend", VARIABLES.map((v) => `<button type="button" class="chip" data-var="${v}">${v}</button>`).join(""));
    $("chips").addEventListener("click", (e) => {
      const b = e.target.closest("[data-var]"); if (!b) return;
      $("rule-command").value += b.dataset.var; $("rule-command").focus(); updatePreview();
    });
    ["rule-command", "rule-multiplier", "rule-minqty", "rule-gift-name"].forEach((id) => $(id).addEventListener("input", updatePreview));
    updatePreview();

    $("rule-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run($("btn-add-rule"), async () => {
        const body = {
          gift_name: $("rule-gift-name").value || null,
          command: $("rule-command").value,
          multiplier: Number($("rule-multiplier").value) || 1,
          cooldown_seconds: Number($("rule-cooldown").value) || 0,
          min_quantity: Number($("rule-minqty").value) || 1,
        };
        try {
          await action("rules.create", body);
          $("rule-command").value = ""; previewMessage("Rule ditambahkan.", false); loadRules();
        } catch (err) { previewMessage(`Gagal: ${err.message}`, true); }
      });
    });

    $("rules-body").addEventListener("click", (e) => {
      const t = e.target.closest("[data-toggle]");
      if (t) return run(t, async () => { await action("rules.toggle", { id: t.dataset.toggle }); loadRules(); });
      const d = e.target.closest("[data-delete]");
      if (d) {
        const id = d.dataset.delete;
        openConfirm({
          title: "Hapus rule ini?",
          html: `Rule untuk <strong>${esc(d.dataset.name)}</strong> akan dihapus permanen.`,
          okLabel: "Hapus rule",
          onConfirm: () => run(null, async () => { await action("rules.delete", { id }); toast("Rule dihapus"); loadRules(); }),
        });
      }
    });
    $("confirm-cancel").addEventListener("click", closeConfirm);
    $("confirm").addEventListener("click", (e) => { if (e.target === $("confirm")) closeConfirm(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("confirm").hidden) closeConfirm(); });
    $("confirm-ok").addEventListener("click", () => {
      const act = pendingAction; closeConfirm();
      if (act) act();
    });

    $("btn-gift-search").addEventListener("click", searchGifts);
    $("gift-search").addEventListener("keydown", (e) => { if (e.key === "Enter") searchGifts(); });
    $("btn-gift-refresh").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("gifts.refresh", {});
      giftOptionsLoaded = false; toast("Katalog diperbarui"); await searchGifts(); loadGiftOptions();
    }));
    $("gifts-body").addEventListener("click", (e) => {
      const b = e.target.closest("[data-use]"); if (!b) return;
      $("rule-gift-name").value = b.dataset.use; updatePreview(); go("rules");
    });

    $("sim-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run($("btn-simulate"), async () => {
        const body = { gift_name: $("sim-gift").value, quantity: Number($("sim-count").value) || 1, username: $("sim-user").value || "simulator" };
        if ($("sim-diamond").value !== "") body.diamond_count = Number($("sim-diamond").value);
        const out = $("sim-result");
        try { out.textContent = JSON.stringify(await action("simulate", body), null, 2); out.classList.remove("error"); }
        catch (err) { out.hidden = false; out.textContent = `Gagal: ${err.message}`; out.classList.add("error"); }
        refreshStatus();
      });
    });

    $("chat-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const item = (await action("livechat.create", { username: $("chat-user").value || "viewer", message: $("chat-message").value })).item;
        $("chat-message").value = "";
        if (item && !chats.some((c) => c.timestamp === item.timestamp && c.username === item.username)) { chats = [...chats, item].slice(-200); renderChat(); }
      });
    });
    $("btn-chat-clear").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("livechat.clear"); chats = []; renderChat(); toast("Live chat dikosongkan");
    }));

    $("music-body").addEventListener("click", (e) => {
      const b = e.target.closest("[data-music]");
      if (b) return run(b, async () => { await action("music.play", { track: b.dataset.music }); toast("Musik diputar"); loadMusic(); });
      const toggle = e.target.closest("[data-music-toggle]");
      if (toggle) return run(toggle, async () => { await action("music.toggle", { id: toggle.dataset.musicToggle }); loadMusic(); });
      const edit = e.target.closest("[data-music-edit]");
      if (edit) {
        const t = musicTracks.find((item) => item.id === edit.dataset.musicEdit); if (!t) return;
        editingTrack = t.id;
        $("music-id").value = t.id; $("music-id").disabled = true;
        $("music-label").value = t.label; $("music-sound").value = t.sound || ""; $("music-desc").value = t.description || ""; $("music-file").value = "";
        $("btn-music-save").textContent = "Simpan perubahan"; $("btn-music-cancel").hidden = false;
        $("music-label").focus(); return;
      }
      const del = e.target.closest("[data-music-del]");
      if (del) return run(del, async () => { await action("music.delete", { id: del.dataset.musicDel }); toast(`Trek ${del.dataset.name} dihapus`); if (editingTrack === del.dataset.musicDel) resetMusicForm(); loadMusic(); });
    });
    $("music-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run($("btn-music-save"), async () => {
        const fileInput = $("music-file");
        const file = fileInput.files && fileInput.files[0];
        if (!editingTrack) {
          if (file) {
            const form = new FormData();
            form.append("label", $("music-label").value);
            form.append("description", $("music-desc").value);
            if ($("music-id").value.trim()) form.append("id", $("music-id").value.trim());
            form.append("file", file);
            await actionForm("music.upload", form);
          } else {
            const body = { label: $("music-label").value, sound: $("music-sound").value, description: $("music-desc").value };
            if ($("music-id").value.trim()) body.id = $("music-id").value.trim();
            await action("music.create", body);
          }
          toast("Trek ditambahkan");
        } else {
          if (file) {
            const form = new FormData();
            form.append("id", editingTrack);
            form.append("file", file);
            await actionForm("music.replace_audio", form);
          }
          const patch = { label: $("music-label").value, description: $("music-desc").value };
          const sound = $("music-sound").value.trim();
          if (sound) patch.sound = sound;
          await action("music.update", { id: editingTrack, patch });
          toast("Trek diperbarui");
        }
        resetMusicForm(); loadMusic();
      });
    });
    $("btn-music-cancel").addEventListener("click", resetMusicForm);
    $("btn-music-reset").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("music.reset"); resetMusicForm(); toast("Trek dikembalikan ke bawaan"); loadMusic();
    }));
    $("btn-music-stop").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("music.stop", {}); toast("Musik dihentikan"); loadMusic();
    }));

    $("sound-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const fileInput = $("sound-file");
        const file = fileInput.files && fileInput.files[0];
        if (file) {
          const form = new FormData();
          form.append("name", $("sound-name").value);
          form.append("volume", $("sound-volume").value);
          form.append("pitch", $("sound-pitch").value);
          if ($("sound-gift").value) form.append("gift_name", $("sound-gift").value);
          form.append("file", file);
          await actionForm("soundboard.upload", form);
        } else {
          await action("soundboard.create", {
            name: $("sound-name").value, sound: $("sound-id").value,
            volume: Number($("sound-volume").value), pitch: Number($("sound-pitch").value),
            gift_name: $("sound-gift").value || null,
          });
        }
        $("sound-name").value = ""; $("sound-id").value = ""; $("sound-gift").value = ""; fileInput.value = "";
        toast("Soundboard ditambahkan"); loadSoundboard();
      });
    });
    $("soundboard-body").addEventListener("click", (e) => {
      const play = e.target.closest("[data-sound-play]");
      if (play) return run(play, async () => {
        const r = await action("soundboard.play", { id: play.dataset.soundPlay });
        if (r.play_id) {
          if (r.audio_url) playAudio(r.audio_url, { playId: r.play_id, label: `Soundboard: ${r.name || "audio"}`, volume: r.volume ?? 1 });
          toast("Soundboard diputar di browser");
        } else { toast(r.command || "Diputar"); }
      });
      const toggle = e.target.closest("[data-sound-toggle]");
      if (toggle) return run(toggle, async () => { await action("soundboard.update", { id: toggle.dataset.soundToggle, patch: { enabled: !toggle.classList.contains("on") } }); loadSoundboard(); });
      const del = e.target.closest("[data-sound-del]");
      if (del) return run(del, async () => { await action("soundboard.delete", { id: del.dataset.soundDel }); toast(`Soundboard ${del.dataset.name} dihapus`); loadSoundboard(); });
    });

    if ($("btn-site-preview-reload")) $("btn-site-preview-reload").addEventListener("click", reloadSitePreview);
    $("btn-site-zip").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await downloadBlob("/api/website/zip", "moon-gift-website.zip");
      toast("ZIP dashboard diunduh");
    }));
    $("site-history").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-op]");
      if (!btn) return;
      const { op, id } = btn.dataset;
      const name = btn.closest("li").querySelector("strong").textContent;
      if (op === "download") {
        return run(btn, () => downloadBlob(`/api/website/zip?id=${encodeURIComponent(id)}`, `${id}.zip`));
      }
      const activate = op === "activate";
      openConfirm({
        title: activate ? "Aktifkan dashboard ini?" : "Hapus dashboard ini?",
        html: activate
          ? `<strong>${esc(name)}</strong> akan menjadi dashboard aktif. Dashboard sekarang disimpan ke riwayat, lalu halaman dimuat ulang.`
          : `<strong>${esc(name)}</strong> akan dihapus dari riwayat dan tidak bisa dikembalikan.`,
        okLabel: activate ? "Aktifkan" : "Hapus dashboard",
        onConfirm: () => run(btn, async () => {
          await action(`website.${op}`, { id });
          if (activate) { toast("Dashboard diaktifkan"); setTimeout(() => location.reload(), 800); return; }
          toast("Dashboard dihapus");
          await loadWebsite();
        }),
      });
    });
    $("btn-site-prompt-save").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await action("website.save_prompt", { content: $("site-prompt").value });
      toast("prompt.md disimpan");
    }));
    $("btn-site-unzip").addEventListener("click", () => $("site-zip-file").click());
    $("site-zip-file").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      run($("btn-site-unzip"), async () => {
        const form = new FormData();
        form.append("file", file);
        const data = await api("/api/website/unzip", { method: "POST", body: form });
        const backup = data.backup ? ` Backup: ${data.backup}` : "";
        toast(`Dashboard di-unzip (${data.files.length} file).${backup}`);
        await loadWebsite();
      }).finally(() => { e.target.value = ""; });
    });
    if ($("btn-audio-stop")) $("btn-audio-stop").addEventListener("click", stopAudio);

    $("log-filter").innerHTML = `<option value="">Semua event</option>` + Object.entries(LOG_TYPES).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
    $("log-filter").addEventListener("change", renderLogs);
    $("btn-log-refresh").addEventListener("click", refreshLogs);

    $("settings-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const patch = collectSettingsPatch();
        const out = $("settings-result"); out.hidden = true;
        try {
          currentSettings = await api("/api/settings", { method: "PUT", body: JSON.stringify(patch) });
          if (patch.tema_dashboard) applyTheme(currentSettings.tema_dashboard, { persistServer: false });
          renderSettings(currentSettings);
                    toast("Pengaturan disimpan");
        } catch (err) {
          out.textContent = `Gagal: ${err.message}`; out.classList.add("error");
        }
      });
    });
  }

  /* Titik mulai aplikasi web. */
  function boot() {
    updateThemeButton();
    setupTabs(); bind();
    refreshStatus(); loadRules(); loadGiftOptions(); refreshLogs(); connectWS();
  }
  boot();
})();
