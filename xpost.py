"""Посты для X-аккаунта CANDEL: «новость → что сделала цена за первый час». Черновики уходят в Buffer.

  python xpost.py --mode preview   # показать пост и карточку, проверить Buffer, ничего не создавать
  python xpost.py --mode draft     # черновик в Buffer + сообщение владельцу в Telegram (одобряет человек)
  python xpost.py --mode queue     # сразу в очередь Buffer — выйдет без одобрения

Правила:
  • Данные — из живой ленты приложения (data/coins.json): заголовки и измеренная реакция (newsreact.py).
  • ИИ только выбирает событие и пересказывает заголовок одной фразой. Проценты и «во сколько раз» подставляет код,
    а каждое число в пересказе должно быть в заголовке, иначе текст не принимается.
  • Нет сильного движения или подходящего события — поста нет. Это нормально.
  • Без ссылок, хэштегов, призывов и слов о причине: это совпадение по времени, а не доказанная связь.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets", "x")
APP_URL = "https://candel.pages.dev/"
BUFFER_API = "https://api.buffer.com"
BUFFER_UPLOAD = "https://uploads.buffer.com/uploads"
MIN_K = 2.5            # во сколько раз движение сильнее обычного часового
MIN_MOVE = 0.7         # и не меньше стольких процентов
LIMIT = 280
MAX_DRAFTS = 6         # столько неразобранных черновиков — новых не добавляем

# Заголовок сам пересказывает цену, прогноз, мнение или итоги года — «реакции» на такое не бывает
RECAP = re.compile(
    r"\?|\bin 20\d\d,|\b(prices?|slips?|slid(?:es?)?|falls?|fell|drops?|dropped|dips?|sinks?|tumbles?|plunges?|crash(?:es)?|slumps?|"
    r"surges?|soars?|jumps?|rall(?:y|ies|ied)|climbs?|rises?|rose|gains?|spikes?|rebounds?|zooms?|taps|"
    r"bulls?|bears?|bullish|bearish|outlook|forecasts?|predicts?|predictions?|analysts?|analysis|technical|"
    r"liquidations?|all-time high|market cap|volume|death cross|golden cross|"
    r"year in|biggest stories|top \d+|weekly|recap|newsletter|podcast|opinion|review|explained|why|how|"
    r"what to|here'?s|inside|meet|interview)\b", re.I)
# Не связываем с ценой чужую беду и политику
SENSITIVE = re.compile(r"\b(war|attacks?|strikes?|missiles?|killed|dead|deaths?|dies|died|suicide|murder|kidnap\w*|terror\w*|"
                       r"shooting|hostages?|earthquake|trump|biden|putin|zelensk\w+|netanyahu|israel|gaza|ukraine|iran|election)\b", re.I)
# В тексте поста: причина, призыв, реклама
BANNED = re.compile(r"https?://|www\.|#|@|\b(because|caused?|causing|due to|triggered?|sparked?|led to|thanks to|sends?|sent|"
                    r"buy(?!s? back)|sell now|long now|short now|sign up|try|download|join|follow us|don'?t miss|guaranteed?|"
                    r"moon|pump|dump|explod\w+|massive|huge|insane|shocking|breaking)\b", re.I)

PROMPT = """Below are crypto headlines, each published right before an unusually large hourly price move of the coin it names.
Choose ONE that reports a concrete new event: a launch, upgrade, listing, transfer, hack, lawsuit, ruling, partnership,
fund or company decision. Do not choose opinions, price recaps, forecasts, year-in-review pieces, politics or tragedies.
Prefer the event a crypto trader would find most interesting. If none fits, set "pick" to 0.

Then retell the chosen headline in plain English in ONE sentence for an X post.
Rules for "event": 40 to 125 characters; ends with a period; past tense; facts only from the headline; every number exactly as in
the headline; do not mention price moves, reasons or consequences; no hype, no hashtags, no links, no emoji, no quotes;
do not copy the headline word for word.

Headlines:
{heads}

