"""Офлайн-тесты реакции рынка на новость."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402
import coinnews as cn  # noqa: E402
import newsreact as nr  # noqa: E402

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
PUB = NOW - timedelta(hours=5)


def bars(jump=0.0, noise=0.1, until=NOW, closed=None):
    """5-минутные свечи за 8 дней: шум ±noise%, через 5 минут после PUB — скачок jump%."""
    out, t, n = [], int((NOW - timedelta(days=8)).timestamp()), 0
    while t < until.timestamp():
        price = 100 * (1 + (noise / 100 if (n // 12) % 2 else 0))
        if t >= PUB.timestamp() + 300:
            price *= 1 + jump / 100
        if not (closed and closed[0].timestamp() <= t < closed[1].timestamp()):
            out.append((t, price))
        t += 300; n += 1
    return out


@pytest.fixture
def prices(monkeypatch):
    table = {}
    monkeypatch.setattr(nr, "series_for", lambda src: next((table[s] for s in src if table.get(s)), []))
    nr._TYPICAL.clear()
    return table


def news(**k):
    return {"ts": PUB.isoformat(), "coins": [], **k}


def test_jump_is_measured_and_compared_with_usual_move(prices):
    prices["hl:BTC"], prices["hl:xyz:SP500"] = bars(jump=-2), bars(jump=0)
    n = news(); nr.update([n], NOW, digest=True)
    btc, spx = n["rx"]
    assert btc["asset"] == "BTC" and btc["value"] == pytest.approx(-2, abs=0.15) and btc["k"] >= 10
    assert abs(spx["value"]) <= 0.11 and spx["k"] <= 1.1 and n["rx_full"] is True


def test_closed_market_is_not_shown_as_zero(prices):
    prices["hl:BTC"] = bars(jump=1)
    prices["yf:ES=F"] = bars(closed=(PUB - timedelta(hours=10), PUB + timedelta(hours=3)))
    n = news(); nr.update([n], NOW, digest=True)
    assert [x["asset"] for x in n["rx"]] == ["BTC"]


def test_first_publication_counts(prices):
    prices["hl:BTC"] = bars(jump=3)
    late = news(ts=(PUB + timedelta(hours=2)).isoformat()); nr.update([late], NOW, digest=True)
    first = news(ts=(PUB + timedelta(hours=2)).isoformat(), ts0=PUB.isoformat()); nr.update([first], NOW, digest=True)
    assert abs(late["rx"][0]["value"]) < 0.2 and first["rx"][0]["value"] > 2.8


def test_no_future_prices_and_unfinished_hour(prices):
    prices["hl:SOL"] = bars(jump=5)
    n = news(coins=["SOL"])
    nr.update([n], PUB + timedelta(minutes=10), digest=False); assert "rx" not in n
    nr.update([n], PUB + timedelta(minutes=30), digest=False); assert n["rx"] and n["rx_full"] is False
    nr.update([n], PUB + timedelta(hours=2), digest=False); assert n["rx_full"] is True
    before = dict(n); prices["hl:SOL"] = bars(jump=50); nr.update([n], NOW, digest=False); assert n == before


def test_coin_without_prices_gives_up_quietly(prices):
    n = news(coins=["ONDO"]); nr.update([n], NOW, digest=False)
    assert n["rx"] == [] and n["rx_full"] is True
    old = news(ts=(NOW - timedelta(days=8)).isoformat(), coins=["SOL"]); nr.update([old], NOW, digest=False); assert "rx" not in old


def test_reaction_survives_feed_merge():
    i = {"title_en": "Solana validators approve upgrade", "ts": PUB.isoformat(), "coins": ["SOL"], "link": "https://a.b", "outlet": "CoinDesk",
         "rx": [{"asset": "SOL", "value": 1.0}], "rx_full": True}
    out = cn.merge([i], [{k: v for k, v in i.items() if not k.startswith("rx")}], NOW)
    assert len(out) == 1 and out[0]["rx_full"] and out[0]["rx"]


def test_cluster_exports_first_publication():
    def it(o, h): return {"title": "Fed holds interest rates steady signals spring cut", "summary": "", "link": "x", "outlet": o, "tier": "wire", "ts": PUB + timedelta(hours=h)}
    items = [it("Reuters", 2), it("AP", 0)]
    [bot.score_item(i) for i in items]
    e = bot.news_export(bot.cluster(items), None, {})[0]
    assert e["ts0"] == PUB.isoformat() and e["ts"] == (PUB + timedelta(hours=2)).isoformat()


def test_strict_tickers_in_crypto_outlets():
    assert cn.tag("Telegram expands TON payments", crypto=True) == ["TON"] and cn.tag("Telegram expands TON payments") == []
    assert cn.tag("Near-term outlook dims for Bitcoin", crypto=True) == ["BTC"]
