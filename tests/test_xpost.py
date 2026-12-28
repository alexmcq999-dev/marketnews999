"""Офлайн-тесты автопостинга в X."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import xpost as x  # noqa: E402

NOW = datetime(2026, 12, 28, 14, 20, tzinfo=timezone.utc)   # понедельник
rx = lambda a, v, k: {"asset": a, "unit": "pct", "value": v, "k": k}  # noqa: E731


def item(title, h=5, r=None, **k):
    return {"title_en": title, "outlet": "The Block", "coins": ["BTC"], "ts": (NOW - timedelta(hours=h)).isoformat(),
            "rx": [rx("BTC", -0.83, 2.8)] if r is None else r, "rx_full": True, **k}


GOX = "Mt. Gox moves $1.66 billion worth of bitcoin to fresh wallets after six-month pause"
OK = "Mt. Gox moved $1.66 billion in bitcoin to fresh wallets after a six-month pause."


def test_picks_only_strong_finished_fresh_events():
    items = [item(GOX), item("Aave launches bank transfers", r=[rx("AAVE", 0.94, 2.4)]), item("Coinbase lists TON", r=[rx("TON", 0.3, 5)]),
             item("Kraken opens in Japan", rx_full=False), item("Kraken opens in Spain", h=30), item("Kraken opens in Peru", r=[])]
    got = x.candidates(items, NOW, 24)
    assert [c["title"] for c in got] == [GOX]
    assert got[0]["crowded"]                    # рядом по времени есть другие новости по BTC


@pytest.mark.parametrize("title", [
    "Bitcoin slips under $48,500 as Trump clears way for China chip curbs", "Ether or Hyperliquid in 2027?",
    "The Year in Solana 2026: Faster Than Ever, Despite a Brutal Market", "BTC price news: Bitcoin zooms above $50,000",
    "Dogecoin landed an ETF and a commodity label in 2026, but investor demand never showed",
    "Exchange halts trading after missile attack", "Here's why Solana validators moved"])
def test_recaps_opinions_and_tragedies_are_skipped(title):
    assert x.candidates([item(title)], NOW, 24) == []


@pytest.mark.parametrize("title", [GOX, "Ripple brings forward XRP’s quantum security upgrade with March 2027 vote target",
                                   "Aptos activates opt-in post-quantum signatures on mainnet via AIP-137",
                                   "Russia’s largest bank opens bitcoin and ether trading to all clients"])
def test_real_events_pass(title):
    assert len(x.candidates([item(title)], NOW, 24)) == 1


@pytest.mark.parametrize("event,why", [
    (OK, ""), ("Mt. Gox moved $1.7 billion in bitcoin to fresh wallets after a six-month pause.", "чисел"),
    ("Mt. Gox moved $1.66 billion in bitcoin, which triggered panic among all of the holders.", "запрещённое"),
    ("Mt. Gox moved $1.66 billion in bitcoin to Binance after a six-month pause.", "имён"),
    ("Mt. Gox перевела $1.66 billion in bitcoin to fresh wallets after a six-month pause.", "не по-английски"),
    ("Moved.", "длина"), ("Mt. Gox moved $1.66 billion in bitcoin, see https://t.co/x for more details.", "запрещённое")])
def test_event_check(event, why):
    got = x.check_event(event, GOX)
    assert (got == "") if not why else (why in got)


def test_llm_gets_second_chance_then_next_story():
    cands = x.candidates([item(GOX), item("Kraken opens an office in Japan", r=[rx("BTC", 1.1, 2.6)])], NOW, 24)
    answers = iter([{"pick": 1, "event": "Mt. Gox moved $9 billion in bitcoin to fresh wallets."}] * 2
                   + [{"pick": 1, "event": "Kraken opened a new office in Japan."}])
    prompts = []
    c, event = x.write_event(cands, lambda p, max_tokens: prompts.append(p) or next(answers))
    assert c["title"].startswith("Kraken") and event == "Kraken opened a new office in Japan."
    assert "rejected" in prompts[1] and "Mt. Gox moves" not in prompts[2]
    assert x.write_event(cands, lambda p, max_tokens: {"pick": 0}) is None
    assert x.write_event(cands, lambda p, max_tokens: {"pick": 1, "event": "Bad 77."}) is None


def test_texts_fit_x_carry_measured_numbers_and_differ():
    seen = set()
    for d in range(4):
        c = x.candidates([item(GOX, h=5 + 24 * d, r=[rx("BTC", -1.58, 5.4), rx("ETH", -1.66, 4.7)])], NOW, 200)[0]
        t = x.build_text(c, OK)
        assert x.x_len(t) <= 280 and "BTC −1.58%" in t and "ETH −1.66%" in t and "http" not in t and "#" not in t
        assert "cause" in t.lower() or "reason" in t or "Correlation" in t
        seen.add(t.replace(OK, ""))
    assert len(seen) >= 3
    assert x.x_len("−a") == 3


def test_longest_event_still_fits():
    c = x.candidates([item(GOX, r=[rx("BTC", -11.58, 15.4), rx("ETH", -11.66, 14.7)]), item("Other", r=[])], NOW, 24)[0]
    assert x.x_len(x.build_text(c, "A" * 139 + ".")) <= 280


def test_repeat_is_detected():
    c = x.candidates([item(GOX)], NOW, 24)[0]
    assert x.is_repeat(c, [{"text": "x\nBTC −0.83%\ny"}]) and not x.is_repeat(c, [{"text": "BTC −0.84%"}, {"text": None}])


def test_window_covers_schedule_without_overlap(monkeypatch):
    monkeypatch.delenv("X_LOOKBACK_HOURS", raising=False)
    days = {6: 48, 0: 24, 2: 48, 4: 48}      # Вс, Пн, Ср, Пт
    assert sum(days.values()) == 7 * 24
    for wd, h in days.items():
        assert x.lookback(NOW + timedelta(days=(wd - NOW.weekday()) % 7)) == h


def test_chart_only_when_it_matches_the_number(monkeypatch):
    import event_results
    t = NOW - timedelta(hours=5)
    bars = [(int(t.timestamp()) - 4000 + 300 * n, 100.0 if n < 13 else 98.0) for n in range(26)]
    monkeypatch.setattr(event_results, "series_for", lambda src: bars)
    assert len(x.price_path("BTC", t, -2.0)) >= 16
    assert x.price_path("BTC", t, -0.83) == []


@pytest.mark.parametrize("path", [[], [(m, 100 + m / 60) for m in range(-60, 61, 5)]])
def test_card_is_drawn(tmp_path, path):
    pytest.importorskip("PIL")
    from PIL import Image
    c = x.candidates([item(GOX)], NOW, 24)[0]
    out = x.draw_card(c, "Zcash’s Łukasz moved " + OK, path, str(tmp_path / "c.png"))
    assert Image.open(out).size == (1600, 900)


def test_owner_is_never_a_channel(monkeypatch):
    monkeypatch.delenv("X_NOTIFY_CHAT_ID", raising=False)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@mcqcryptonews, -1001234, 555")
    assert x.owner_chat() == "555"
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@mcqcryptonews")
    assert x.owner_chat() == ""


class R:
    def __init__(self, code=200, body=None):
        self.status_code, self._b, self.text = code, body, str(body)

    def json(self):
        return self._b


@pytest.fixture
def api(monkeypatch, tmp_path):
    """Buffer понарошку: запоминает запросы."""
    calls, state = [], {"channels": [{"id": "ch", "name": "candel", "service": "twitter", "isDisconnected": False}], "posts": [], "upload": 201}

    def post(url, **k):
        calls.append((url, k))
        if url == x.BUFFER_UPLOAD:
            return R(state["upload"], {"id": "as1", "status": "ready"})
        if "telegram" in url:
            return R(200, {"ok": True})
        q = k["json"]["query"]
        if "organizations" in q:
            return R(200, {"data": {"account": {"organizations": [{"id": "org", "name": "o"}]}}})
        if "channels(" in q:
            return R(200, {"data": {"channels": state["channels"]}})
        if "posts(" in q:
            return R(200, {"data": {"posts": {"edges": [{"node": p} for p in state["posts"]]}}})
        return R(200, {"data": {"createPost": state.get("create") or {"post": {"id": "p1", "status": "draft"}}}})

    import bot
    monkeypatch.setattr(x.requests, "post", post)
    monkeypatch.setattr(x, "load_items", lambda: [{**item(GOX), "ts": (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()}])
    monkeypatch.setattr(x, "price_path", lambda *a: [])
    monkeypatch.setattr(bot, "llm_json", lambda p, max_tokens=0: {"pick": 1, "event": OK})
    monkeypatch.setenv("BUFFER_API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@chan,555")
    monkeypatch.delenv("BUFFER_CHANNEL_ID", raising=False)
    state["calls"], state["out"] = calls, str(tmp_path / "c.png")
    return state


def created(state):
    return [k["json"]["variables"]["i"] for u, k in state["calls"] if u == x.BUFFER_API and "createPost" in k["json"]["query"]]


def test_draft_goes_to_buffer_and_owner(api):
    assert x.run("draft", api["out"]) == 0
    (i,) = created(api)
    assert i["saveToDraft"] is True and i["channelId"] == "ch" and i["assets"][0]["image"]["id"] == "as1" and "BTC −0.83%" in i["text"]
    tg = [k for u, k in api["calls"] if "telegram" in u]
    assert len(tg) == 1 and tg[0]["data"]["chat_id"] == "555"


def test_preview_creates_nothing(api):
    assert x.run("preview", api["out"]) == 0
    assert not created(api) and not [u for u, _ in api["calls"] if "telegram" in u or u == x.BUFFER_UPLOAD]


def test_queue_mode_is_not_a_draft(api):
    x.run("queue", api["out"])
    assert created(api)[0]["saveToDraft"] is False


def test_no_repeat_and_no_pile_of_drafts(api):
    api["posts"] = [{"id": "1", "text": "old BTC −0.83%", "status": "sent"}]
    assert x.run("draft", api["out"]) == 0 and not created(api)
    api["posts"] = [{"id": str(n), "text": "z", "status": "draft"} for n in range(6)]
    assert x.run("draft", api["out"]) == 0 and not created(api)


def test_missing_image_right_keeps_draft_but_stops_queue(api):
    api["upload"] = 403
    x.run("draft", api["out"])
    assert "assets" not in created(api)[0]
    with pytest.raises(x.BufferError):
        x.run("queue", api["out"])


def test_clear_errors(api, monkeypatch):
    api["create"] = {"message": "Queue full"}
    with pytest.raises(x.BufferError, match="Queue full"):
        x.run("draft", api["out"])
    api["channels"] = []
    with pytest.raises(x.BufferError, match="не найден"):
        x.run("draft", api["out"])
    api["channels"] = [{"id": c, "name": c, "service": "twitter"} for c in "ab"]
    with pytest.raises(x.BufferError, match="BUFFER_CHANNEL_ID"):
        x.run("draft", api["out"])
    monkeypatch.setattr(x.requests, "post", lambda *a, **k: R(401, {}))
    with pytest.raises(x.BufferError, match="не принял ключ"):
        x.run("draft", api["out"])
