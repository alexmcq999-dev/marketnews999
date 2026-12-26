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
    old = [item("Same story", 5, link="https://news.google.com/z", i18n={"ru": "Та же"}), item("Too old", cn.TTL_H + 1), {"broken": 1}]
    fresh = [item("Same story!", 4, link="https://coindesk.com/z")] + [item(f"Story {n}", n) for n in range(1, 20)] + [item("ETH one", 30, ("ETH",))]
    out = cn.merge(old, fresh, NOW)
    same = [i for i in out if i["title_en"].startswith("Same")]
    assert len(same) == 1 and same[0]["i18n"] == {"ru": "Та же"} and same[0]["link"] == "https://coindesk.com/z"
    assert not any(i["title_en"] == "Too old" for i in out)
    assert sum("SOL" in i["coins"] for i in out) == cn.PER_COIN
    assert any(i["title_en"] == "ETH one" for i in out)   # активная монета не вытесняет остальные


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
    prev = {"updated": "2026-12-26T10:00:00+00:00", "items": [item("Kept", 2, i18n={"ru": "x"})]}
    out = cn.build(NOW, prev)
    assert [i["title_en"] for i in out["items"]] == ["Kept"] and out["updated"] == prev["updated"]
