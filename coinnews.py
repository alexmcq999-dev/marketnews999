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
    ("AVAX", "Avalanche", "Avalanche AVAX", [r"avalanche(?='s| foundation| network| blockchain| treasury| token| \(avax)"]),
    ("SUI", "Sui", "Sui network", [r"sui network", r"sui foundation", r"sui blockchain"]),
    ("TON", "Toncoin", "Toncoin", [r"toncoin", r"ton foundation", r"the open network"]),
    ("NEAR", "NEAR Protocol", "NEAR Protocol", [r"near protocol", r"near foundation", r"near intents"]),
    ("DOT", "Polkadot", "Polkadot", [r"polkadot"]),
    ("LTC", "Litecoin", "Litecoin", [r"litecoin"]),
    ("BCH", "Bitcoin Cash", "Bitcoin Cash", [r"bitcoin cash"]),
    ("XLM", "Stellar", "Stellar XLM", [r"stellar(?= network| development| blockchain| lumens)"]),
    ("HBAR", "Hedera", "Hedera", [r"hedera"]),
    ("ZEC", "Zcash", "Zcash", [r"zcash"]),
    ("XMR", "Monero", "Monero", [r"monero"]),
    ("UNI", "Uniswap", "Uniswap", [r"uniswap"]),
    ("AAVE", "Aave", "Aave", [r"aave"]),
    ("ARB", "Arbitrum", "Arbitrum", [r"arbitrum"]),
    ("OP", "Optimism", "OP Mainnet Optimism", [r"optimism(?='s| network| foundation| mainnet| collective| superchain)", r"op mainnet", r"op labs"]),
    ("APT", "Aptos", "Aptos", [r"aptos"]),
    ("ATOM", "Cosmos", "Cosmos ATOM", [r"cosmos hub", r"cosmos(?= labs| ecosystem| blockchain)"]),
    ("ICP", "Internet Computer", "Internet Computer ICP", [r"internet computer", r"dfinity"]),
    ("TAO", "Bittensor", "Bittensor", [r"bittensor"]),
    ("RENDER", "Render", "Render Network", [r"render network"]),
    ("ONDO", "Ondo", "Ondo Finance", [r"ondo finance", r"ondo"]),
    ("ENA", "Ethena", "Ethena", [r"ethena"]),
    ("JUP", "Jupiter", "Jupiter Solana exchange", [r"jupiter exchange", r"jupiter(?= dex| aggregator| perps)"]),
    ("PEPE", "Pepe", "Pepe memecoin", [r"pepe(?= coin| memecoin| token| price)"]),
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
_BCH = re.compile(r"bitcoin cash", re.I)
_LIST_RX = {t: re.compile(rf"(?<![\w$]){t}(?!\w)") for t, *_ in COINS}


def tag(title: str, assets: str = "", handle: str = "") -> list[str]:
    """Монеты, о которых текст. assets — короткий список активов от ИИ: там тикеры однозначны."""
    title, assets = title or "", assets or ""
    out = []
    for t, tick, name in _RX:
        text = _BCH.sub(" ", title) if t == "BTC" else title
        if tick.search(text) or name.search(text) or _LIST_RX[t].search(assets) or name.search(assets):
            out.append(t)
    h = HANDLES.get(handle.lower().lstrip("@")) if handle else None
    if h and h not in out:
        out.append(h)
    return out


# ------------------------------------------------------------------ сбор
OUTLETS = {"coindesk": "CoinDesk", "the block": "The Block", "cointelegraph": "Cointelegraph", "decrypt": "Decrypt",
           "blockworks": "Blockworks", "dl news": "DL News"}
FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("Blockworks", "https://blockworks.co/feed"),
]
SITES = " OR ".join("site:" + s for s in ("coindesk.com", "theblock.co", "cointelegraph.com", "decrypt.co",
                                          "blockworks.co", "dlnews.com"))
NOISE = re.compile(
    r"price predict\w*|price analys\w*|price forecast|could (?:hit|reach|surge|soar|rally|explode)|will .{0,40}(?:hit|reach) \$|"
    r"\bbest\b.{0,40}\b(?:buy|coins?|crypto|presale|wallets?|exchanges?|casinos?)|presale|sponsored|press release|"
    r"partner content|how to\b|podcast|newsletter|here'?s why|top \d+|\d+ (?:coins|altcoins|tokens) to|giveaway|casino|"
    r"what is\b|explained$|quiz|horoscope", re.I)


