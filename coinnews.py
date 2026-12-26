"""Новости по монетам — для ленты «Мои» в мини-приложении CANDEL.

В выпуске дайджеста около 8 новостей, и почти все про макро: фильтр по монете на них был бы пустым. Поэтому
отдельно, раз в час, собираем заголовки профильных изданий и размечаем их монетами.

  • Источники — RSS изданий и Google News, жёстко ограниченный их доменами (как в sources.py).
  • Монета определяется по ЗАГОЛОВКУ: тикер — только заглавными буквами, имя — в любом регистре. Имена, которые
    совпадают с обычными словами (Near, Optimism, Render…), принимаются только в однозначной форме.
  • Прогнозы цены, подборки «что купить» и реклама отсекаются.
  • Заголовки переводятся на языки приложения. Нет перевода — показывается оригинал.

Результат — data/coins.json: отдельный файл, чтобы не утяжелять app.json, который приложение качает каждые 5 минут.
Этими же правилами размечаются новости дайджеста и посты из X (tag_payload).
"""
from __future__ import annotations

import calendar
import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import feedparser
import requests

UA = "Mozilla/5.0 (CANDEL)"
TIMEOUT = 20
TTL_H = 72            # сколько часов новость живёт в ленте
TTL_RARE_H = 168      # …а для монет, о которых пишут редко, — до недели,
RARE_MIN = 3          # пока на монету не наберётся столько новостей
PER_COIN = 8          # не больше стольких новостей на монету
MAX_ITEMS = 160
MAX_TRANSLATE = 40    # новых заголовков на перевод за один запуск
MAX_ATTEMPTS = 3      # сколько раз пробуем перевести один заголовок

# тикер, название, поисковый запрос, дополнительные шаблоны имени (без учёта регистра).
# strict — тикер совпадает с обычным словом: одного тикера недостаточно, нужен контекст ($NEAR, «NEAR price»).
COINS: list[tuple] = [
    ("BTC", "Bitcoin", "Bitcoin", [r"bitcoin", r"биткоин\w*", r"биткойн\w*"]),
    ("ETH", "Ethereum", "Ethereum", [r"ethereum", r"ether", r"эфириум\w*", r"эфир"]),
    ("SOL", "Solana", "Solana", [r"solana", r"солан[аыеу]"]),
    ("XRP", "XRP", "XRP", [r"ripple"]),
    ("BNB", "BNB", "BNB", [r"bnb chain"]),
    ("DOGE", "Dogecoin", "Dogecoin", [r"dogecoin"]),
    ("ADA", "Cardano", "Cardano", [r"cardano"]),
    ("TRX", "TRON", "TRON", [r"tron network", r"tron dao", r"trondao", r"justin sun"]),
    ("HYPE", "Hyperliquid", "Hyperliquid", [r"hyperliquid"]),
    ("LINK", "Chainlink", "Chainlink", [r"chainlink"]),
    ("AVAX", "Avalanche", "Avalanche", [r"avalanche(?='s| foundation| network| blockchain| treasury| token| \(avax)"]),
    ("SUI", "Sui", "Sui", [r"sui network", r"sui foundation", r"sui blockchain"]),
    ("TON", "Toncoin", "Toncoin", [r"toncoin", r"ton foundation", r"the open network"]),
    ("NEAR", "NEAR Protocol", "NEAR Protocol", [r"near protocol", r"near foundation", r"near intents"]),
    ("DOT", "Polkadot", "Polkadot", [r"polkadot"]),
    ("LTC", "Litecoin", "Litecoin", [r"litecoin"]),
    ("BCH", "Bitcoin Cash", "Bitcoin Cash", [r"bitcoin cash"]),
    ("XLM", "Stellar", "Stellar", [r"stellar(?= network| development| blockchain| lumens)"]),
    ("HBAR", "Hedera", "Hedera", [r"hedera"]),
    ("ZEC", "Zcash", "Zcash", [r"zcash"]),
    ("XMR", "Monero", "Monero", [r"monero"]),
    ("UNI", "Uniswap", "Uniswap", [r"uniswap"]),
    ("AAVE", "Aave", "Aave", [r"aave"]),
    ("ARB", "Arbitrum", "Arbitrum", [r"arbitrum"]),
    ("OP", "Optimism", "Optimism", [r"optimism(?='s| network| foundation| mainnet| collective| superchain)", r"op mainnet", r"op labs"]),
    ("APT", "Aptos", "Aptos", [r"aptos"]),
    ("ATOM", "Cosmos", "Cosmos", [r"cosmos hub", r"cosmos(?= labs| ecosystem| blockchain)"]),
    ("ICP", "Internet Computer", "Internet Computer", [r"internet computer", r"dfinity"]),
    ("TAO", "Bittensor", "Bittensor", [r"bittensor"]),
    ("RENDER", "Render", "Render", [r"render network"]),
    ("ONDO", "Ondo", "Ondo", [r"ondo finance", r"ondo"]),
    ("ENA", "Ethena", "Ethena", [r"ethena"]),
    ("JUP", "Jupiter", "Jupiter Solana", [r"jupiter exchange", r"jupiter(?= dex| aggregator| perps)"]),
    ("PEPE", "Pepe", "PEPE coin", [r"pepe(?= coin| memecoin| token| price)"]),
    ("SHIB", "Shiba Inu", "Shiba Inu", [r"shiba inu"]),
    ("TRUMP", "Official Trump", "Trump memecoin", [r"trump(?:'s)? (?:meme ?coin|coin|token)"]),
    ("WLD", "Worldcoin", "Worldcoin", [r"worldcoin", r"world network"]),
    ("ASTER", "Aster", "Aster DEX", [r"aster(?= dex| token| exchange)"]),
]
# тикеры, которые в заголовке заглавными буквами почти всегда означают что-то другое
STRICT = {"NEAR", "LINK", "OP", "DOT", "HYPE", "TON", "TRUMP", "RENDER", "ICP", "UNI", "ATOM", "APT", "ARB", "PEPE"}
_CTX = r"(?=\s+(?:price|token|tokens|holders|rall|jumps|surg|soar|slid|drop|fall|gain|climb|etf|treasury|futures|traders|bulls|bears|unlock))"

