"""Реакция рынка на новость: изменение цены за час после публикации. Измеряем, а не угадываем.

  • Новость дайджеста — BTC, S&P 500 и до двух монет, о которых она. Заголовок по монете — сама монета.
  • Отсчёт — от ПЕРВОЙ публикации истории (ts0), а не от последнего издания, которое её подхватило.
  • Рядом — насколько это сильнее обычного часового движения актива (k): 0,3% для BTC — шум, и так и надо показать.
  • Биржа в этот час закрыта или свечей нет — ничего не показываем (иначе было бы ложное «0,00%»).
Это совпадение по времени, а не доказанная причина: приложение так и пишет.
Посчитанное переносится между запусками вместе с новостью (app.json, coins.json).
"""
from __future__ import annotations

import sys
from bisect import bisect_right
from datetime import datetime, timedelta
from statistics import median

from event_results import ASSETS, HORIZON_MIN, series_for

BASE = [a for a in ASSETS if a[0] in ("BTC", "S&P 500")]
HL_NAME = {"PEPE": "kPEPE", "SHIB": "kSHIB"}   # на Hyperliquid торгуются тысячами
MAX_AGE = timedelta(days=6, hours=12)          # свечи есть примерно за 8 дней, день нужен для «обычного» движения
GAP = 20 * 60                                  # свеча старше 20 минут — рынок стоял
BAR = 300

_TYPICAL: dict[tuple, float] = {}


def _coin(t: str) -> tuple:
    return (t, (f"hl:{HL_NAME.get(t, t)}", f"bn:{t}USDT"), "pct")


def _at(series: list, starts: list, t: int) -> float | None:
    """Цена закрытия последнего бара, закончившегося к моменту t; None, если он слишком старый."""
    i = bisect_right(starts, t - BAR) - 1
    return series[i][1] if i >= 0 and t - (starts[i] + BAR) <= GAP else None


def _typical(sources: tuple, series: list, starts: list) -> float:
    """Медианное движение за час, % — чтобы отличать реакцию от обычного шума."""
    if sources not in _TYPICAL:
        moves = []
        for i in range(0, len(series), 6):
            t = starts[i] + BAR
            a, b = _at(series, starts, t), _at(series, starts, t + HORIZON_MIN * 60)
            if a and b and t + HORIZON_MIN * 60 <= starts[-1] + BAR:
                moves.append(abs(b / a - 1) * 100)
        _TYPICAL[sources] = median(moves) if len(moves) >= 24 else 0.0
    return _TYPICAL[sources]


def measure(assets: list[tuple], t_pub: datetime, now: datetime) -> list[dict]:
    t0 = int(t_pub.timestamp())
    t1 = min(t0 + HORIZON_MIN * 60, int(now.timestamp()))
    out = []
    for name, sources, unit in assets:
        s = series_for(sources)
        if not s:
            continue
        starts = [x[0] for x in s]
        p0, p1 = _at(s, starts, t0), _at(s, starts, t1)
        if not p0 or not p1:
            continue
        v, typ = (p1 / p0 - 1) * 100, _typical(sources, s, starts)
        out.append({"asset": name, "unit": unit, "value": round(v, 2), "k": round(abs(v) / typ, 1) if typ else None})
    return out


def update(items: list[dict], now: datetime, digest: bool) -> int:
    """Досчитывает реакцию там, где её ещё нет. Возвращает число новостей с реакцией."""
    for i in items or []:
        if i.get("rx_full"):
            continue
        try:
            t = datetime.fromisoformat(i.get("ts0") or i["ts"])
        except (KeyError, ValueError, TypeError):
            continue
        age = now - t
        if age < timedelta(minutes=15) or age > MAX_AGE:
            continue
        coins = [c for c in i.get("coins") or [] if not (digest and c == "BTC")][:2]
        rx = measure((BASE if digest else []) + [_coin(c) for c in coins], t, now)
        i["rx"] = rx
        # час прошёл (плюс бар на закрытие) — больше не пересчитываем; нет свечей — пробуем ещё 3 часа
        i["rx_full"] = age >= timedelta(minutes=HORIZON_MIN + 6) and (bool(rx) or age > timedelta(hours=4))
    n = sum(1 for i in items or [] if i.get("rx"))
    print(f"[reaction] {'дайджест' if digest else 'монеты'}: с реакцией {n} из {len(items or [])}", file=sys.stderr)
    return n
