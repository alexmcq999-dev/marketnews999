"""Офлайн-тесты объявления: картинка, запасной вариант, без повторов."""
import json
import re
import html
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bot  # noqa: E402

FILES = sorted((ROOT / "announcements").glob("*.json"))


@pytest.fixture
def net(monkeypatch):
    calls = {"photo": [], "text": [], "push": [], "reply": [{"ok": True}]}
    class R:
        def __init__(self, d): self.d = d
        def json(self): return self.d
    def post(url, **k):
        assert url.endswith("/sendPhoto")
        calls["photo"].append(k["data"])
        return R(calls["reply"].pop(0) if len(calls["reply"]) > 1 else calls["reply"][0])
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "@chan,42")
    monkeypatch.setattr(bot.requests, "post", post)
    monkeypatch.setattr(bot, "_send_one", lambda c, t: calls["text"].append(c))
    monkeypatch.setattr(bot, "channel_markup", lambda: {"inline_keyboard": []}); monkeypatch.setattr(bot, "webapp_markup", lambda: None)
    monkeypatch.setattr(bot, "send_push", lambda *a: calls["push"].append(a))
    return calls


def test_announcement_files_are_valid():
    assert FILES
    for f in FILES:
        a = json.loads(f.read_text(encoding="utf-8"))
        assert a["id"] and a["telegram"] and a["push"]["title"]["ru"]
        if a.get("photo"):
            assert (f.parent / a["photo"]).exists()
            plain = html.unescape(re.sub(r"<[^>]+>", "", a["telegram"]))
            assert len(plain.encode("utf-16-le")) // 2 <= 1024, len(plain)


def test_sent_once_with_photo_and_old_ones_stay_silent(net):
    done = bot.announce(["candel-launch-2026-11"])
    assert [d["chat_id"] for d in net["photo"]] == ["@chan", "42"] and not net["text"] and len(net["push"]) == 1
    bot.announce(done)
    assert len(net["photo"]) == 2 and len(net["push"]) == 1
    net["photo"].clear(); bot.announce([])   # даже без истории прошлый анонс не повторится
    assert len(net["photo"]) == 2


def test_falls_back_to_text_when_photo_is_rejected(net):
    net["reply"][:] = [{"ok": False, "error_code": 400, "description": "IMAGE_PROCESS_FAILED"}]
    bot.announce([])
    assert net["text"] == ["@chan", "42"]