HANDLES = {"solana": "SOL", "aeyakovenko": "SOL", "ethereum": "ETH", "vitalikbuterin": "ETH", "nearprotocol": "NEAR",
           "arbitrum": "ARB", "optimism": "OP", "avax": "AVAX", "aptos": "APT", "suinetwork": "SUI",
           "ton_blockchain": "TON", "polkadot": "DOT", "cardano": "ADA", "chainlink": "LINK", "uniswap": "UNI",
           "aave": "AAVE", "stanikulechov": "AAVE", "ripple": "XRP", "trondao": "TRX", "justinsuntron": "TRX",
           "bnbchain": "BNB", "saylor": "BTC", "hyperliquidx": "HYPE", "chameleon_jeff": "HYPE",
           "jupiterexchange": "JUP", "aster_dex": "ASTER"}


def _ticker_rx(t: str) -> str:
    return rf"\${t}\b|\b{t}(?:USDT|/USD[TC]?|-USD[TC]?)\b|\b{t}\b" + (_CTX if t in STRICT else "")


_RX = [(t, re.compile(_ticker_rx(t)), re.compile(r"(?<!\w)(?:" + "|".join(names) + r")(?!\w)", re.I))
       for t, _, _, names in COINS]
# имена, которые в крипто-издании с большой буквы однозначны, а в общей ленте — нет (лавина, космос, Юпитер)
_CRYPTO_RX = {t: re.compile(rf"(?<!\w){n}(?!\w)") for t, n in
              {"AVAX": r"(?<!Colorado )Avalanche", "SUI": "Sui", "ASTER": "Aster", "ATOM": r"(?<!York )Cosmos",
               "JUP": r"Jupiter(?=.*\b(?:Solana|DEX|DeFi|token|JUP|swap|lend|perps?|stablecoin)\b)|(?<=Solana DEX )Jupiter"}.items()}
_BCH = re.compile(r"bitcoin cash", re.I)
_LIST_RX = {t: re.compile(rf"(?<![\w$]){t}(?!\w)") for t, *_ in COINS}


def tag(title: str, assets: str = "", handle: str = "", crypto: bool = False) -> list[str]:
    """Монеты, о которых текст. assets — короткий список активов от ИИ: там тикеры однозначны.
    crypto — заголовок из крипто-издания: имена вроде Avalanche и тикеры вроде TON там означают монету."""
    title, assets = title or "", assets or ""
    out = []
    # «XRP and SOL dominate ETF flows as ZEC, HYPE emerge»: рядом с однозначным тикером строгие тоже однозначны
    listed = any(rx.search(title) for t, rx in _LIST_RX.items() if t not in STRICT)
    for t, tick, name in _RX:
        text = _BCH.sub(" ", title) if t == "BTC" else title
        if tick.search(text) or name.search(text) or _LIST_RX[t].search(assets) or name.search(assets) \
                or ((listed or crypto) and t in STRICT and _LIST_RX[t].search(title)) \
                or (crypto and t in _CRYPTO_RX and _CRYPTO_RX[t].search(title)):
            out.append(t)
    h = HANDLES.get(handle.lower().lstrip("@")) if handle else None
    if h and h not in out:
        out.append(h)
    return out


