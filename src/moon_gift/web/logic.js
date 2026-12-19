/*
 * Moon Gift Web UI — JavaScript murni, tanpa framework.
 *
 * Cara membaca file ini:
 * 1. Bagian atas berisi variabel global, helper `api()` untuk memanggil REST API,
 *    dan helper `toast()`/`run()` untuk menampilkan notifikasi/error.
 * 2. Tiap bagian di bawah ditandai komentar `---------- nama ----------`
 *    sesuai tab: dashboard, rules, gifts, logs, settings.
 * 3. `bind()` memasang aksi tombol/form; `connectWS()` membuka WebSocket agar
 *    aktivitas baru muncul otomatis tanpa refresh halaman.
 * 4. `boot()` adalah titik mulai: siapkan tab, pasang event, lalu muat data awal.
 */
(() => {
  "use strict";
  const TOKEN = window.__MOON_GIFT_TOKEN__ || "";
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

  const esc = (v) => { const d = document.createElement("div"); d.textContent = v == null ? "" : String(v); return d.innerHTML; };

  const TABS = [
    { id: "dashboard", label: "Dashboard", sub: "Pantau engine, koneksi RCON, dan aktivitas gift.", icon: "M3 13h8V3H3zm0 8h8v-6H3zm10 0h8V11h-8zm0-18v6h8V3z" },
    { id: "rules", label: "Rules", sub: "Tentukan command Minecraft yang dijalankan untuk setiap gift.", icon: "M4 6h16M4 12h16M4 18h10" },
    { id: "gifts", label: "Katalog gift", sub: "Daftar gift TikTok yang bisa dipakai sebagai pemicu rule.", icon: "M20 12v9H4v-9M2 7h20v5H2zM12 21V7M12 7H7.5a2.5 2.5 0 110-5C11 2 12 7 12 7zm0 0h4.5a2.5 2.5 0 100-5C13 2 12 7 12 7z" },
    { id: "simulator", label: "Simulator", sub: "Uji rule tanpa perlu live. Gift dikirim langsung ke engine.", icon: "M6 4l14 8-14 8z" },
    { id: "livechat", label: "Live chat", sub: "Pesan penonton TikTok Live yang masuk secara realtime.", icon: "M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z" },
    { id: "music", label: "Music changer", sub: "Ganti musik latar Minecraft lewat command playsound.", icon: "M9 18V5l12-2v13M9 18a3 3 0 11-6 0 3 3 0 016 0zm12-2a3 3 0 11-6 0 3 3 0 016 0z" },
    { id: "soundboard", label: "Soundboard", sub: "Efek suara cepat yang bisa diputar manual atau dipicu gift.", icon: "M11 5L6 9H2v6h4l5 4V5zm8.07 1.93a7 7 0 010 10.14M16.5 8.5a4 4 0 010 7" },
    { id: "plugins", label: "Plugin Hub", sub: "Muat plugin lokal dan buat kerangka plugin baru.", icon: "M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8zM14 2v6h6M9 13h6M9 17h6" },
    { id: "logs", label: "Live feed", sub: "Event gift dan hasil command secara realtime.", icon: "M3 12h4l3-8 4 16 3-8h4" },
    { id: "settings", label: "Pengaturan", sub: "Akun TikTok, koneksi RCON, dan batas kirim command.", icon: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1" },
  ];
  const VARIABLES = ["{amount}", "{player}", "{count}", "{diamond}", "{gift}", "{username}"];
  const LOG_TYPES = { engine_status: "Engine", gift_event: "Gift", command_result: "Command", error: "Error", live_chat: "Chat", music_changed: "Musik", soundboard_played: "Soundboard", plugin_event: "Plugin" };

  let logs = [];
  let chats = [];
  let musicTracks = [];
  let editingTrack = null;
  let hubItems = [];
  let audioPlayer = null, audioInfo = null, lastPlayId = null;
  let giftOptionsLoaded = false;
  let giftsLoaded = false;
  let pendingAction = null;
  let currentTab = "dashboard";
  let ws = null, wsTimer = null, shuttingDown = false;

  /* ---------- util: notifikasi, pembungkus aksi tombol, format waktu ---------- */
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
    if (e.type === "gift_event") return `${d.username || "?"} mengirim ${d.quantity ?? 1}× ${d.gift_name || d.gift || "gift"}`;
    if (e.type === "command_result") return `${d.command || "command"} — ${d.status ?? d.success ?? ""}`;
    if (e.type === "engine_status") return `Status engine: ${d.status || JSON.stringify(d)}`;
    if (e.type === "live_chat") return `${d.username || "?"}: ${d.message || ""}`;
    if (e.type === "music_changed") return d.action === "stop" ? `Musik dihentikan${d.track ? ` (${d.track})` : ""}` : d.audio_url ? `Musik (file): ${d.track || ""}` : `Musik: ${d.track || d.sound} → ${d.command || ""}`;
    if (e.type === "soundboard_played") return `Soundboard ${d.name || d.id || ""} (${d.source || "manual"})`;
    if (e.type === "plugin_event") return `Plugin ${d.plugin || "?"}: ${d.action || ""}${d.error ? ` — ${d.error}` : ""}`;
    return JSON.stringify(d);
  }
  const feedItem = (e) => `<li><span class="tag ${esc(e.type)}">${esc(LOG_TYPES[e.type] || e.type)}</span><span class="feed-text">${esc(summarize(e))}</span><time>${clock(e.timestamp)}</time></li>`;

  /* ---------- pemutar audio browser (file MP3/soundboard unggahan) ---------- */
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
    if ($("audio-bar")) {
      $("audio-bar").hidden = false;
      $("audio-label").textContent = `Memutar: ${label}`;
    }
    player.addEventListener("ended", () => { if (audioPlayer === player) stopAudio(); });
    player.play().catch((e) => toast(`Gagal memutar audio: ${e.message}`, "error"));
  }

  /* ---------- tabs: pindah antar halaman (Dashboard, Rules, Gift, dll) ---------- */
  function setupTabs() {
    $("tabs").innerHTML = TABS.map((t) => `<button data-tab="${t.id}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${t.icon}"/></svg><span>${t.label}</span></button>`).join("");
    $("tabs").addEventListener("click", (e) => { const b = e.target.closest("button[data-tab]"); if (b) go(b.dataset.tab); });
    go("dashboard");
  }
  function go(id) {
    currentTab = id;
    const t = TABS.find((x) => x.id === id);
    document.querySelectorAll("#tabs button").forEach((b) => {
      const on = b.dataset.tab === id;
      b.classList.toggle("active", on);
      on ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
    });
    document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${id}`));
    $("page-title").textContent = t.label;
    $("page-sub").textContent = t.sub;
    if (id === "rules" || id === "gifts") { loadGiftOptions(); loadRules(); }
    if (id === "gifts" && !giftsLoaded) searchGifts();
    if (id === "livechat") loadLivechat();
    if (id === "music") loadMusic();
    if (id === "soundboard") loadSoundboard();
    if (id === "plugins") { loadPlugins(); loadHub(); loadWebsite(); }
    if (id === "logs") refreshLogs();
    if (id === "settings") loadSettings().catch((e) => toast(e.message, "error"));
    window.scrollTo({ top: 0 });
  }

  /* ---------- dashboard: status engine, RCON, counter, aktivitas terbaru ---------- */
  async function refreshStatus() {
    try {
      const data = await api("/api/status");
      const st = data.engine.status;
      $("engine-status").textContent = st;
      $("engine-status").className = `pill ${st}`;
      $("engine-user").textContent = data.engine.username ? `@${data.engine.username}` : "Belum ada akun terhubung";
      $("rcon-info").textContent = `${data.rcon.host}:${data.rcon.port}`;
      $("rcon-mode").textContent = data.rcon.dry_run ? "dry-run" : "live";
      $("rcon-mode").className = `pill ${data.rcon.dry_run ? "dry_run" : "live"}`;
      const c = data.engine.counters || {};
      $("c-gifts").textContent = c.gifts_received ?? 0;
      $("c-sent").textContent = c.commands_sent ?? 0;
      $("c-failed").textContent = c.commands_failed ?? 0;
      $("c-failed").classList.toggle("bad", !!c.commands_failed);
      $("c-dropped").textContent = c.commands_dropped ?? 0;
      $("moon").className = "moon " + ({ live: "full", running: "full", error: "error", connecting: "half", starting: "half" }[st] || "new");
    } catch {
      $("engine-status").textContent = "error";
      $("engine-status").className = "pill error";
    }
  }
  function renderRecent() {
    const items = logs.filter((e) => e.type !== "engine_status").slice(-6).reverse();
    $("recent").innerHTML = items.map(feedItem).join("") || `<li class="empty">Belum ada event. Mulai engine atau jalankan simulator untuk melihat aktivitas.</li>`;
  }

  /* ---------- rules: daftar rule, dropdown nama gift, pratinjau command ---------- */
  async function loadRules() {
    try {
      const rules = await api("/api/rules");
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
      const data = await api("/api/gifts?limit=1000");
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

  /* ---------- gifts: pencarian katalog gift TikTok ---------- */
  async function searchGifts() {
    try {
      const data = await api(`/api/gifts?search=${encodeURIComponent($("gift-search").value || "")}&limit=100`);
      $("gifts-body").innerHTML = data.items.map((g) => `
        <tr><td>${esc(g.name)}</td><td class="num">${esc(g.id)}</td><td class="num">${esc(g.diamond_count ?? "—")}</td>
        <td class="right"><button class="small" data-use="${esc(g.name)}">Buat rule</button></td></tr>`).join("")
        || `<tr><td colspan="4" class="empty">Tidak ada gift yang cocok.</td></tr>`;
      giftsLoaded = true;
    } catch (e) { toast(e.message, "error"); }
  }

  /* ---------- live chat: buffer chat TikTok + chat uji ---------- */
  const chatItem = (m) => `<li><span class="tag live_chat">Chat</span><span class="feed-text"><strong>${esc(m.username)}</strong> ${esc(m.message)}</span><time>${clock(m.timestamp)}</time></li>`;
  function renderChat() {
    $("chat-output").innerHTML = chats.slice().reverse().map(chatItem).join("") || `<li class="empty">Belum ada chat.</li>`;
  }
  async function loadLivechat() {
    try { chats = (await api("/api/livechat?limit=200")).items || []; renderChat(); }
    catch (e) { toast(e.message, "error"); }
  }

  /* ---------- music changer: CRUD trek + play/stop ---------- */
  async function loadMusic() {
    try {
      const data = await api("/api/music/tracks");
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

  /* ---------- soundboard: daftar efek suara + tambah/putar/hapus ---------- */
  async function loadSoundboard() {
    try {
      const items = await api("/api/soundboard");
      $("soundboard-body").innerHTML = items.map((s) => `
        <tr><td>${esc(s.name)}</td><td>${s.file ? `<span class="pill live">file</span> <code>${esc(s.file)}</code>` : `<code>${esc(s.sound)}</code>`}</td><td class="num">${esc(s.volume)}</td><td class="num">${esc(s.pitch)}</td>
        <td>${esc(s.gift_name || "—")}</td>
        <td><button class="switch ${s.enabled ? "on" : ""}" role="switch" aria-checked="${!!s.enabled}" aria-label="Aktifkan ${esc(s.name)}" data-sound-toggle="${esc(s.id)}"><i></i></button></td>
        <td class="right"><button class="small primary" data-sound-play="${esc(s.id)}">Putar</button>
        <button class="small danger" data-sound-del="${esc(s.id)}" data-name="${esc(s.name)}">Hapus</button></td></tr>`).join("")
        || `<tr><td colspan="7" class="empty">Belum ada soundboard.</td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }

  /* ---------- plugin hub & maker: daftar plugin + buat/aktifkan/reload ---------- */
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

  /* ---------- website tampilan /hub/: status + tombol zip/unzip ---------- */
  async function loadWebsite() {
    if (!$("site-status")) return;
    try {
      const [data, prompt] = await Promise.all([api("/api/website"), api("/api/website/prompt")]);
      if (data.ready) {
        const shown = data.files.slice(0, 8).map(esc).join(", ") + (data.files.length > 8 ? ", …" : "");
        $("site-status").innerHTML = `<span class="pill live">aktif</span> ${esc(data.files.length)} file: <span class="mono">${shown}</span>`;
      } else {
        $("site-status").innerHTML = `<span class="pill dry_run">placeholder</span> Website kustom belum diunggah — <code>/hub/</code> masih menampilkan "websitenya belum gw buat".`;
      }
      if ($("site-prompt")) $("site-prompt").value = prompt.content || "";
    } catch (e) {
      $("site-status").textContent = `Gagal memuat status website: ${e.message}`;
    }
  }

  async function loadPlugins() {
    try {
      const data = await api("/api/plugins");
      $("plugins-body").innerHTML = data.items.map((p) => `
        <tr><td>${esc(p.name)}<div class="muted">${esc(p.description || "")}</div></td><td><code>${esc(p.id)}</code></td>
        <td class="num">${esc(p.version)}</td><td class="muted">${esc((p.hooks || []).join(", ") || "—")}</td>
        <td><span class="pill ${p.error ? "error" : p.loaded ? "live" : ""}">${p.error ? "error" : p.enabled ? (p.loaded ? "aktif" : "nonaktif") : "dimatikan"}</span></td>
        <td class="right">${p.enabled
          ? `<button class="small ghost" data-plugin-disable="${esc(p.id)}">Matikan</button>`
          : `<button class="small primary" data-plugin-enable="${esc(p.id)}">Aktifkan</button>`}
          <button class="small ghost" data-plugin-reload="${esc(p.id)}">Reload</button></td></tr>`).join("")
        || `<tr><td colspan="6" class="empty">Belum ada plugin. Buat lewat form di atas atau taruh file .py di folder plugins/.</td></tr>`;
    } catch (e) { toast(e.message, "error"); }
  }

  /* ---------- Plugin Hub: katalog dari website statis localhost ---------- */
  async function loadHub() {
    try {
      const data = await api("/api/plugin-hub");
      hubItems = data.items || [];
      if ($("hub-url")) $("hub-url").textContent = data.url || "";
      $("hub-body").innerHTML = hubItems.map((p) => `
        <tr><td>${esc(p.name)}<div class="muted">${esc(p.description || "")}</div></td><td><code>${esc(p.id)}</code></td>
        <td class="num">${esc(p.version)}</td><td class="muted">${esc((p.hooks || []).join(", ") || "—")}</td>
        <td><span class="pill ${p.installed ? "live" : ""}">${p.installed ? (p.enabled ? "terpasang" : "terpasang (mati)") : "tersedia"}</span></td>
        <td class="right"><button class="small ${p.installed ? "ghost" : "primary"}" data-hub-install="${esc(p.id)}">${p.installed ? "Perbarui" : "Unduh"}</button></td></tr>`).join("")
        || `<tr><td colspan="6" class="empty">Katalog Plugin Hub kosong.</td></tr>`;
    } catch (e) {
      if ($("hub-url")) $("hub-url").textContent = "";
      $("hub-body").innerHTML = `<tr><td colspan="6" class="empty">Gagal memuat katalog Plugin Hub: ${esc(e.message)}</td></tr>`;
    }
  }

  /* ---------- logs: riwayat event realtime + filter jenis event ---------- */
  function renderLogs() {
    const filter = $("log-filter").value;
    const items = logs.filter((e) => !filter || e.type === filter).slice().reverse();
    $("log-count").textContent = `${items.length} event`;
    $("log-output").innerHTML = items.map(feedItem).join("") || `<li class="empty">Belum ada event.</li>`;
  }
  async function refreshLogs() {
    try { logs = (await api("/api/logs?limit=200")).items; }
    catch (e) { $("log-output").innerHTML = `<li class="empty">Gagal memuat log: ${esc(e.message)}</li>`; return; }
    renderLogs(); renderRecent();
  }

  /* ---------- settings: muat isi form pengaturan (password tidak ditampilkan) ---------- */
  async function loadSettings() {
    const s = await api("/api/settings");
    $("set-username").value = s.tiktok_username || "";
    $("set-player").value = s.target_player || "";
    $("set-rcon-host").value = s.rcon.host;
    $("set-rcon-port").value = s.rcon.port;
    $("set-rcon-pass").value = "";
    $("set-rcon-timeout").value = s.rcon.timeout;
    $("set-web-host").value = s.server.web_host;
    $("set-web-port").value = s.server.web_port;
    $("set-rate").value = s.rate_limit_per_second;
  }

  /* ---------- websocket: sambung ulang otomatis & terima event baru ---------- */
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
        if (d.action === "stop" && audioInfo && audioInfo.url.startsWith("/api/music/")) stopAudio();
      }
      if (payload.type === "soundboard_played" && d.audio_url) {
        playAudio(d.audio_url, { playId: d.play_id, label: `Soundboard: ${d.name || d.id || "audio"}`, volume: d.volume ?? 1 });
      }
      if (payload.type === "music_changed" && currentTab === "music") loadMusic();
      if (payload.type === "plugin_event" && currentTab === "plugins") loadPlugins();
      if (currentTab === "logs") renderLogs();
      if (payload.type === "engine_status" || payload.type === "command_result") refreshStatus();
    };
  }

  /* ---------- events: pasang aksi semua tombol dan form ---------- */
  function bind() {
    $("btn-refresh-status").addEventListener("click", refreshStatus);
    $("btn-start").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/engine/start", { method: "POST", body: JSON.stringify({ username: $("username-input").value || null }) });
      toast("Engine dimulai"); refreshStatus();
    }));
    $("btn-stop").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/engine/stop", { method: "POST" }); toast("Engine dihentikan"); refreshStatus();
    }));

    /* Dialog konfirmasi dipakai bersama (hapus rule & matikan program). */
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
        onConfirm: () => run(btn, async () => {
          await api("/api/shutdown", { method: "POST" });
          markShutdown();
        }),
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
          await api("/api/rules", { method: "POST", body: JSON.stringify(body) });
          $("rule-command").value = ""; previewMessage("Rule ditambahkan.", false); loadRules();
        } catch (err) { previewMessage(`Gagal: ${err.message}`, true); }
      });
    });

    $("rules-body").addEventListener("click", (e) => {
      const t = e.target.closest("[data-toggle]");
      if (t) return run(t, async () => { await api(`/api/rules/${t.dataset.toggle}/toggle`, { method: "POST" }); loadRules(); });
      const d = e.target.closest("[data-delete]");
      if (d) {
        const id = d.dataset.delete;
        openConfirm({
          title: "Hapus rule ini?",
          html: `Rule untuk <strong>${esc(d.dataset.name)}</strong> akan dihapus permanen.`,
          okLabel: "Hapus rule",
          onConfirm: () => run(null, async () => {
            await api(`/api/rules/${id}`, { method: "DELETE" }); toast("Rule dihapus"); loadRules();
          }),
        });
      }
    });
    $("confirm-cancel").addEventListener("click", closeConfirm);
    $("confirm").addEventListener("click", (e) => { if (e.target === $("confirm")) closeConfirm(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("confirm").hidden) closeConfirm(); });
    $("confirm-ok").addEventListener("click", () => {
      const action = pendingAction; closeConfirm();
      if (action) action();
    });

    $("btn-gift-search").addEventListener("click", searchGifts);
    $("gift-search").addEventListener("keydown", (e) => { if (e.key === "Enter") searchGifts(); });
    $("btn-gift-refresh").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/gifts/refresh", { method: "POST", body: "{}" });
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
        try { out.textContent = JSON.stringify(await api("/api/simulate", { method: "POST", body: JSON.stringify(body) }), null, 2); out.classList.remove("error"); }
        catch (err) { out.textContent = `Gagal: ${err.message}`; out.classList.add("error"); }
        refreshStatus();
      });
    });

    $("chat-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const item = (await api("/api/livechat", { method: "POST", body: JSON.stringify({ username: $("chat-user").value || "viewer", message: $("chat-message").value }) })).item;
        $("chat-message").value = "";
        if (item && !chats.some((c) => c.timestamp === item.timestamp && c.username === item.username)) { chats = [...chats, item].slice(-200); renderChat(); }
      });
    });
    $("btn-chat-clear").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/livechat", { method: "DELETE" }); chats = []; renderChat(); toast("Live chat dikosongkan");
    }));

    $("music-body").addEventListener("click", (e) => {
      const b = e.target.closest("[data-music]");
      if (b) return run(b, async () => { await api("/api/music/play", { method: "POST", body: JSON.stringify({ track: b.dataset.music }) }); toast("Musik diputar"); loadMusic(); });
      const toggle = e.target.closest("[data-music-toggle]");
      if (toggle) return run(toggle, async () => { await api(`/api/music/tracks/${toggle.dataset.musicToggle}/toggle`, { method: "POST" }); loadMusic(); });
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
      if (del) return run(del, async () => { await api(`/api/music/tracks/${del.dataset.musicDel}`, { method: "DELETE" }); toast(`Trek ${del.dataset.name} dihapus`); if (editingTrack === del.dataset.musicDel) resetMusicForm(); loadMusic(); });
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
            await api("/api/music/tracks/upload", { method: "POST", body: form });
          } else {
            const body = { label: $("music-label").value, sound: $("music-sound").value, description: $("music-desc").value };
            if ($("music-id").value.trim()) body.id = $("music-id").value.trim();
            await api("/api/music/tracks", { method: "POST", body: JSON.stringify(body) });
          }
          toast("Trek ditambahkan");
        } else {
          if (file) {
            const form = new FormData();
            form.append("file", file);
            await api(`/api/music/tracks/${editingTrack}/audio`, { method: "PUT", body: form });
          }
          const body = { label: $("music-label").value, description: $("music-desc").value };
          const sound = $("music-sound").value.trim();
          if (sound) body.sound = sound;
          await api(`/api/music/tracks/${editingTrack}`, { method: "PUT", body: JSON.stringify(body) });
          toast("Trek diperbarui");
        }
        resetMusicForm(); loadMusic();
      });
    });
    $("btn-music-cancel").addEventListener("click", resetMusicForm);
    $("btn-music-reset").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/music/reset", { method: "POST", body: "{}" }); resetMusicForm(); toast("Trek dikembalikan ke bawaan"); loadMusic();
    }));
    $("btn-music-stop").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/music/stop", { method: "POST", body: "{}" }); toast("Musik dihentikan"); loadMusic();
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
          await api("/api/soundboard/upload", { method: "POST", body: form });
        } else {
          const body = {
            name: $("sound-name").value, sound: $("sound-id").value,
            volume: Number($("sound-volume").value), pitch: Number($("sound-pitch").value),
            gift_name: $("sound-gift").value || null,
          };
          await api("/api/soundboard", { method: "POST", body: JSON.stringify(body) });
        }
        $("sound-name").value = ""; $("sound-id").value = ""; $("sound-gift").value = ""; fileInput.value = "";
        toast("Soundboard ditambahkan"); loadSoundboard();
      });
    });
    $("soundboard-body").addEventListener("click", (e) => {
      const play = e.target.closest("[data-sound-play]");
      if (play) return run(play, async () => {
        const r = await api(`/api/soundboard/${play.dataset.soundPlay}/play`, { method: "POST" });
        if (r.play_id) {
          // Event WS juga membawa play_id yang sama; dedupe di playAudio mencegah dobel.
          if (r.audio_url) playAudio(r.audio_url, { playId: r.play_id, label: `Soundboard: ${r.name || "audio"}`, volume: r.volume ?? 1 });
          toast("Soundboard diputar di browser");
        } else { toast(r.command || "Diputar"); }
      });
      const toggle = e.target.closest("[data-sound-toggle]");
      if (toggle) return run(toggle, async () => { await api(`/api/soundboard/${toggle.dataset.soundToggle}`, { method: "PUT", body: JSON.stringify({ enabled: !toggle.classList.contains("on") }) }); loadSoundboard(); });
      const del = e.target.closest("[data-sound-del]");
      if (del) return run(del, async () => { await api(`/api/soundboard/${del.dataset.soundDel}`, { method: "DELETE" }); toast(`Soundboard ${del.dataset.name} dihapus`); loadSoundboard(); });
    });

    $("plugin-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const created = await api("/api/plugins", { method: "POST", body: JSON.stringify({ name: $("plugin-name").value, description: $("plugin-desc").value }) });
        $("plugin-name").value = ""; $("plugin-desc").value = ""; toast(`Plugin ${created.id} dibuat`); loadPlugins();
      });
    });
    $("hub-body").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-hub-install]");
      if (!btn) return run(btn, async () => {
        const item = hubItems.find((p) => p.id === btn.dataset.hubInstall) || { installed: false };
        const res = await api(`/api/plugin-hub/${btn.dataset.hubInstall}/install`, {
          method: "POST", body: JSON.stringify({ overwrite: !!item.installed }),
        });
        toast(`Plugin ${res.id || btn.dataset.hubInstall} ${item.installed ? "diperbarui" : "diunduh"}`);
        loadPlugins(); loadHub();
      });
    });
    if ($("btn-hub-refresh")) $("btn-hub-refresh").addEventListener("click", (e) => run(e.currentTarget, loadHub));
    if ($("btn-site-zip")) $("btn-site-zip").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await downloadBlob("/api/website/zip", "moon-gift-website.zip");
      toast("ZIP website diunduh");
    }));
    if ($("btn-site-prompt-save")) $("btn-site-prompt-save").addEventListener("click", (e) => run(e.currentTarget, async () => {
      await api("/api/website/prompt", { method: "PUT", body: JSON.stringify({ content: $("site-prompt").value }) });
      toast("prompt.md disimpan");
    }));
    if ($("btn-site-unzip")) $("btn-site-unzip").addEventListener("click", () => $("site-zip-file").click());
    if ($("site-zip-file")) $("site-zip-file").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      run($("btn-site-unzip"), async () => {
        const form = new FormData();
        form.append("file", file);
        const data = await api("/api/website/unzip", { method: "POST", body: form });
        toast(`Website di-unzip (${data.files.length} file)`);
        await loadWebsite();
      }).finally(() => { e.target.value = ""; });
    });
    if ($("btn-audio-stop")) $("btn-audio-stop").addEventListener("click", stopAudio);
    $("plugins-body").addEventListener("click", (e) => {
      const en = e.target.closest("[data-plugin-enable]");
      if (en) return run(en, async () => { await api(`/api/plugins/${en.dataset.pluginEnable}/enable`, { method: "POST" }); toast("Plugin diaktifkan"); loadPlugins(); });
      const dis = e.target.closest("[data-plugin-disable]");
      if (dis) return run(dis, async () => { await api(`/api/plugins/${dis.dataset.pluginDisable}/disable`, { method: "POST" }); toast("Plugin dimatikan"); loadPlugins(); });
      const rel = e.target.closest("[data-plugin-reload]");
      if (rel) return run(rel, async () => { await api(`/api/plugins/${rel.dataset.pluginReload}/reload`, { method: "POST" }); toast("Plugin dimuat ulang"); loadPlugins(); });
    });

    $("log-filter").innerHTML = `<option value="">Semua event</option>` + Object.entries(LOG_TYPES).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
    $("log-filter").addEventListener("change", renderLogs);
    $("btn-log-refresh").addEventListener("click", refreshLogs);

    $("settings-form").addEventListener("submit", (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const patch = {
          tiktok_username: $("set-username").value,
          target_player: $("set-player").value,
          rcon: { host: $("set-rcon-host").value, port: Number($("set-rcon-port").value), timeout: Number($("set-rcon-timeout").value) },
          server: { web_host: $("set-web-host").value, web_port: Number($("set-web-port").value) },
          rate_limit_per_second: Number($("set-rate").value),
        };
        const pass = $("set-rcon-pass").value;
        if (pass) patch.rcon.password = pass;
        const out = $("settings-result"); out.hidden = false;
        try { out.textContent = JSON.stringify(await api("/api/settings", { method: "PUT", body: JSON.stringify(patch) }), null, 2); out.classList.remove("error"); toast("Pengaturan disimpan"); $("set-rcon-pass").value = ""; }
        catch (err) { out.textContent = `Gagal: ${err.message}`; out.classList.add("error"); }
      });
    });
  }

  /* Titik mulai aplikasi web. */
  function boot() {
    setupTabs(); bind();
    refreshStatus(); loadRules(); loadGiftOptions(); refreshLogs(); connectWS();
  }
  boot();
})();