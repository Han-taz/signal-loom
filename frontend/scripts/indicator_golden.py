"""Writes src/lib/fixtures/indicator-golden.json from the backend's own indicator functions.

Run after changing an indicator in backend/app/workflow/nodes.py:
    uv --directory backend run python ../frontend/scripts/indicator_golden.py

Prices are generated from a fixed seed. They are test input, not market data. Pass bar files saved
from GET /api/v1/market/bars to print the same check for real prices instead.
"""

import json
import random
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.workflow import nodes  # noqa: E402


def walk(seed: int, start: Decimal, step: Decimal, count: int = 90) -> list[Decimal]:
    rng = random.Random(seed)
    price, out = start, []
    for _ in range(count):
        price += step * rng.randint(-12, 12)
        out.append(price)
    return out


def series(closes: list[Decimal]) -> dict[str, list[str]]:
    upper, lower, _ = nodes.compute_bollinger_series(closes, 20)
    values = {
        "sma_20": nodes.compute_sma_series(closes, 20),
        "ema_20": nodes.compute_ema_series(closes, 20),
        "rsi_14": nodes.compute_rsi_series(closes, 14),
        "bollinger_upper_20": upper,
        "bollinger_lower_20": lower,
        "macd_hist_12": nodes.compute_macd_hist_series(closes, 12),
        "macd_hist_6": nodes.compute_macd_hist_series(closes, 6),
    }
    return {name: [str(value) for value in found] for name, found in values.items()}


def main() -> None:
    files = sys.argv[1:]
    if files:
        inputs = {
            Path(name).stem: [Decimal(bar["close"]) for bar in json.loads(Path(name).read_text())["bars"]]
            for name in files
        }
    else:
        inputs = {
            "krw": walk(1, Decimal(71200), Decimal(100)),
            "usd": walk(2, Decimal("205.25"), Decimal("0.17")),
            "flat": [Decimal(100)] * 40,
            "rising": [Decimal(100 + index) for index in range(40)],
        }
    result = {name: {"closes": [str(c) for c in closes], "series": series(closes)} for name, closes in inputs.items()}
    text = json.dumps(result, separators=(",", ":")) + "\n"
    if files:
        sys.stdout.write(text)
    else:
        target = Path(__file__).resolve().parents[1] / "src/lib/fixtures/indicator-golden.json"
        target.write_text(text)


if __name__ == "__main__":
    main()