# ------------------------------------------------------------------ сбор
OUTLETS = {"coindesk": "CoinDesk", "the block": "The Block", "cointelegraph": "Cointelegraph", "decrypt": "Decrypt",
           "blockworks": "Blockworks", "dl news": "DL News", "crypto.news": "crypto.news", "u.today": "U.Today",
           "cryptoslate": "CryptoSlate", "beincrypto": "BeInCrypto", "the defiant": "The Defiant", "crypto briefing": "Crypto Briefing"}
# Запасные издания: пишут обо всех монетах, но много шума. Берём их, только если основные о монете почти молчат
BACKUP = {"crypto.news", "U.Today", "CryptoSlate", "BeInCrypto", "The Defiant", "Crypto Briefing"}
FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("Blockworks", "https://blockworks.co/feed"),
    ("crypto.news", "https://crypto.news/feed/"),
    ("U.Today", "https://u.today/rss"),
    ("CryptoSlate", "https://cryptoslate.com/feed/"),
    ("BeInCrypto", "https://beincrypto.com/feed/"),
]
FULL_EVERY_H = 12     # раз в столько часов спрашиваем Google News про все монеты,
PER_RUN = 12          # а между этим — про столько за запуск, по кругу
NOISE = re.compile(
    r"price predict\w*|price analys\w*|price forecast|could (?:hit|reach|surge|soar|rally|explode)|will .{0,40}(?:hit|reach) \$|"
    r"\bbest\b.{0,40}\b(?:buy|coins?|crypto|presale|wallets?|exchanges?|casinos?)|presale|sponsored|press release|"
    r"partner content|how to\b|podcast|newsletter|here'?s why|top \d+|\d+ (?:coins|altcoins|tokens) to|giveaway|casino|"
    r"what is\b|explained$|quiz|horoscope|"
    # служебные страницы изданий, которые Google News отдаёт как новости: рейтинги, конвертеры, котировки, видео
    r"risk rating|\bconverter\b|^\S+ to \S+ \||\bprices?(?:$|, | today| chart| index)|market cap(?:$| \|)|\bvideos?$|"
    r"^today in crypto|^crypto today|"
    # спорт: страницы рынков предсказаний, где команды — тёзки монет (Jupiter Links, Colorado Avalanche)
    r"\b(?:golf|nba|nhl|nfl|mlb|mls|ufc|tgl|premier league|champions league|super bowl|football club|playoffs?)\b|"
    # вечные страницы: «What price was Bitcoin on December 25?», «Solana vs Sui», «Uniswap (UNI)»
    r"\bprice\b.*\b(?:on|in) (?:january|february|march|april|may|june|july|august|september|october|november|december)\b|"
    r"^[\w. ]{2,30} vs\.? [\w. ]{2,30}(?:$|[:|])|^[\w. ]{2,30} \([A-Z]{2,8}\)(?:$| price| coin)", re.I)
# у запасных изданий отсекаем и кликбейт: сжигания, «кресты» на графике, шансы и теории
NOISE_BACKUP = re.compile(r"\bburn\w*|(?:death|golden|mini-?death) cross|\bodds\b|conspiracy|prediction|\bwhales?\b|on alert|legend\b|"
                          r"why is .* (?:up|down) today|price (?:hold|target)|morning crypto report|top weekly|joke|"
                          r"\b\d[\d,.]*% (?:surge|spike)|(?:surges?|spikes?|soars?) \d[\d,.]{3,}%|\?$", re.I)
RUBRIC = re.compile(r"^(?:morning minute|exclusive|breaking|update|the daily)\s*:\s*", re.I)


LAST_ERRORS: list[str] = []


def log(msg: str) -> None:
    print(f"[coins] {msg}", file=sys.stderr)


def _gnews(name: str, days: int) -> str:
    """Один простой запрос на монету. Сложный (несколько монет, список сайтов, исключения) Google принимает, но
    срок when: в нём не соблюдает и отдаёт старые статьи. Издания проверяем сами — в _parse."""
    exact = name in {"NEAR Protocol", "Bitcoin Cash", "Internet Computer", "Shiba Inu"}   # остальные пары слов — не имя, а подсказка
    q = (f'"{name}"' if exact else name) + f" crypto when:{days}d"
    return "https://news.google.com/rss/search?q=" + quote_plus(q) + "&hl=en-US&gl=US&ceid=US:en"


