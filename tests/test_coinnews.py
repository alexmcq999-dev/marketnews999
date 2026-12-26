"""Офлайн-тесты ленты по монетам: python -m pytest -q"""
import json
import sys
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402
import coinnews as cn  # noqa: E402

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("title,assets,handle,want", [
    ("Solana ETF inflows hit record", "", "", ["SOL"]),
    ("Bitcoin Cash forks again", "", "", ["BCH"]),
    ("Bitcoin and ether slip after Fed", "", "", ["BTC", "ETH"]),
    ("NEAR token rallies 12%", "", "", ["NEAR"]),
    ("Fed holds rates", "Nasdaq, BTC, ETH", "", ["BTC", "ETH"]),
    ("Инфляция замедлилась", "биткоин, акции Coinbase", "", ["BTC"]),
    ("gm", "", "@solana", ["SOL"]),
    # слова, которые совпадают с названиями монет
    ("Oil prices near $90 as war nears", "", "", []),
    ("Avalanche kills three in Alps", "", "", []),
    ("Fed optimism lifts stocks", "", "", []),
    ("Trump signs order on tariffs", "", "", []),
    ("AI HYPE fades", "", "", []),
    ("Together they render the method obsolete", "", "", []),
])
def test_tag(title, assets, handle, want):
    assert cn.tag(title, assets, handle) == want


