"""Прогноз погоды для утренней сводки (Open-Meteo, без ключа API).

Город задаётся в настройках уведомлений. Название переводится в координаты
геокодером Open-Meteo, затем запрашивается прогноз на сегодня.
Любая ошибка сети или сервиса не должна ломать сводку: функции возвращают None.
"""

from __future__ import annotations

import logging

import aiohttp

logger = logging.getLogger(__name__)

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = aiohttp.ClientTimeout(total=10)

def split_query(query: str) -> tuple[str, str]:
    """«Грязи, Липецкая область» -> («Грязи», «липецкая область»). Без запятой область пустая."""
    text = " ".join(str(query or "").split())
    name, _, region = text.partition(",")
    return name.strip(), region.strip().casefold()


def _label(item: dict) -> str:
    """Название для показа: «Грязи, Липецкая область» (страну добавляем только не для РФ)."""
    name = str(item.get("name") or "")
    admin1 = " ".join(str(item.get("admin1") or "").split()).casefold()
    if admin1:
        admin1 = admin1[:1].upper() + admin1[1:]
    country = str(item.get("country_code") or "")
    parts = [name] + ([admin1] if admin1 else []) + ([country] if country and country != "RU" else [])
    return ", ".join(parts)


async def _geocode_raw(name: str, count: int = 100) -> list[dict]:
    params = {"name": name, "count": count, "language": "ru", "format": "json"}
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.get(GEOCODE_URL, params=params) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json(content_type=None)
    except Exception as exc:  # сеть, таймаут, неверный JSON
        logger.warning("Геокодер погоды недоступен: %s", exc)
        return []
    return list((data or {}).get("results") or [])


async def search(query: str) -> list[dict]:
    """Места с таким названием: [{label, lat, lon}]. Пустой список — город не найден.

    Однофамильцев бывает несколько (Грязи — в Липецкой и Забайкальском крае, в Беларуси).
    Берём только точное совпадение названия; если точного нет — несколько ближайших.
    Область после запятой (Грязи, Липецкая) сужает список.
    """
    name, region = split_query(query)
    if not name:
        return []
    results = await _geocode_raw(name)
    exact = [r for r in results if str(r.get("name") or "").casefold() == name.casefold()]
    pool = exact or results[:5]
    if region:
        pool = [r for r in pool
                if region in f"{r.get('admin1') or ''} {r.get('country') or ''}".casefold()]
    found, seen = [], set()
    for r in pool:
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        label = _label(r)
        if label in seen:
            continue
        seen.add(label)
        found.append({"label": label, "lat": lat, "lon": lon})
    return found


def parse_coords(value: str) -> tuple[float, float] | None:
    """«52.495,39.94» -> (52.495, 39.94)."""
    try:
        lat_s, lon_s = str(value or "").split(",")
        lat, lon = float(lat_s), float(lon_s)
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


# Четыре части суток: (название, значок, с какого часа, по какой час не включая).
PERIODS = [
    ("Ночь", "🌙", 0, 6),
    ("Утро", "🌅", 6, 12),
    ("День", "☀️", 12, 18),
    ("Вечер", "🌆", 18, 24),
]
SNOW_CODES = {71, 73, 75, 77, 85, 86}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
FOG_CODES = {45, 48}
KIND_ICON = {"снег": "❄️", "дождь": "🌧", "солнечно": "☀️", "облачно": "☁️", "туман": "🌫"}


def _period_kind(hours: list[dict]) -> str:
    """Снег, дождь, солнечно, облачно или туман — по самым заметным осадкам за часы периода."""
    if any(h["snowfall"] > 0 or h["code"] in SNOW_CODES for h in hours):
        return "снег"
    if any(h["precipitation"] > 0 or h["code"] in RAIN_CODES for h in hours):
        return "дождь"
    codes = [h["code"] for h in hours]
    if codes and all(c in FOG_CODES for c in codes):
        return "туман"
    if codes and all(c in (0, 1) for c in codes):
        return "солнечно"
    return "облачно"


async def _hourly_today(lat: float, lon: float) -> list[dict] | None:
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,precipitation_probability,precipitation,snowfall,weather_code",
        "timezone": "auto",
        "forecast_days": 1,
    }
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.get(FORECAST_URL, params=params) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
    except Exception as exc:
        logger.warning("Прогноз погоды недоступен: %s", exc)
        return None
    hourly = (data or {}).get("hourly") or {}
    try:
        rows = []
        for i, stamp in enumerate(hourly["time"]):
            rows.append({
                "hour": int(str(stamp)[11:13]),
                "temp": float(hourly["temperature_2m"][i]),
                "rain": hourly["precipitation_probability"][i] or 0,
                "precipitation": float(hourly["precipitation"][i] or 0),
                "snowfall": float(hourly["snowfall"][i] or 0),
                "code": int(hourly["weather_code"][i] or 0),
            })
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return rows or None


async def today_forecast(city: str, coords: str = "") -> dict | None:
    """Погода на сегодня по частям суток.

    {city, periods: [{name, icon, kind, temp, rain}]} или None, если прогноз недоступен.
    Координаты выбранного места сохраняются в настройках, поэтому прогноз берётся
    именно для того «Грязи», которое выбрал пользователь. Без координат — поиск по названию.
    """
    point = parse_coords(coords)
    if point:
        lat, lon = point
        title = city
    else:
        found = await search(city)
        if not found:
            return None
        title, lat, lon = found[0]["label"], found[0]["lat"], found[0]["lon"]
    rows = await _hourly_today(lat, lon)
    if not rows:
        return None
    periods = []
    for name, icon, start, end in PERIODS:
        hours = [h for h in rows if start <= h["hour"] < end]
        if not hours:
            continue
        periods.append({
            "name": name,
            "icon": icon,
            "kind": _period_kind(hours),
            "temp": round(sum(h["temp"] for h in hours) / len(hours)),
            "rain": int(max(h["rain"] for h in hours)),
        })
    if not periods:
        return None
    return {"city": title, "periods": periods}


def _temp(value: int) -> str:
    if value > 0:
        return f"+{value}°"
    if value < 0:
        return f"−{abs(value)}°"
    return "0°"


def format_forecast_lines(fc: dict) -> list[str]:
    """Строки для сводки, по одной на часть суток:
    «🌅 Утро: ❄️ снег, −2°, осадки 80%»."""
    lines = []
    for part in fc["periods"]:
        kind = part["kind"]
        icon = KIND_ICON.get(kind, "")
        lines.append(f"{part['icon']} {part['name']}: {icon} {kind}, {_temp(part['temp'])}, осадки {part['rain']}%")
    return lines