Answer with JSON only, in English: {{"pick": <number>, "event": "<sentence>"}}"""


def log(msg: str) -> None:
    print(f"[x] {msg}", file=sys.stderr, flush=True)


def pub_time(i: dict) -> datetime:
    return datetime.fromisoformat(i.get("ts0") or i["ts"])


# ---------------------------------------------------------------- отбор
def candidates(items: list[dict], now: datetime, hours: float) -> list[dict]:
    """Свежие новости с законченным измерением и сильным движением, от самого необычного."""
    out = []
    for i in items:
        try:
            t = pub_time(i)
        except (KeyError, ValueError, TypeError):
            continue
        title = i.get("title_en") or ""
        rx = [r for r in i.get("rx") or [] if r.get("k") and r.get("unit") == "pct"]
        if not i.get("rx_full") or not rx or not timedelta(0) <= now - t <= timedelta(hours=hours):
            continue
        top = max(rx, key=lambda r: r["k"])
        if top["k"] < MIN_K or abs(top["value"]) < MIN_MOVE or RECAP.search(title) or SENSITIVE.search(title):
            continue
        # второй актив показываем, только если он тоже заметно двинулся
        rx = [top] + [r for r in rx if r is not top and r["k"] >= 2][:1]
        near = [o for o in items if o is not i and top["asset"] in (o.get("coins") or [])
                and abs(_ts(o) - t.timestamp()) <= 3600]
        out.append({"title": title, "outlet": i.get("outlet") or "", "t": t, "rx": rx, "top": top, "crowded": bool(near)})
    return sorted(out, key=lambda c: -c["top"]["k"])


def _ts(i: dict) -> float:
    try:
        return pub_time(i).timestamp()
    except (KeyError, ValueError, TypeError):
        return 0.0


# ---------------------------------------------------------------- текст
def pct(v: float) -> str:
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.2f}%"


def x_len(text: str) -> int:
    """Длина по правилам X: латиница и обычные знаки — 1, остальное (в том числе «−») — 2."""
    return sum(1 if o <= 4351 or 8192 <= o <= 8205 or 8208 <= o <= 8223 or 8242 <= o <= 8247 else 2 for o in map(ord, text))


def _nums(s: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", s)}


def check_event(event: str, title: str) -> str:
    """Пустая строка — пересказ годится, иначе причина отказа."""
    if not 25 <= len(event) <= 140:
        return f"длина {len(event)}"
    if re.search(r"[А-Яа-яЁё]", event):
        return "не по-английски"
    extra = _nums(event) - _nums(title)
    if extra:
        return f"чисел нет в заголовке: {sorted(extra)}"
    m = BANNED.search(event)
    # слово, которое есть в самом заголовке («sent», «sells»), — это факт, а не наша оценка
    if m and m.group(0).lower() not in title.lower():
        return f"запрещённое: {m.group(0)!r}"
    names = {w.lower() for w in re.findall(r"\b[A-Z][A-Za-z.]{2,}", event[1:])}
    known = title.lower().replace(".", "") + " bitcoin ethereum ether solana xrp dogecoin btc eth"
    alien = [w for w in names if w.replace(".", "") not in known]
    if alien:
        return f"имён нет в заголовке: {alien}"
    return ""


def write_event(cands: list[dict], llm_json) -> tuple[dict, str] | None:
    pool, note, misses = cands[:6], "", 0
    while pool and misses < 4:
        heads = "\n".join(f"{n}. {c['title']}" for n, c in enumerate(pool, 1))
        d = llm_json(PROMPT.format(heads=heads) + note, max_tokens=300)
        try:
            n = int(d.get("pick") or 0)
        except (TypeError, ValueError):
            n = 0
        if not 1 <= n <= len(pool):
            log("ИИ не нашёл среди заголовков события для поста")
            return None
        event = re.sub(r"\s+", " ", str(d.get("event") or "")).strip()
        if event and event[-1] not in ".!":
            event += "."
        bad = check_event(event, pool[n - 1]["title"])
        if not bad:
            return pool[n - 1], event
        misses += 1
        log(f"пересказ отклонён ({bad}): {event!r}")
        note = f'\n\nYour previous sentence was rejected: "{event}". Follow every rule for "event" exactly, use only words and numbers supported by the headline.'
        if misses % 2 == 0:      # со второй попытки не вышло — берём другую новость
            pool.pop(n - 1)
            note = ""
    return None


def build_text(c: dict, event: str) -> str:
    """Несколько разных форм: X не любит почти одинаковые автопосты, да и читать их скучно."""
    top, coin = c["top"], c["top"]["asset"]
    lines = "\n".join(f"{r['asset']} {pct(r['value'])}" for r in c["rx"])
    inline = ", ".join(f"{r['asset']} {pct(r['value'])}" for r in c["rx"])
    typ = abs(top["value"]) / top["k"]
    k = f"{top['k']:.1f}".rstrip("0").rstrip(".")
    caveat = ("Other headlines landed in the same hour, so read it as timing, not cause." if c["crowded"] else
              ["Timing, not proof of cause.", "Same hour, not necessarily the reason.", "Correlation, not a verdict."][int(c["t"].timestamp()) // 60 % 3])
    forms = [
        f"{event}\n\nThe first hour after the story:\n{lines}\n\nAbout {k}x {coin}'s usual hourly move.\n\n{caveat}",
        f"{event}\n\nWhat the next hour looked like: {inline}.\n\nA normal hour for {coin} is around {typ:.2f}%. This one was {k}x that.\n\n{caveat}",
        f"{inline} in one hour.\n\nThat was the hour after this story: {event[0].upper() + event[1:]}\n\n{coin} usually moves about {typ:.2f}% an hour.\n\n{caveat}",
        f"{event}\n\n60 minutes later:\n{lines}\n\n{k}x a typical hour for {coin}. {caveat}",
    ]
    start = c["t"].toordinal() % len(forms)
    for f in forms[start:] + forms[:start]:
        if x_len(f) <= LIMIT:
            return f
    return f"{event}\n\nNext hour: {inline}. Timing, not proof of cause."


# ---------------------------------------------------------------- карточка
def price_path(asset: str, t: datetime, value: float) -> list[tuple[float, float]]:
    """5-минутные цены за час до новости и час после (минуты от публикации, цена закрытия)."""
    try:
        import newsreact
        from event_results import series_for
        s = series_for(newsreact._coin(asset)[1])
    except Exception as e:  # noqa: BLE001
        log(f"нет свечей для графика: {type(e).__name__}")
        return []
    t0 = t.timestamp()
    path = [((x + 300 - t0) / 60, p) for x, p in s if -3900 <= x + 300 - t0 <= 3600]
    before = [p for m, p in path if m <= 0]
    # график обязан показывать ту же цифру, что и подпись; не сходится (другая биржа, дыра в данных) — без графика
    if not before or abs((path[-1][1] / before[-1] - 1) * 100 - value) > 0.06:
        log(f"график не сходится с измерением ({len(path)} точек) — карточка без него")
        return []
    return path


def _plain(s: str) -> str:
    """Шрифт карточки — латиница: диакритику и редкие знаки упрощаем, чтобы не было пустых квадратов."""
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch if ord(ch) < 0x250 or ch in "−–—’‘“”…·×" else (unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode() or " ") for ch in s)


def draw_card(c: dict, event: str, path: list[tuple[float, float]], out: str) -> str:
    from PIL import Image, ImageDraw, ImageFont
    S, W, H = 2, 1600, 900   # рисуем вдвое крупнее и уменьшаем — линии получаются гладкими
    bg, ink, dim, line = (16, 18, 22), (244, 243, 239), (150, 153, 160), (44, 47, 54)
    up, down = (62, 178, 134), (224, 98, 88)
    font = lambda n, s: ImageFont.truetype(os.path.join(ASSETS, f"Inter-{n}.ttf"), s * S)  # noqa: E731
    im = Image.new("RGB", (W * S, H * S), bg)
    d = ImageDraw.Draw(im, "RGBA")
    P = lambda *v: [x * S for x in v]  # noqa: E731
    text = lambda x, y, s, f, fill, anchor="ls": d.text((x * S, y * S), _plain(s), font=f, fill=fill, anchor=anchor)  # noqa: E731

    logo = Image.open(os.path.join(ASSETS, "logo.png")).convert("RGBA")
    lh = 44 * S
    logo = logo.resize((round(logo.width * lh / logo.height), lh), Image.LANCZOS)
    im.paste(logo, (90 * S, 78 * S), logo)
    text(1510, 112, "First hour after the news", font("Medium", 26), dim, "rs")

    # событие: кегль подбираем, чтобы влезло в 3 строки
    for size in (58, 52, 46, 41, 37):
        f, rows, cur = font("SemiBold", size), [], ""
        for w in _plain(event).split():
            nxt = f"{cur} {w}".strip()
            if d.textlength(nxt, font=f) > 1420 * S and cur:
                rows.append(cur)
                cur = w
            else:
                cur = nxt
        rows.append(cur)
        if len(rows) <= (2 if size > 46 else 3):
            break
    y = 240
    for r in rows:
        text(90, y, r, f, ink)
        y += round(size * 1.24)

    top = c["top"]
    col = up if top["value"] > 0 else down
    base = 530
    text(90, base, top["asset"], font("Medium", 40), dim)
    text(86, base + 104, pct(top["value"]), font("SemiBold", 108), col)
    k = f"{top['k']:.1f}".rstrip("0").rstrip(".")
    text(90, base + 160, f"{k}× a typical hour", font("Medium", 30), dim)
    for r in c["rx"][1:]:
        text(90, base + 214, f"{r['asset']} {pct(r['value'])}", font("Medium", 34), up if r["value"] > 0 else down)

    pre = [p for m, p in path if m <= 0]
    if len(path) >= 16 and pre and path[-1][0] >= 50:
        x0, x1, y0, y1 = 760, 1510, 430, 725
        lo, hi = min(p for _, p in path), max(p for _, p in path)
        m0, m1 = path[0][0], path[-1][0]
        X = lambda m: x0 + (m - m0) / (m1 - m0) * (x1 - x0)  # noqa: E731
        Y = lambda p: y1 - (p - lo) / ((hi - lo) or 1) * (y1 - y0)  # noqa: E731
        d.rectangle(P(X(0), y0 - 34, x1, y1 + 24), fill=(*col, 20))
        for q in range(round(y0) - 34, round(y1) + 24, 12):
            d.line(P(X(0), q, X(0), q + 6), fill=(*dim, 190), width=2 * S)
        d.line(P(x0, y1 + 24, x1, y1 + 24), fill=line, width=2 * S)
        # перелом линии — ровно в момент публикации, цена — последняя закрытая до него
        at0 = (0, pre[-1])
        a = [(X(m) * S, Y(p) * S) for m, p in path if m < 0] + [(X(0) * S, Y(at0[1]) * S)]
        b = [(X(0) * S, Y(at0[1]) * S)] + [(X(m) * S, Y(p) * S) for m, p in path if m > 0]
        d.line(a, fill=dim, width=4 * S, joint="curve")
        d.line(b, fill=col, width=6 * S, joint="curve")
        for (px, py), rad, fill in ((a[-1], 8, ink), (b[-1], 9, col)):
            d.ellipse([px - rad * S, py - rad * S, px + rad * S, py + rad * S], fill=fill)
        small = font("Medium", 24)
        text(x0, y1 + 62, "1h before", small, dim)
        text(X(0), y1 + 62, "Published", small, ink, "ms")
        text(x1, y1 + 62, "1h after", small, dim, "rs")
    src = f"Source: {c['outlet']}, {c['t'].astimezone(timezone.utc).strftime('%b')} {c['t'].astimezone(timezone.utc).day}. " if c["outlet"] else ""
    text(90, 856, src + "Timing, not proof of cause. Not financial advice.", font("Medium", 23), (112, 115, 122))
    im.resize((W, H), Image.LANCZOS).save(out)
    return out


# ---------------------------------------------------------------- Buffer
class BufferError(RuntimeError):
    pass


class Buffer:
    def __init__(self, key: str):
        self.h = {"Authorization": f"Bearer {key}"}
        self.org = self.channel = self.name = ""

    def gql(self, query: str, variables: dict | None = None) -> dict:
        r = requests.post(BUFFER_API, headers={**self.h, "Content-Type": "application/json"}, timeout=60,
                          json={"query": query, "variables": variables or {}})
        if r.status_code in (401, 403):
            raise BufferError("Buffer не принял ключ (HTTP %d). Создай новый: publish.buffer.com/settings/api, отметь все права, "
                              "и обнови секрет BUFFER_API_KEY" % r.status_code)
        try:
            j = r.json()
        except ValueError:
            raise BufferError(f"Buffer: HTTP {r.status_code}, ответ не JSON") from None
        if j.get("errors"):
            raise BufferError("Buffer: " + "; ".join(str(e.get("message"))[:200] for e in j["errors"][:3]))
        return j.get("data") or {}

    def connect(self, want: str = "") -> str:
        """Находит подключённый X-аккаунт. Если их несколько — нужен BUFFER_CHANNEL_ID."""
        orgs = ((self.gql("query { account { organizations { id name } } }").get("account") or {}).get("organizations")) or []
        found = []
        for o in orgs:
            q = "query { channels(input: { organizationId: %s }) { id name service isDisconnected } }" % json.dumps(o["id"])
            for ch in self.gql(q).get("channels") or []:
                if ch.get("service") == "twitter" and (not want or ch["id"] == want):
                    found.append((o["id"], ch))
        if not found:
            raise BufferError("в Buffer не найден подключённый X-аккаунт")
        if len(found) > 1:
            raise BufferError("в Buffer несколько X-аккаунтов: " + ", ".join(f"{c['name']} = {c['id']}" for _, c in found)
                              + ". Впиши нужный id в переменную BUFFER_CHANNEL_ID")
        self.org, ch = found[0]
        if ch.get("isDisconnected"):
            log(f"::warning::Buffer пишет, что X-аккаунт {ch['name']} отключён — если посты не выходят, подключи его заново")
        self.channel, self.name = ch["id"], ch["name"]
        return self.name

    def recent(self) -> list[dict]:
        """Последние посты канала (черновики, очередь, опубликованные) — чтобы не повторяться."""
        d = self.gql("query { posts(first: 50, input: { organizationId: %s, filter: { channelIds: [%s], "
                     "status: [draft, scheduled, sending, sent] } }) { edges { node { id text status } } } }"
                     % (json.dumps(self.org), json.dumps(self.channel)))
        return [e["node"] for e in (d.get("posts") or {}).get("edges") or []]

    def upload(self, path: str) -> str:
        b64 = lambda s: base64.b64encode(s.encode()).decode()  # noqa: E731
        with open(path, "rb") as f:
            body = f.read()
        r = requests.post(BUFFER_UPLOAD, data=body, timeout=120, headers={
            **self.h, "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(body)),
            "Upload-Metadata": f"filename {b64(os.path.basename(path))},organizationId {b64(self.org)}"})
        if r.status_code == 403:
            raise BufferError("у ключа Buffer нет права загружать картинки (assets:write)")
        if r.status_code != 201:
            raise BufferError(f"картинка не загрузилась: HTTP {r.status_code} {r.text[:160]}")
        j = r.json()
        if j.get("status") != "ready":
            raise BufferError(f"картинка не готова: {j.get('status')}")
        return j["id"]

    def create(self, text: str, asset: str, alt: str, draft: bool) -> str:
        # повторов при сбое сети нет намеренно: пост мог создаться, и вышел бы дубль
        q = """mutation($i: CreatePostInput!) { createPost(input: $i) {
                 ... on PostActionSuccess { post { id status } }
                 ... on MutationError { message } } }"""
        i = {"channelId": self.channel, "text": text, "schedulingType": "automatic", "mode": "addToQueue",
             "aiAssisted": True, "saveToDraft": draft}
        if asset:
            i["assets"] = [{"image": {"id": asset, "metadata": {"altText": alt}}}]
        res = self.gql(q, {"i": i}).get("createPost") or {}
        if not res.get("post"):
            raise BufferError("пост не создан: " + str(res.get("message") or "пустой ответ"))
        return res["post"]["id"]


def is_repeat(c: dict, posts: list[dict]) -> bool:
    """Уже был пост с той же цифрой по той же монете."""
    mark = f"{c['top']['asset']} {pct(c['top']['value'])}"
    return any(mark in (p.get("text") or "") for p in posts)


# ---------------------------------------------------------------- уведомление владельцу
def owner_chat() -> str:
    """Только личный чат: каналы и группы (@имя, −100…) черновики видеть не должны."""
    ids = [os.getenv("X_NOTIFY_CHAT_ID") or ""] + (os.getenv("TELEGRAM_CHAT_ID") or "").split(",")
    return next((i.strip() for i in ids if i.strip().isdigit()), "")


def notify(text: str, photo: str = "") -> None:
    token, chat = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip(), owner_chat()
    if not token or not chat:
        log("уведомление не отправлено: нет токена или личного chat id")
        return
    kb = json.dumps({"inline_keyboard": [[{"text": "Открыть Buffer", "url": "https://publish.buffer.com"}]]})
    base = f"https://api.telegram.org/bot{token}/"
    try:
        if photo:
            with open(photo, "rb") as f:
                r = requests.post(base + "sendPhoto", data={"chat_id": chat, "caption": text[:1024], "reply_markup": kb},
                                  files={"photo": f}, timeout=60)
        else:
            r = requests.post(base + "sendMessage", json={"chat_id": chat, "text": text, "reply_markup": json.loads(kb)}, timeout=30)
        if not r.json().get("ok"):
            log(f"Telegram: {r.json().get('description')}")
    except Exception as e:  # noqa: BLE001 — в тексте ошибки requests есть адрес с токеном, печатаем только тип
        log(f"Telegram: {type(e).__name__}")


# ---------------------------------------------------------------- запуск
def lookback(now: datetime) -> float:
    """Запуски Пн, Ср, Пт, Вс: окно — ровно с прошлого запуска, чтобы удалённый черновик не вернулся."""
    return float(os.getenv("X_LOOKBACK_HOURS") or (24 if now.weekday() == 0 else 48))


def load_items() -> list[dict]:
    url = (os.getenv("WEBAPP_URL") or APP_URL).rstrip("/") + "/data/coins.json"
    r = requests.get(url, params={"t": int(datetime.now().timestamp())}, headers={"User-Agent": "CANDEL xpost"}, timeout=30)
    r.raise_for_status()
    return r.json().get("items") or []


def run(mode: str, out: str) -> int:
    import bot
    now = datetime.now(timezone.utc)
    key = (os.getenv("BUFFER_API_KEY") or "").strip()
    buf, posts = None, []
    if key:
        buf = Buffer(key)
        log(f"Buffer: X-аккаунт {buf.connect((os.getenv('BUFFER_CHANNEL_ID') or '').strip())}")
        posts = buf.recent()
        log(f"Buffer: недавних постов {len(posts)}, черновиков {sum(p.get('status') == 'draft' for p in posts)}")
    elif mode != "preview":
        raise BufferError("секрет BUFFER_API_KEY не задан")
    else:
        log("BUFFER_API_KEY не задан — показываю только пост")
    if mode == "draft" and sum(p.get("status") == "draft" for p in posts) >= MAX_DRAFTS:
        log(f"уже {MAX_DRAFTS} неразобранных черновиков — новый не создаю")
        return 0

    cands = [c for c in candidates(load_items(), now, lookback(now)) if not is_repeat(c, posts)]
    log(f"подходящих новостей: {len(cands)}")
    for c in cands[:6]:
        log(f"  {c['top']['asset']} {pct(c['top']['value'])} · {c['top']['k']}x · {c['title']}")
    if not cands:
        log("сильных движений после новостей не было — поста нет")
        return 0
    got = write_event(cands, bot.llm_json)
    if not got:
        log("поста нет")
        return 0
    c, event = got
    text = build_text(c, event)
    card = draw_card(c, event, price_path(c["top"]["asset"], c["t"], c["top"]["value"]), out)
    print(f"--- пост ({x_len(text)}/{LIMIT}) ---\n{text}\n---\nзаголовок: {c['title']} ({c['outlet']})\nкарточка: {card}")
    if mode == "preview":
        return 0

    alt = f"CANDEL card: {event} {c['top']['asset']} {pct(c['top']['value'])} in the first hour after publication."
    note = ""
    try:
        asset = buf.upload(card)
    except BufferError as e:      # без картинки пост всё равно полезен — но об этом надо сказать
        if mode == "queue":
            raise
        asset, note = "", f"\n\n⚠️ Без картинки: {e}. Она в этом сообщении — прикрепи вручную."
        log(str(e))
    pid = buf.create(text, asset, alt, draft=mode == "draft")
    log(f"создано в Buffer: {pid}")
    head = "📝 Черновик для X готов. Проверь и поставь в очередь:" if mode == "draft" else "✅ Пост для X встал в очередь:"
    notify(f"{head}\n\n{text}\n\nЗаголовок: {c['title']} ({c['outlet']}){note}", card)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["preview", "draft", "queue"], default="preview")
    ap.add_argument("--out", default="xcard.png", help="куда сохранить карточку")
    a = ap.parse_args()
    try:
        return run(a.mode, a.out)
    except BufferError as e:
        print(f"::error title=Buffer::{e}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
