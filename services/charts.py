"""График результатов трейдинга. Картинка строится в памяти и никуда не сохраняется."""

import asyncio
from io import BytesIO

from services.trading import DayResult, TradingStats, format_result

# Подписи значений у точек показываем, пока их не слишком много.
_MAX_LABELED_POINTS = 15
_MAX_X_TICKS = 10


def _render(stats: TradingStats) -> bytes:
    # matplotlib подключаем здесь, а не в начале файла: тяжёлая библиотека
    # загружается только когда график действительно нужен.
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter

    days: list[DayResult] = stats.days
    xs = [day.day for day in days]
    cumulative: list[float] = []
    running = 0.0
    for day in days:
        running += float(day.total)
        cumulative.append(running)

    # Figure без pyplot: нет глобального состояния, безопасно вызывать из потока.
    fig = Figure(figsize=(9, 5), dpi=130)
    ax = fig.subplots()

    ax.axhline(0, color="#9ca3af", linewidth=1, linestyle="--", zorder=1)
    ax.plot(xs, cumulative, color="#2563eb", linewidth=2.2, marker="o",
            markersize=6, zorder=3)
    ax.fill_between(xs, cumulative, 0, where=[v >= 0 for v in cumulative],
                    interpolate=True, color="#16a34a", alpha=0.15, zorder=2)
    ax.fill_between(xs, cumulative, 0, where=[v <= 0 for v in cumulative],
                    interpolate=True, color="#dc2626", alpha=0.15, zorder=2)

    # Подписи значений (нарастающий итог) над точками.
    labeled = range(len(xs)) if len(xs) <= _MAX_LABELED_POINTS else [len(xs) - 1]
    for index in labeled:
        value = cumulative[index]
        ax.annotate(
            _number(value), (xs[index], value),
            textcoords="offset points", xytext=(0, 11 if value >= 0 else -17),
            ha="center", fontsize=9, color="#1f2937",
        )

    # Подписи по оси X: не больше _MAX_X_TICKS, чтобы не слипались.
    step = -(-len(xs) // _MAX_X_TICKS)
    ticks = xs[::step]
    ax.set_xticks(ticks)
    ax.set_xticklabels([tick.strftime("%d.%m") for tick in ticks])
    fig.autofmt_xdate(rotation=35)

    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: _number(value)))
    ax.set_ylabel("Нарастающий итог")
    ax.margins(x=0.06, y=0.18)
    ax.grid(alpha=0.3)

    period = f"{stats.start:%d.%m.%Y} — {stats.end:%d.%m.%Y}"
    ax.set_title(
        f"Результат за период: {format_result(stats.total)}\n{period}",
        fontsize=13,
    )
    fig.tight_layout()

    buffer = BytesIO()
    fig.savefig(buffer, format="png")
    return buffer.getvalue()


def _number(value: float) -> str:
    """12.5 -> '12,5'; 100.0 -> '100'."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return (text if text not in ("", "-0") else "0").replace(".", ",")


async def build_chart(stats: TradingStats) -> bytes | None:
    """PNG-график нарастающего итога или None, если строить нечего.

    Линия по одной точке бессмысленна, поэтому нужно минимум 2 дня с результатами.
    """
    if len(stats.days) < 2:
        return None
    return await asyncio.to_thread(_render, stats)
