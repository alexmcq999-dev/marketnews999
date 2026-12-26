/* CANDEL — «Мои монеты» и карточка новости.
   • Список монет хранится только на этом устройстве (localStorage). Монеты можно взять из торгового журнала:
     сделки читаются из базы на устройстве, на сервер ничего не отправляется.
   • Новости размечает бот (coinnews.py), здесь только отбор. Для своих тикеров, которых нет в списке бота, ищем тикер в тексте.
   • Карточка рисуется на canvas прямо в приложении. */
(function () {
  "use strict";
  const I18 = window.I18N || { t: (s) => s, lang: "ru", locale: "ru-RU" };
  const _t = I18.t;
  const CFG = window.APP_CONFIG || {};
  const tg = window.Telegram && window.Telegram.WebApp;
  const inTG = !!(tg && tg.initData);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const goal = (n, x) => { if (window.CandelAnalytics) window.CandelAnalytics.goal(n, x); };
  const KEY = "cd-coins", KEY_SEEN = "cd-coins-seen", MAX = 20;
  const POPULAR = [["BTC", "Bitcoin"], ["ETH", "Ethereum"], ["SOL", "Solana"], ["XRP", "XRP"], ["BNB", "BNB"], ["DOGE", "Dogecoin"], ["HYPE", "Hyperliquid"],
    ["NEAR", "NEAR Protocol"], ["SUI", "Sui"], ["LINK", "Chainlink"], ["AVAX", "Avalanche"], ["TON", "Toncoin"]];
  const okTicker = (x) => /^[A-Z0-9]{2,12}$/.test(x) && !/^\d+$/.test(x);

  let feed = null;           // data/coins.json: {updated, coins, items}
  let onChange = () => {};

  // ---------------------------------------------------------------- список монет
  function get() {
    try { const v = JSON.parse(localStorage.getItem(KEY) || "[]"); return Array.isArray(v) ? v.filter((x) => typeof x === "string" && okTicker(x)).slice(0, MAX) : []; }
    catch (e) { return []; }
  }
  function set(list, how) {
    const v = [...new Set(list)].filter(okTicker).slice(0, MAX);
    try { localStorage.setItem(KEY, JSON.stringify(v)); } catch (e) { /* приватный режим */ }
    goal("coins_set", { count: v.length, how: how || "manual" });
    onChange(v);
  }
  const catalog = () => (feed && feed.coins && feed.coins.length ? feed.coins.map((c) => [c.t, c.n]) : POPULAR);
  const seenAt = () => { try { return +localStorage.getItem(KEY_SEEN) || 0; } catch (e) { return 0; } };
  const markSeen = () => { try { localStorage.setItem(KEY_SEEN, String(Date.now())); } catch (e) { /* noop */ } };

  // ---------------------------------------------------------------- отбор
  const has = (item, coins, text) => {
    const tags = item.coins || [];
    if (coins.some((c) => tags.includes(c))) return true;
    const known = new Set(catalog().map((c) => c[0]));
    return coins.some((c) => !known.has(c) && new RegExp(`(^|[^A-Za-z0-9])\\$?${c}(?![A-Za-z0-9])`).test(text || ""));
  };
  const headline = (i) => (i.i18n || {})[I18.lang] || i.title_en;
  const headlines = (coins) => ((feed && feed.items) || []).filter((i) => has(i, coins, i.title_en));

  async function load() {
    try {
      const r = await fetch(`data/coins.json?t=${Date.now()}`, { cache: "no-store" });
      if (!r.ok) return;
      feed = await r.json();
      onChange(get());
    } catch (e) { /* ленты ещё нет — раздел покажет остальные новости */ }
  }

  // ---------------------------------------------------------------- окно снизу
  let lastFocus = null;
  function sheet(id, html) {
    let el = document.getElementById(id);
    if (!el) { el = document.createElement("div"); el.id = id; el.className = "inst cn-sheet"; document.body.appendChild(el); }
    if (el.hidden || !el.classList.contains("show")) lastFocus = document.activeElement;
    el.innerHTML = `<div class="inst-bg" data-c="close"></div>${html}`;
    el.hidden = false;
    requestAnimationFrame(() => el.classList.add("show"));
    el._close = () => {
      el.classList.remove("show"); document.removeEventListener("keydown", el._key);
      setTimeout(() => { if (!el.classList.contains("show")) el.hidden = true; }, 200);
      if (lastFocus && lastFocus.isConnected) lastFocus.focus({ preventScroll: true });
    };
    document.removeEventListener("keydown", el._key);
    el._key = (e) => { if (e.key === "Escape") el._close(); };
    document.addEventListener("keydown", el._key);
    return el;
  }

  // ---------------------------------------------------------------- выбор монет
  async function pick() {
    const chosen = new Set(get());
    let q = "", journal = [], how = "manual";
    const el = sheet("cn-pick", `<div class="inst-card cn-card" role="dialog" aria-modal="true" aria-labelledby="cn-h">
        <button class="inst-x" data-c="close" aria-label="${_t("Закрыть")}">×</button>
        <b class="inst-h" id="cn-h">${_t("Мои монеты")}</b>
        <p class="cn-sub">${_t("Покажем новости только по ним. Список хранится на этом устройстве.")}</p>
        <button class="cn-jr" type="button" data-c="journal" hidden></button>
        <input class="cn-in" type="text" maxlength="12" autocapitalize="characters" autocomplete="off" autocorrect="off" spellcheck="false"
          placeholder="${_t("Найти или добавить тикер")}" aria-label="${_t("Найти или добавить тикер")}">
        <div class="cn-grid"></div>
        <button class="inst-btn" type="button" data-c="save"></button>
      </div>`);
    const grid = el.querySelector(".cn-grid"), input = el.querySelector(".cn-in"), save = el.querySelector('[data-c="save"]'), jr = el.querySelector(".cn-jr");
    const draw = () => {
      const all = catalog(), known = new Set(all.map((c) => c[0]));
      const list = [...chosen].filter((c) => !known.has(c)).map((c) => [c, ""]).concat(all)
        .filter(([t, n]) => !q || t.includes(q) || n.toUpperCase().includes(q));
      const add = q && okTicker(q) && !known.has(q) && !chosen.has(q);
      grid.innerHTML = (add ? `<button type="button" class="cn-c add" data-t="${esc(q)}"><b>+ ${esc(q)}</b><small>${_t("Добавить")}</small></button>` : "")
        + list.map(([t, n]) => `<button type="button" class="cn-c ${chosen.has(t) ? "on" : ""}" data-t="${esc(t)}" aria-pressed="${chosen.has(t)}"><b>${esc(t)}</b><small>${esc(n && n !== t ? n : "")}</small></button>`).join("")
        || `<p class="cn-none">${_t("Ничего не нашлось")}</p>`;
      save.textContent = chosen.size ? `${_t("Готово")} · ${chosen.size}` : _t("Готово");
      const rest = journal.filter((c) => !chosen.has(c));
      jr.hidden = !rest.length;
      if (rest.length) jr.innerHTML = `<b>${_t("Взять из журнала")}</b><small>${esc(rest.slice(0, 6).join(", "))}${rest.length > 6 ? "…" : ""}</small>`;
    };
    draw();
    input.addEventListener("input", () => { q = input.value.trim().toUpperCase(); draw(); });
    input.addEventListener("keydown", (e) => { if (e.key !== "Enter") return; e.preventDefault(); const b = grid.querySelector(".cn-c"); if (q && b) b.click(); });
    el.onclick = (e) => {
      const c = e.target.closest("[data-t]"), a = e.target.closest("[data-c]");
      if (c) {
        const t = c.dataset.t;
        if (chosen.has(t)) chosen.delete(t); else if (chosen.size < MAX) chosen.add(t);
        if (q) { q = ""; input.value = ""; }
        const y = grid.scrollTop; draw(); grid.scrollTop = y;
        const b = grid.querySelector(`[data-t="${t}"]`); if (b) b.focus({ preventScroll: true });
      } else if (a && a.dataset.c === "journal") { journal.slice(0, MAX).forEach((x) => { if (chosen.size < MAX) chosen.add(x); }); how = "journal"; draw(); }
      else if (a && a.dataset.c === "save") { set([...chosen], how); el._close(); }
      else if (a) el._close();
    };
    journal = await fromJournal();
    draw();
  }
  /* ряд монет для «Что нового» и тура: популярные + уже выбранные + из журнала. cb(list) — сразу и при каждом нажатии */
  async function chips(box, start, cb) {
    const chosen = new Set(start || []);
    const draw = (jr) => {
      const list = [...new Set([...chosen, ...(jr || []).slice(0, 4), ...POPULAR.map((c) => c[0])])].slice(0, 12);
      box.innerHTML = list.map((t) => `<button type="button" class="wn-c ${chosen.has(t) ? "on" : ""}" data-coin="${esc(t)}" aria-pressed="${chosen.has(t)}">${esc(t)}</button>`).join("");
    };
    draw();
    box.classList.add("wn-chips");
    box.onclick = (e) => {
      const b = e.target.closest("[data-coin]");
      if (!b) return;
      const t = b.dataset.coin, on = !chosen.has(t);
      if (on) chosen.add(t); else chosen.delete(t);
      b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
      cb([...chosen]);
    };
    cb([...chosen]);
    const jr = await fromJournal();
    if (jr.length && box.isConnected) draw(jr);
  }
  async function fromJournal() {
    try { return window.Journal && window.Journal.symbols ? (await window.Journal.symbols()).filter(okTicker) : []; } catch (e) { return []; }
  }

  // ---------------------------------------------------------------- карточка новости
  const W = 1080, PAD = 84;
  const MARK = ["M46.5 18A38 38 0 0 0 46.5 94Z", "M53.5 6A38 38 0 0 1 53.5 82Z"];
  const CJK = /[\u3040-\u30ff\u3400-\u9fff]/;
  function wrap(c, text, width) {
    const words = CJK.test(text) ? Array.from(text) : text.split(/\s+/), glue = CJK.test(text) ? "" : " ";
    const out = []; let line = "";
    for (const w of words) {
      const next = line ? line + glue + w : w;
      if (c.measureText(next).width <= width || !line) line = next; else { out.push(line); line = w; }
    }
    if (line) out.push(line);
    return out;
  }
  const clip = (lines, n) => (lines.length <= n ? lines : lines.slice(0, n - 1).concat(lines[n - 1].replace(/[\s,.;:—-]+$/, "") + "…"));

  /* card: {title, why, coins[], theme, bias, biasText, sources, ts, rx: [{t, c}]} */
  async function draw(card) {
    const F = getComputedStyle(document.body).fontFamily;
    try { await Promise.all(["600 60px", "500 34px", "400 38px"].map((x) => document.fonts.load(`${x} Inter`, card.title + (card.why || "") + "Aя"))); } catch (e) { /* системный шрифт */ }
    const cv = document.createElement("canvas"), c = cv.getContext("2d");
    const font = (w, s) => { c.font = `${w} ${s}px ${F}`; };
    const inner = W - PAD * 2;
    // заголовок: подбираем размер, чтобы уместился
    let size = card.why ? 64 : 76, title;
    const maxLines = card.why ? 6 : 7;
    for (; ; size -= 4) { font(600, size); title = wrap(c, card.title, inner); if (title.length <= maxLines || size <= 44) break; }
    title = clip(title, maxLines);
    font(400, 38);
    const why = card.why ? clip(wrap(c, card.why, inner - 80), 9) : [];
    const lh = Math.round(size * 1.22), top = 270, boxH = why.length ? 126 + why.length * 54 : 0;
    const need = top + title.length * lh + (boxH ? 48 + boxH : 0) + 90 + 190 + ((card.rx || []).length ? 120 : 0);
    const H = Math.max(card.why ? 1350 : 1080, need);
    cv.width = W; cv.height = H;
    c.fillStyle = "#090B0F"; c.fillRect(0, 0, W, H);
    // знак и логотип
    c.fillStyle = "#F4F3EF";
    c.save(); c.translate(PAD - 6, 78); c.scale(0.62, 0.62); MARK.forEach((d) => c.fill(new Path2D(d))); c.restore();
    const word = document.querySelector(".brand-word path");
    if (word) { c.save(); c.translate(PAD + 74, 91); c.scale(0.36, 0.36); document.querySelectorAll(".brand-word")[0].querySelectorAll("path").forEach((p) => c.fill(new Path2D(p.getAttribute("d")))); c.restore(); }
    else { font(600, 40); c.fillText("CANDEL", PAD + 74, 122); }
    c.fillStyle = "#8D9299"; font(500, 28); c.textAlign = "right";
    c.fillText(new Date(card.ts || Date.now()).toLocaleDateString(I18.locale, { day: "numeric", month: "long", timeZone: "Europe/Moscow" }), W - PAD, 120);
    c.textAlign = "left";
    // тема и монеты
    c.fillStyle = "#C6AE83"; font(600, 32);
    c.fillText(clip(wrap(c, [(card.coins || []).slice(0, 5).join(" · "), card.theme].filter(Boolean).join("  —  "), inner), 1)[0] || "", PAD, 222);
    c.fillStyle = "#F4F3EF"; font(600, size);
    let y = top + size;
    title.forEach((l) => { c.fillText(l, PAD, y); y += lh; });
    y += 48 - (lh - size);
    if (why.length) {
      c.fillStyle = "#14171C"; c.beginPath();
      if (c.roundRect) c.roundRect(PAD, y, inner, boxH, 28); else c.rect(PAD, y, inner, boxH);
      c.fill();
      c.fillStyle = "#8D9299"; font(600, 28); c.fillText(_t("Что это значит для рынка"), PAD + 40, y + 60);
      c.fillStyle = "#C4C7CC"; font(400, 38);
      why.forEach((l, n) => c.fillText(l, PAD + 40, y + 120 + n * 54));
    }
    // низ: реакция рынка, настрой, источники, адрес
    const fy = H - 84;
    if ((card.rx || []).length) {
      c.fillStyle = "#8D9299"; font(600, 28); c.fillText(_t("За час после новости"), PAD, fy - 168);
      font(600, 40); let rxX = PAD;
      card.rx.forEach((x) => {
        const w = c.measureText(x.t).width;
        if (rxX + w > W - PAD) return;
        c.fillStyle = x.c === "up" ? "#3FB68B" : x.c === "down" ? "#E0645A" : "#C4C7CC"; c.fillText(x.t, rxX, fy - 112); rxX += w + 44;
      });
    }
    c.strokeStyle = "rgba(255,255,255,.1)"; c.lineWidth = 2; c.beginPath(); c.moveTo(PAD, fy - 74); c.lineTo(W - PAD, fy - 74); c.stroke();
    font(500, 30);
    let x = PAD;
    if (card.biasText) {
      c.fillStyle = card.bias === "bullish" ? "#3FB68B" : card.bias === "bearish" ? "#E0645A" : "#8D9299";
      c.fillText(card.biasText, x, fy - 14); x += c.measureText(card.biasText).width + 28;
    }
    const addr = (CFG.appUrl || "https://candel.pages.dev/").replace(/^https?:\/\//, "").replace(/\/$/, "");
    c.textAlign = "right"; c.fillStyle = "#F4F3EF"; font(600, 30); c.fillText(addr, W - PAD, fy - 14);
    const room = W - PAD - c.measureText(addr).width - 40 - x;
    c.textAlign = "left"; c.fillStyle = "#8D9299"; font(500, 30);
    if (card.sources && room > 120) c.fillText(clip(wrap(c, card.sources, room), 1)[0], x, fy - 14);
    c.fillStyle = "#60656D"; font(400, 24); c.fillText(_t("Не финансовый совет."), PAD, fy + 32);
    return cv;
  }

  function shareLink() {
    if (inTG && CFG.tgBot) return `https://t.me/${CFG.tgBot}?startapp=share_news`;
    const base = (CFG.appUrl || "https://candel.pages.dev/").replace(/\/?$/, "/");
    return `${base}?utm_source=share&utm_medium=news_card#news`;
  }
  async function share(card) {
    goal("news_share_open");
    const link = shareLink();
    const text = card.title + (card.why ? `\n\n${card.why}` : "");
    const cv = await draw(card);
    const url = cv.toDataURL("image/png");
    const blob = await new Promise((res) => cv.toBlob(res, "image/png"));
    const file = blob && window.File ? new File([blob], "candel-news.png", { type: "image/png" }) : null;
    let canFile = false;
    try { canFile = !!(file && navigator.canShare && navigator.canShare({ files: [file] })); } catch (e) { /* noop */ }
    const mobileTG = inTG && /ios|android/.test(tg.platform || "");
    const el = sheet("cn-share", `<div class="inst-card cn-card" role="dialog" aria-modal="true" aria-labelledby="cn-sh">
        <button class="inst-x" data-c="close" aria-label="${_t("Закрыть")}">×</button>
        <b class="inst-h" id="cn-sh">${_t("Поделиться новостью")}</b>
        <img class="cn-img" src="${url}" alt="${esc(card.title)}">
        ${canFile ? `<button class="inst-btn" type="button" data-c="file">${_t("Отправить картинку")}</button>`
          : mobileTG ? `<p class="cn-sub">${_t("Чтобы сохранить картинку, нажми на неё и удерживай.")}</p>` : `<button class="inst-btn" type="button" data-c="save">${_t("Скачать картинку")}</button>`}
        <div class="cn-row"><button class="inst-btn alt" type="button" data-c="tg">${_t("Текст в Telegram")}</button>
        <button class="inst-btn alt" type="button" data-c="copy">${_t("Скопировать ссылку")}</button></div>
      </div>`);
    el.onclick = async (e) => {
      const b = e.target.closest("[data-c]");
      if (!b) return;
      const k = b.dataset.c;
      if (k === "close") return el._close();
      if (k === "file") {
        try { await navigator.share({ files: [file], text: `${card.title}\n${link}` }); goal("news_share", { how: "file" }); } catch (er) { /* отменили */ }
      } else if (k === "save") {
        const a = document.createElement("a"); a.href = url; a.download = "candel-news.png"; document.body.appendChild(a); a.click(); a.remove(); goal("news_share", { how: "download" });
      } else if (k === "tg") {
        const u = `https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent(text)}`;
        if (inTG && tg.openTelegramLink) tg.openTelegramLink(u); else window.open(u, "_blank", "noopener");
        goal("news_share", { how: "telegram" });
      } else if (k === "copy") {
        let ok = false;
        try { await navigator.clipboard.writeText(link); ok = true; } catch (er) { /* запасной способ ниже */ }
        if (!ok) { const ta = document.createElement("textarea"); ta.value = link; ta.style.cssText = "position:fixed;opacity:0"; document.body.appendChild(ta); ta.select(); try { ok = document.execCommand("copy"); } catch (er) { /* noop */ } ta.remove(); }
        b.textContent = ok ? _t("Ссылка скопирована ✓") : link;
        if (ok) goal("news_share", { how: "copy" });
      }
    };
  }

  window.MyCoins = { get, set, pick, chips, fromJournal, has, headline, headlines, load, share, seenAt, markSeen,
    updated: () => (feed && feed.updated) || null, onChange: (fn) => { onChange = fn; }, _draw: draw };
})();