def log(msg: str) -> None:
    print(f"[coins] {msg}", file=sys.stderr)


def _feeds() -> list[tuple[str, str]]:
    out = list(FEEDS)
    q = [c[2] for c in COINS]
    for i in range(0, len(q), 4):
        names = " OR ".join(f'"{x}"' for x in q[i:i + 4])
        out.append(("", "https://news.google.com/rss/search?q=" + quote_plus(f"({names}) ({SITES}) when:2d")
                    + "&hl=en-US&gl=US&ceid=US:en"))
    return out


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
        if NOISE.search(title):
            continue
        coins = tag(title)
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
        log(f"{outlet or 'Google News'}: {type(e).__name__} {str(e)[:100]}")
        return []


def _key(title: str) -> str:
    return re.sub(r"\W+", "", title.lower())[:70]


def merge(old: list[dict], fresh: list[dict], now: datetime) -> list[dict]:
    """Старые + новые без повторов: не старше TTL_H, не больше PER_COIN на монету. Перевод старых сохраняется."""
    edge, seen = now - timedelta(hours=TTL_H), {}
    for i in list(old) + list(fresh):
        try:
            ts = datetime.fromisoformat(i["ts"])
        except (KeyError, ValueError, TypeError):
            continue
        if ts < edge or ts > now + timedelta(minutes=10):
            continue
        k, cur = _key(i["title_en"]), None
        cur = seen.get(k)
        if cur is None:
            seen[k] = dict(i)
        elif "news.google.com" in cur["link"] and "news.google.com" not in i["link"]:
            cur["link"] = i["link"]  # прямая ссылка на издание лучше, чем через Google
    count, out = {}, []
    for i in sorted(seen.values(), key=lambda x: datetime.fromisoformat(x["ts"]), reverse=True):
        if all(count.get(c, 0) >= PER_COIN for c in i["coins"]):
            continue
        for c in i["coins"]:
            count[c] = count.get(c, 0) + 1
        out.append(i)
    return out[:MAX_ITEMS]


# ------------------------------------------------------------------ перевод
LANGS = {"ru": "Russian", "es": "Spanish", "fr": "French", "ko": "Korean", "zh": "Simplified Chinese"}


def translate(items: list[dict], llm_json=None, fallback_ru=None) -> None:
    todo = [i for i in items if len(i.get("i18n") or {}) < len(LANGS) and i.get("tries", 0) < MAX_ATTEMPTS][:MAX_TRANSLATE]
    if not todo:
        return
    if llm_json:
        src = {str(n): i["title_en"] for n, i in enumerate(todo)}

        def one(lang):
            d = llm_json(f"Translate these crypto news headlines into {LANGS[lang]}. Keep tickers, numbers and names, "
                         "do not add facts. Return JSON {\"t\": {same keys: translation}}.\n\n"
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
    with ThreadPoolExecutor(max_workers=6) as pool:
        fresh = [i for part in pool.map(_fetch, _feeds()) for i in part]
    items = merge(prev.get("items") or [], fresh, now)
    translate(items, llm_json, fallback_ru)
    log(f"собрано {len(fresh)}, в ленте {len(items)}, монет с новостями {len({c for i in items for c in i['coins']})}")
    return {"updated": now.isoformat() if fresh else prev.get("updated"),
            "coins": [{"t": t, "n": n} for t, n, *_ in COINS], "items": items}


def tag_payload(data: dict) -> None:
    """Размечает монетами новости дайджеста и посты X — чтобы лента «Мои» собирала всё в одном месте."""
    for n in data.get("news") or []:
        n["coins"] = tag(f"{n.get('title_en', '')} · {n.get('title', '')}", n.get("assets", ""))
    for sec in ("cryptox", "dex"):
        for p in (data.get(sec) or {}).get("posts") or []:
            p["coins"] = tag(p.get("text", ""), p.get("assets", ""), p.get("handle", ""))
