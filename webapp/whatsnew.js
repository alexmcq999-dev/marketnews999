/* CANDEL — «Что нового»: интерактивное окно после обновления.
   • Один раз и только тем, кто уже пользовался приложением (опыт выбран до этого визита).
     Новых встречает выбор опыта и тур (tour.js) — там те же возможности показаны по ходу знакомства.
   • Три шага, в каждом можно попробовать: выбрать монеты, угадать реакцию рынка, увидеть карточку новости.
   • Открыть снова — из профиля («Что нового»).
   Новое обновление: сменить ID и шаги. */
(function () {
  "use strict";
  const ID = "candel-my-coins-2026-12", KEY = "amq-whatsnew";
  const I18 = window.I18N || { t: (s) => s, lang: "ru" }, _t = I18.t;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const goal = (n, x) => { if (window.CandelAnalytics) window.CandelAnalytics.goal(n, x); };
  const MC = window.MyCoins;
  const seen = () => { try { localStorage.setItem(KEY, ID); } catch (e) { /* noop */ } };
  if (!MC) return;

  // настоящие новости из ленты CANDEL за 25.12.2026 (CoinDesk) и измеренное движение BTC за час после них
  const QUIZ = [
    { id: "a", title: "Сбербанк открыл торговлю BTC и ETH для всех клиентов", v: "−1.58%", hit: true },
    { id: "b", title: "Биткоин поднялся выше $50 000 на рождественском ралли", v: "−0.11%", hit: false },
  ];
  const S = { i: 0, el: null, chips: null, picked: [], answer: null };

  const STEPS = [
    {
      title: "Новости по твоим монетам", text: "Отметь монеты, которыми торгуешь. Лента сразу подстроится.",
      html: () => `<div class="wn-coins"></div><div class="wn-live" aria-live="polite"></div>`,
      init: (box) => {
        const live = box.querySelector(".wn-live");
        const show = (list) => {
          S.picked = list;
          const items = list.length ? MC.headlines(list).slice(0, 2) : [];
          live.innerHTML = !list.length ? `<p class="wn-hint">${_t("Нажми на монету — покажем её последние новости.")}</p>`
            : items.length ? items.map((i) => `<div class="wn-news"><small><b>${esc(i.coins.filter((c) => list.includes(c)).slice(0, 2).join(" · "))}</b> ${esc(i.outlet)}</small><span>${esc(MC.headline(i))}</span></div>`).join("")
              : `<p class="wn-hint">${_t("По этим монетам пока тихо. Как только появится новость, она будет в ленте.")}</p>`;
        };
        MC.chips(box.querySelector(".wn-coins"), S.picked.length ? S.picked : MC.get(), show);
      },
    },
    {
      title: "Видно, как рынок отреагировал", text: "После какой новости BTC за час двигался сильнее обычного?",
      html: () => `<div class="wn-quiz" role="group">${QUIZ.map((q) => `<button type="button" class="wn-q${S.answer ? (q.hit ? " hit" : S.answer === q.id ? " miss" : "") : ""}" data-q="${q.id}" ${S.answer ? "disabled" : ""}>
          <span>${_t(q.title)}</span>${S.answer ? `<i class="rx ${q.hit ? "down" : "flat"}">BTC ${q.v}</i>` : ""}</button>`).join("")}</div>
        <div class="wn-live" aria-live="polite">${S.answer ? `<p class="wn-ans"><b>${S.answer === "a" ? _t("Верно!") : _t("Почти.")}</b> ${_t("−1.58% — это в 5 раз сильнее обычного часа, поэтому цвет. −0.11% — обычное колебание, в ленте оно серое.")}</p>`
          : `<p class="wn-hint">${_t("Обе новости вышли 25 декабря. Нажми на одну из них.")}</p>`}</div>`,
      init: (box) => box.querySelectorAll("[data-q]").forEach((b) => b.addEventListener("click", () => { S.answer = b.dataset.q; goal("whatsnew_quiz", { right: S.answer === "a" }); draw(); })),
    },
    {
      title: "Отправляй новость картинкой", text: "Кнопка «Поделиться» есть под каждой новостью: в чат уходит карточка с реакцией рынка.",
      html: () => `<div class="wn-img"><span class="pc-spin" aria-hidden="true"></span></div>`,
      init: async (box) => {
        const card = { title: _t(QUIZ[0].title), coins: ["BTC", "ETH"], sources: "CoinDesk", ts: "2026-12-25T12:30:00Z", rx: [{ t: "BTC −1.58%", c: "down" }, { t: "ETH −1.66%", c: "down" }] };
        try {
          const cv = await MC._draw(card), img = new Image();
          img.alt = card.title; img.src = cv.toDataURL("image/png");
          const slot = box.querySelector(".wn-img"); if (slot) slot.replaceChildren(img);
        } catch (e) { const slot = box.querySelector(".wn-img"); if (slot) slot.remove(); }
      },
    },
  ];

  function draw() {
    const st = STEPS[S.i], last = S.i === STEPS.length - 1, card = S.el.querySelector(".wn-card");
    card.innerHTML = `<button type="button" class="inst-x" data-wn="close" aria-label="${_t("Закрыть")}">×</button>
      <div class="wn-top"><span class="wn-tag">${_t("Что нового")}</span><span class="wn-dots" role="img" aria-label="${S.i + 1} / ${STEPS.length}">${STEPS.map((_, k) => `<i class="${k === S.i ? "on" : ""}"></i>`).join("")}</span></div>
      <h2 id="wn-t" tabindex="-1">${_t(st.title)}</h2><p>${_t(st.text)}</p>
      <div class="wn-body">${st.html()}</div>
      <div class="wn-nav">${S.i ? `<button type="button" class="wn-back" data-wn="back" aria-label="${_t("Назад")}">←</button>` : ""}
        <button type="button" class="wn-ok" data-wn="${last ? "done" : "next"}">${last ? _t("Открыть мои новости") : _t("Далее")}</button></div>`;
    st.init(card.querySelector(".wn-body"));
    const h = card.querySelector("h2"); if (h) h.focus({ preventScroll: true });
    card.scrollTop = 0;
  }
  function save() { if (S.picked.length && S.picked.join() !== MC.get().join()) MC.set(S.picked, "whatsnew"); }
  function close(how) {
    seen(); goal("whatsnew_close", { step: S.i + 1, how });
    document.removeEventListener("keydown", onKey);
    const el = S.el; S.el = null;
    el.classList.remove("show"); setTimeout(() => el.remove(), 200);
  }
  function onKey(e) { if (e.key !== "Escape" || !S.el) return; if (S.i === 0) save(); close("close"); }
  function open() {
    if (S.el) return;
    Object.assign(S, { i: 0, answer: null, picked: MC.get() });
    const el = S.el = document.createElement("div");
    el.className = "wn wn2";
    el.innerHTML = `<div class="wn-bg" data-wn="close"></div><div class="wn-card" role="dialog" aria-modal="true" aria-labelledby="wn-t"></div>`;
    document.body.appendChild(el);
    draw();
    requestAnimationFrame(() => el.classList.add("show"));
    el.addEventListener("click", (e) => {
      const b = e.target.closest("[data-wn]");
      if (!b) return;
      const k = b.dataset.wn;
      if (S.i === 0) save();           // выбранные монеты не теряются, даже если закрыть окно
      if (k === "next") { S.i++; draw(); }
      else if (k === "back") { S.i--; draw(); }
      else if (k === "done") { close("done"); if (window.McQ && window.McQ.openMine) window.McQ.openMine(); }
      else close("close");
    });
    document.addEventListener("keydown", onKey);
    goal("whatsnew_open");
  }

  window.WhatsNew = { open };

  let last = null, mode = null;
  try { last = localStorage.getItem(KEY); mode = localStorage.getItem("amq-mode"); } catch (e) { return; }
  if (last === ID) return;
  if (!mode) { seen(); return; }        // первый визит: покажет тур
  window.__whatsNew = true;             // тур в этот визит не запускаем: два окна подряд — много
  const busy = () => [...document.querySelectorAll("#preloader, #login, #onb, .pc.show, .jr.show, #pro.show, .inst.show, .tour.show")]
    .some((e) => !e.hidden && !e.classList.contains("done") && e.getBoundingClientRect().height > 0);
  let calm = 0, tries = 0;
  const timer = setInterval(() => {
    if (++tries > 600) return clearInterval(timer);
    if (busy()) { calm = 0; return; }
    if (++calm < 3) return;
    clearInterval(timer);
    open();
  }, 400);
})();