def rss(items):
    body = "".join(f"<item><title>{t}</title><link>{l}</link><pubDate>{format_datetime(ts)}</pubDate></item>" for t, l, ts in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{body}</channel></rss>'.encode()


def test_parse_keeps_only_trusted_outlets_and_drops_noise():
    t = NOW - timedelta(hours=1)
    got = cn._parse("", rss([
        ("Solana validators approve upgrade - The Block", "https://news.google.com/a", t),
        ("Solana doubles overnight - Random Blog", "https://news.google.com/b", t),
        ("Solana price prediction for January - CoinDesk", "https://news.google.com/c", t),
        ("Could Solana hit a new high? Why SOL could surge - CoinDesk", "https://news.google.com/d", t),
        ("Senate debates farm bill - CoinDesk", "https://news.google.com/e", t),
        ("Solana bad link - CoinDesk", "javascript:alert(1)", t)]))
    assert [(i["title_en"], i["outlet"], i["coins"]) for i in got] == [("Solana validators approve upgrade", "The Block", ["SOL"])]


def item(title, h, coins=("SOL",), link="https://x.y/1", **kw):
    return {"title_en": title, "ts": (NOW - timedelta(hours=h)).isoformat(), "coins": list(coins), "link": link, "outlet": "CoinDesk", **kw}


def test_merge_dedupes_expires_and_caps():
    old = [item("Solana same story", 5, link="https://news.google.com/z", i18n={"ru": "Та же"}), item("Solana too old", cn.TTL_H + 1), {"broken": 1}]
    fresh = [item("Solana same story!", 4, link="https://coindesk.com/z")] + [item(f"Solana story {n}", n) for n in range(1, 20)] + [item("Ethereum one", 30, ("ETH",))]
    out = cn.merge(old, fresh, NOW)
    same = [i for i in out if i["title_en"].startswith("Solana same")]
    assert len(same) == 1 and same[0]["i18n"] == {"ru": "Та же"} and same[0]["link"] == "https://coindesk.com/z"
    assert not any(i["title_en"] == "Solana too old" for i in out)   # у SOL хватает свежих новостей
    assert sum("SOL" in i["coins"] for i in out) == cn.PER_COIN
    assert any(i["title_en"] == "Ethereum one" for i in out)   # активная монета не вытесняет остальные


def test_translate_fallback_and_retry_limit():
    items = [item("Solana up", 1)]
    def broken(*a, **k): raise RuntimeError("limit")
    for _ in range(5):
        cn.translate(items, broken, lambda s: "")
    assert items[0]["tries"] == cn.MAX_ATTEMPTS and not items[0].get("i18n")
    items = [item("Solana up", 1)]
    cn.translate(items, broken, lambda s: "Солана растёт")
    assert items[0]["i18n"] == {"ru": "Солана растёт"}
    items = [item("Solana up", 1)]
    cn.translate(items, lambda p, max_tokens=0: {"t": {"0": "ok"}}, None)
    assert set(items[0]["i18n"]) == set(cn.LANGS)


def test_export_site_writes_coins_and_tags(tmp_path, monkeypatch):
    class R:
        content = rss([("Solana validators approve upgrade", "https://coindesk.com/s", NOW - timedelta(hours=1))])
        def raise_for_status(self): pass
    monkeypatch.setattr(cn.requests, "get", lambda url, **k: R() if "coindesk.com/arc" in url else (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(bot, "llm_config", lambda: None)
    monkeypatch.setattr(bot, "translate", lambda s: "Перевод")
    import newsreact
    monkeypatch.setattr(newsreact, "series_for", lambda src: [])
    for k in ("TELEGRAM_BOT_TOKEN", "WEBAPP_URL", "WEBAPP_URL_OLD"):
        monkeypatch.delenv(k, raising=False)
    bot.export_site(str(tmp_path), NOW, {"news": [{"title_en": "Fed holds", "title": "ФРС", "assets": "BTC"}],
                                         "cryptox": {"posts": [{"text": "gm", "handle": "solana"}]}, "dex": None})
    app = json.loads((tmp_path / "data/app.json").read_text(encoding="utf-8"))
    coins = json.loads((tmp_path / "data/coins.json").read_text(encoding="utf-8"))
    assert app["news"][0]["coins"] == ["BTC"] and app["cryptox"]["posts"][0]["coins"] == ["SOL"]
    assert [i["i18n"]["ru"] for i in coins["items"]] == ["Перевод"] and len(coins["coins"]) == len(cn.COINS)
    assert "mycoins.js?v=" in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_all_sources_down_keeps_previous_feed(monkeypatch):
    monkeypatch.setattr(cn, "_fetch", lambda s: [])
    prev = {"updated": "2026-12-26T10:00:00+00:00", "items": [item("Solana kept", 2, i18n={"ru": "x"})]}
    out = cn.build(NOW, prev)
    assert [i["title_en"] for i in out["items"]] == ["Solana kept"] and out["updated"] == prev["updated"]


# заголовки из первой живой ленты 26.12.2026
@pytest.mark.parametrize("title", [
    "Gauntlet eUSD Core on Ethereum Risk Rating: Grade A+", "CASH (Solana) Risk Rating: Grade A", "Solana Memecoin Prices",
    "Solana Memecoin Prices, Volume & Market Cap", "ZEC to PKR | Zcash to Pakistani Rupee Converter",
    "TGL: Jupiter Links Golf Club vs. Los Angeles Golf Club", "Colorado Avalanche beat Dallas Stars in overtime", "Avalanche vs. Stars", "New York Cosmos sign striker",
    "What Price Was Bitcoin on December 25?", "Solana vs Sui", "Chainlink vs. XRP Ledger: Which Is Better", "Uniswap (UNI)",
    "Why Ether Beats Hyperliquid in 2027 | CoinDesk Videos", "Today in Crypto: Bitcoin ETFs Rally, Security Risks, Sberbank Trading"])
def test_service_pages_are_dropped(title):
    assert cn.merge([item(title, 1)], [], NOW) == []


@pytest.mark.parametrize("title,want", [
    ("Ripple brings forward XRP’s quantum security upgrade with March 2027 vote target", ["XRP"]),
    ("Bitcoin taps $50K, but Glassnode warns the market bottom may not be in", ["BTC"]),
    ("XRP and SOL dominate altcoin ETF flows in 2026 as ZEC, HYPE emerge as new contenders", ["SOL", "XRP", "HYPE", "ZEC"]),
    ("Bitcoin price falls as SEC sues Ripple vs Coinbase plan stalls", ["BTC", "XRP"]),
    ("Jupiter launches lending on Solana", ["SOL", "JUP"]), ("Avalanche Foundation funds gaming studio", ["AVAX"]),
    ("Cardano asks ADA voters to update its constitution ahead of a major upgrade", ["ADA"]),
    ("Ondo Finance and Mizuho affiliate to explore tokenization of Japanese ETFs", ["ONDO"]),
    ("Zcash, Bitcoin Surge As Anthropic Highlights Post-Quantum Cryptography Efforts", ["BTC", "ZEC"])])
def test_real_headlines_are_kept(title, want):
    assert [i["coins"] for i in cn.merge([item(title, 1)], [], NOW)] == [want]


def test_rare_coin_keeps_week_old_news():
    out = cn.merge([], [item(f"Polkadot news {n}", 80 + n, ("DOT",)) for n in range(6)] + [item("Polkadot ancient", 200, ("DOT",))], NOW)
    assert len(out) == cn.RARE_MIN and not any("ancient" in i["title_en"] for i in out)


def test_same_article_under_second_title_is_dropped():
    g = {"outlet": "Cointelegraph"}
    out = cn.merge([], [{**item("Bitcoin taps $50K, but Glassnode warns", 5, link="https://cointelegraph.com/a"), **g},
                        {**item("History Suggests That Bitcoin Lows Not Yet Safe", 4.95, link="https://news.google.com/a"), **g},
                        {**item("Bitcoin miners sell reserves", 3, link="https://news.google.com/b"), **g}], NOW)
    assert [i["title_en"] for i in out] == ["Bitcoin miners sell reserves", "Bitcoin taps $50K, but Glassnode warns"]


def test_names_are_unambiguous_only_in_crypto_outlets():
    for title, coin in [("Avalanche cuts fees again", "AVAX"), ("Sui suffers two-hour outage", "SUI"), ("Cosmos votes on inflation", "ATOM")]:
        assert cn.tag(title) == [] and cn.tag(title, crypto=True) == [coin]
    assert cn.tag("Fed Optimism Lifts Bitcoin", crypto=True) == ["BTC"]


def test_every_coin_gets_its_own_simple_query():
    urls = [u for o, u in cn._feeds() if not o]
    assert len(urls) == len(cn.COINS) and len(set(urls)) == len(urls)
    assert all("site%3A" not in u and "+OR+" not in u and "when%3A" in u for u in urls)
    # точной фразой ищем только настоящие имена: «Jupiter Solana» в кавычках никто не напишет
    assert {cn._gnews(c[2], 7).count("%22") for c in cn.COINS if c[0] in ("JUP", "PEPE", "ASTER", "TRUMP")} == {0}
    assert not any(c[2].upper().endswith(" " + c[0]) for c in cn.COINS if c[0] != "TRUMP")


def test_rotation_covers_all_coins():
    seen = set()
    for h in range(3):
        part = [u for o, u in cn._feeds(NOW + timedelta(hours=h), full=False) if not o]
        assert len(part) == cn.PER_RUN + 2
        seen |= set(part)
    assert len(seen) == len(cn.COINS)


def test_full_round_every_12_hours_and_only_when_google_answers(monkeypatch):
    calls = []
    monkeypatch.setattr(cn, "_fetch", lambda s: calls.append(s) or [])
    a = cn.build(NOW, {})
    assert len(calls) == len(cn.FEEDS) + len(cn.COINS) and a["full"] == NOW.isoformat()
    calls.clear(); b = cn.build(NOW + timedelta(hours=1), a)
    assert len(calls) == len(cn.FEEDS) + cn.PER_RUN + 2 and b["full"] == a["full"]
    calls.clear(); cn.build(NOW + timedelta(hours=13), b)
    assert len(calls) == len(cn.FEEDS) + len(cn.COINS)
    def down(url, **k): raise OSError("429")
    monkeypatch.undo(); monkeypatch.setattr(cn.requests, "get", down)
    assert cn.build(NOW, {})["full"] is None   # Google лёг — повторим полный обход в следующий час


def test_backup_outlets_only_fill_gaps():
    u = {"outlet": "U.Today", "link": "https://u.today/x"}
    main = [item(f"Solana story {n}", n + 1) for n in range(3)]
    out = cn.merge([], main + [{**item("Solana to Bring Blockchain Services to Mobile Plans", 0.5), **u},
                               {**item("Litecoin plan for quantum threats is live", 2), **u},
                               {**item("Litecoin Burn Rate Explodes", 2), **u}]
                   + [{**item(f"Shiba Inu payments update {n}", n + 1), **u} for n in range(6)], NOW)
    got = [i["title_en"] for i in out]
    assert "Solana to Bring Blockchain Services to Mobile Plans" not in got   # о SOL хватает основных изданий
    assert "Litecoin plan for quantum threats is live" in got and "Litecoin Burn Rate Explodes" not in got
    assert sum("SHIB" in i["coins"] for i in out) == cn.RARE_MIN
    assert [i["ts"] for i in out] == sorted((i["ts"] for i in out), reverse=True)