def _feeds(now: datetime | None = None, full: bool = True) -> list[tuple[str, str]]:
    names = [c[2] for c in COINS]
    rest = names[2:]
    if not full and now is not None:
        k = int(now.timestamp() // 3600) * PER_RUN % len(rest)
        rest = (rest + rest)[k:k + PER_RUN]
    return list(FEEDS) + [("", _gnews(n, 2)) for n in names[:2]] + [("", _gnews(n, 7)) for n in rest]


def _parse(outlet: str, content: bytes) -> list[dict]:
    items = []
    for e in feedparser.parse(content).entries:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        title = html.unescape(re.sub(r"<[^>]+>", "", e.get("title", ""))).strip()
        link = e.get("link", "")
        if not ts or not title or not link.startswith("https://"):
            continue
        src = outlet
        if not src:  # Google News: издание — в конце заголовка, чужие сайты отбрасываем
            m = re.search(r"\s+-\s+([^-]+)$", title)
            name = ((e.get("source") or {}).get("title") or (m.group(1) if m else "")).strip().lower()
            src = next((v for k, v in OUTLETS.items() if k in name), "")
            if not src:
                continue
            if m:
                title = title[: m.start()].strip()
        title = RUBRIC.sub("", title)
        if _noise(title, src):
            continue
        coins = tag(title, crypto=True)
        if coins:
            items.append({"title_en": title, "link": link, "outlet": src, "coins": coins,
                          "ts": datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc).isoformat()})
    return items


def _fetch(src: tuple[str, str]) -> list[dict]:
    outlet, url = src
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=TIMEOUT)
        r.raise_for_status()
        return _parse(outlet, r.content)
    except Exception as e:  # noqa: BLE001
        LAST_ERRORS.append(outlet or "Google News")
        if outlet:
            log(f"{outlet}: {type(e).__name__} {str(e)[:100]}")
        return []


def _noise(title: str, outlet: str) -> bool:
    return bool(NOISE.search(title) or (outlet in BACKUP and NOISE_BACKUP.search(title)))


def _key(title: str) -> str:
    return re.sub(r"\W+", "", title.lower())[:70]


def merge(old: list[dict], fresh: list[dict], now: datetime) -> list[dict]:
    """Старые + новые без повторов, не больше PER_COIN на монету. Перевод старых сохраняется.
    Возраст — до TTL_H, а если о монете почти не пишут (меньше RARE_MIN новостей) — до TTL_RARE_H."""
    seen: dict[str, dict] = {}
    for i in list(old) + list(fresh):
        try:
            ts, title = datetime.fromisoformat(i["ts"]), i["title_en"]
        except (KeyError, ValueError, TypeError):
            continue
        if ts < now - timedelta(hours=TTL_RARE_H) or ts > now + timedelta(minutes=10):
            continue
        # правила могли измениться с прошлого запуска — проверяем и уже опубликованное
        coins = [] if _noise(title, i.get("outlet", "")) else tag(title, crypto=True)
        if not coins:
            continue
        k = _key(title)
        cur = seen.get(k)
        if cur is None:
            seen[k] = {**i, "coins": coins, "_ts": ts}
        elif cur["outlet"] == i["outlet"] and _google(cur) and not _google(i):
            cur["link"] = i["link"]  # прямая ссылка на издание лучше, чем через Google
    items = sorted(seen.values(), key=lambda x: x["_ts"], reverse=True)
    direct = [i for i in items if not _google(i)]
    count: dict[str, int] = {}
    out = []
    # сначала основные издания, потом запасные — и только туда, где новостей меньше RARE_MIN
    for i in sorted(items, key=lambda x: x["outlet"] in BACKUP):
        # Google News часто знает статью под вторым заголовком: то же издание и монета, разница в несколько минут
        if _google(i) and any(d["outlet"] == i["outlet"] and set(d["coins"]) & set(i["coins"])
                              and abs(d["_ts"] - i["_ts"]) <= timedelta(minutes=10) for d in direct):
            continue
        limit = PER_COIN if i["_ts"] >= now - timedelta(hours=TTL_H) and i["outlet"] not in BACKUP else RARE_MIN
        if all(count.get(c, 0) >= limit for c in i["coins"]):
            continue
        for c in i["coins"]:
            count[c] = count.get(c, 0) + 1
        out.append(i)
    out.sort(key=lambda x: x["_ts"], reverse=True)
    return [{k: v for k, v in i.items() if k != "_ts"} for i in out[:MAX_ITEMS]]


def _google(i: dict) -> bool:
    return "news.google.com" in i.get("link", "")


