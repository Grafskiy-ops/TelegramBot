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

# Коды WMO -> (значок, описание)
WMO = {
    0: ("☀️", "ясно"),
    1: ("🌤", "преимущественно ясно"),
    2: ("⛅️", "переменная облачность"),
    3: ("☁️", "пасмурно"),
    45: ("🌫", "туман"),
    48: ("🌫", "изморозь"),
    51: ("🌦", "морось"), 53: ("🌦", "морось"), 55: ("🌦", "морось"),
    56: ("🌦", "ледяная морось"), 57: ("🌦", "ледяная морось"),
    61: ("🌧", "дождь"), 63: ("🌧", "дождь"), 65: ("🌧", "сильный дождь"),
    66: ("🌧", "ледяной дождь"), 67: ("🌧", "ледяной дождь"),
    71: ("🌨", "снег"), 73: ("🌨", "снег"), 75: ("❄️", "сильный снег"), 77: ("🌨", "снежные зёрна"),
    80: ("🌦", "ливень"), 81: ("🌧", "ливень"), 82: ("⛈", "сильный ливень"),
    85: ("🌨", "снегопад"), 86: ("❄️", "сильный снегопад"),
    95: ("⛈", "гроза"), 96: ("⛈", "гроза с градом"), 99: ("⛈", "гроза с градом"),
}


async def geocode(city: str) -> tuple[str, float, float] | None:
    """Название города -> (название, широта, долгота) или None, если не найден."""
    name = " ".join(str(city or "").split())
    if not name:
        return None
    params = {"name": name, "count": 1, "language": "ru", "format": "json"}
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.get(GEOCODE_URL, params=params) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
    except Exception as exc:  # сеть, таймаут, неверный JSON
        logger.warning("Геокодер погоды недоступен: %s", exc)
        return None
    results = (data or {}).get("results") or []
    if not results:
        return None
    first = results[0]
    return str(first.get("name") or name), float(first["latitude"]), float(first["longitude"])


async def today_forecast(city: str) -> dict | None:
    """Прогноз на сегодня: {city, icon, text, t_min, t_max, rain} или None."""
    found = await geocode(city)
    if not found:
        return None
    title, lat, lon = found
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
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
    daily = (data or {}).get("daily") or {}
    try:
        code = int(daily["weather_code"][0])
        t_min = round(float(daily["temperature_2m_min"][0]))
        t_max = round(float(daily["temperature_2m_max"][0]))
        rain = daily.get("precipitation_probability_max", [None])[0]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    icon, text = WMO.get(code, ("🌡", "погода"))
    return {"city": title, "icon": icon, "text": text,
            "t_min": t_min, "t_max": t_max,
            "rain": None if rain is None else int(rain)}


def format_forecast_line(fc: dict) -> str:
    """Строка для сводки: «☁️ пасмурно, от −2° до 4°, осадки 40%»."""
    def temp(v: int) -> str:
        return f"{v:+d}°".replace("-", "−") if v else "0°"
    parts = [f"{fc['icon']} {fc['text']}", f"от {temp(fc['t_min'])} до {temp(fc['t_max'])}"]
    if fc.get("rain") is not None:
        parts.append(f"осадки {fc['rain']}%")
    return ", ".join(parts)