# ------------------------------------------------------------------ перевод
LANGS = {"ru": "Russian", "es": "Spanish", "fr": "French", "ko": "Korean", "zh": "Simplified Chinese"}


def translate(items: list[dict], llm_json=None, fallback_ru=None) -> None:
    todo = [i for i in items if len(i.get("i18n") or {}) < len(LANGS) and i.get("tries", 0) < MAX_ATTEMPTS][:MAX_TRANSLATE]
    if not todo:
        return
    if llm_json:
        src = {str(n): i["title_en"] for n, i in enumerate(todo)}

        def one(lang):
            d = llm_json(f"You are a native {LANGS[lang]} crypto news editor. Rewrite each English headline in natural "
                         f"{LANGS[lang]}, the way a local crypto outlet would print it: idiomatic, not word for word. "
                         "Keep tickers, numbers and the names of companies, products and people exactly as written "
                         "(Venice, Strategy, Glassnode are names). Do not add or drop facts. "
                         + ("Пиши «биткоин», «эфир», «майнинг», «дно рынка». " if lang == "ru" else "")
                         + "Return JSON {\"t\": {same keys: translation}}.\n\n"
                         + json.dumps({"t": src}, ensure_ascii=False), max_tokens=4000)
            return lang, d.get("t") or {}

        for i in todo:
            i["tries"] = i.get("tries", 0) + 1
        with ThreadPoolExecutor(max_workers=len(LANGS)) as pool:
            for f in [pool.submit(one, lg) for lg in LANGS]:
                try:
                    lang, d = f.result()
                except Exception as e:  # noqa: BLE001
                    log(f"перевод: {type(e).__name__} {str(e)[:100]}")
                    continue
                for n, i in enumerate(todo):
                    if d.get(str(n)):
                        i.setdefault("i18n", {})[lang] = str(d[str(n)]).strip()
    if fallback_ru:  # ИИ не ответил — хотя бы русский машинным переводом
        for i in [x for x in todo if not (x.get("i18n") or {}).get("ru")][:15]:
            ru = fallback_ru(i["title_en"])
            if ru:
                i.setdefault("i18n", {})["ru"] = ru


# ------------------------------------------------------------------ сборка
def build(now: datetime, prev: dict, llm_json=None, fallback_ru=None) -> dict:
    try:
        full = now - datetime.fromisoformat(prev.get("full") or "") >= timedelta(hours=FULL_EVERY_H)
    except ValueError:
        full = True   # первый запуск с этими правилами
    LAST_ERRORS.clear()
    feeds = _feeds(now, full)
    with ThreadPoolExecutor(max_workers=6) as pool:
        parts = list(pool.map(_fetch, feeds))
    fresh = [i for part in parts for i in part]
    uniq = {_key(i["title_en"]): i for i in fresh}
    ages = [now - datetime.fromisoformat(i["ts"]) for i in uniq.values()]
    log(f"запросов {len(feeds)}, из них с ошибкой {len(LAST_ERRORS)} (Google News — {LAST_ERRORS.count('Google News')}); "
        f"разных заголовков {len(uniq)}, старше недели {sum(a > timedelta(hours=TTL_RARE_H) for a in ages)}")
    items = merge(prev.get("items") or [], fresh, now)
    translate(items, llm_json, fallback_ru)
    n = {t: sum(t in i["coins"] for i in items) for t, *_ in COINS}
    log(f"собрано {len(fresh)}, в ленте {len(items)}, монет с новостями {sum(1 for v in n.values() if v)}")
    log("по монетам: " + ", ".join(f"{t} {v}" for t, v in sorted(n.items(), key=lambda x: -x[1]) if v)
        + " · пусто: " + " ".join(t for t, v in n.items() if not v))
    # полный обход засчитываем, только если Google ответил хотя бы на половину запросов
    done = full and LAST_ERRORS.count("Google News") * 2 < len(COINS)
    return {"updated": now.isoformat() if fresh else prev.get("updated"), "full": now.isoformat() if done else prev.get("full"),
            "coins": [{"t": t, "n": n} for t, n, *_ in COINS], "items": items}


def tag_payload(data: dict) -> None:
    """Размечает монетами новости дайджеста и посты X — чтобы лента «Мои» собирала всё в одном месте."""
    for n in data.get("news") or []:
        n["coins"] = tag(f"{n.get('title_en', '')} · {n.get('title', '')}", n.get("assets", ""))
    for sec in ("cryptox", "dex"):
        for p in (data.get(sec) or {}).get("posts") or []:
            p["coins"] = tag(p.get("text", ""), p.get("assets", ""), p.get("handle", ""))
