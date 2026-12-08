"""Tiempo del hogar con proveedor explícito, periodo local y unidades métricas."""

import asyncio
import json
import re
from datetime import date
from math import isfinite
from urllib.parse import urlencode

import httpx

OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
GOOGLE = "https://weather.googleapis.com/v1/"


async def weather_data(url, fetch, transport, *, params, headers=None):
    for attempt in range(2):
        try:
            async with asyncio.timeout(4):
                return json.loads(
                    await fetch(url, params=params, headers=headers, transport=transport)
                )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in {502, 503, 504} or attempt:
                raise
        except (httpx.TransportError, TimeoutError):
            if attempt:
                raise
    raise ValueError("No se pudo consultar el proveedor meteorológico")


def number(value) -> str:
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("El proveedor no ha devuelto una medida válida")
    return f"{value:g}"


async def weather(
    settings,
    period: str,
    google_key: str | None,
    fetch,
    transport,
    location: str | None = None,
    daypart: str | None = None,
):
    city = settings.city or "casa"
    latitude, longitude = settings.latitude, settings.longitude
    if location:
        if not re.fullmatch(r"[^\W\d_][\w .,'’-]{0,79}", location.strip()):
            return {
                "state": "NEEDS_INPUT",
                "text": "Indica el nombre de una ciudad y, si hace falta, su país.",
            }
        if settings.weather_provider == "google" and not google_key:
            return {
                "state": "NEEDS_INPUT",
                "text": "Conecta Google Weather o selecciona Open-Meteo en Ajustes.",
            }
        query = {
            "name": location.strip(),
            "count": 8,
            "language": settings.language,
            "format": "json",
        }
        hits = (
            await weather_data(
                "https://geocoding-api.open-meteo.com/v1/search", fetch, transport, params=query
            )
        ).get("results", [])
        if not hits:
            return {
                "state": "NEEDS_INPUT",
                "text": f"No he localizado «{location}». Prueba con ciudad, país.",
            }
        name = location.split(",")[0].strip().casefold()
        exact = [hit for hit in hits if hit["name"].casefold() == name]
        candidates = exact or hits
        first = candidates[0]
        if (
            len(candidates) > 1
            and "," not in location
            and candidates[1].get("country_code") != first.get("country_code")
            and (first.get("population") or 0) < 4 * max(1, candidates[1].get("population") or 0)
        ):
            countries = list(
                dict.fromkeys(hit["country"] for hit in candidates[:8] if hit.get("country"))
            )
            places = ", ".join(countries)
            return {
                "state": "NEEDS_INPUT",
                "countries": countries,
                "text": f"Hay varias localidades llamadas {location} ({places}). ¿En qué país?",
            }
        latitude, longitude = first["latitude"], first["longitude"]
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Coordenadas no válidas")
        city = ", ".join(filter(None, [first["name"], first.get("country")]))
    if latitude is None or longitude is None:
        return {
            "state": "NEEDS_INPUT",
            "text": "Indica una ciudad en la pregunta o guarda la latitud y longitud de casa en Ajustes.",
        }
    from heyraspi.core.read_intent import WEEKDAYS

    offset = {"now": 0, "today": 0, "tomorrow": 1, "day_after_tomorrow": 2}.get(period, 0)
    days = 7 if period in WEEKDAYS else max(2, offset + 1)

    def forecast_index(first_day: date) -> int:
        return (WEEKDAYS.index(period) - first_day.weekday()) % 7 if period in WEEKDAYS else offset

    base_day = None
    part_label = ""
    if daypart and period == "now":
        period = "today"
    if settings.weather_provider == "open_meteo":
        provider, link = "Open-Meteo", "https://open-meteo.com/"
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "timezone": "auto",
        }
        if daypart:
            start, end = {"morning": (6, 12), "afternoon": (12, 20), "evening": (20, 24)}[daypart]
            raw = await weather_data(
                OPEN_METEO,
                fetch,
                transport,
                params={
                    **params,
                    "forecast_days": days,
                    "hourly": "temperature_2m,precipitation_probability,wind_speed_10m",
                },
            )
            hourly = raw["hourly"]
            dates = sorted({t[:10] for t in hourly["time"]})
            base_day = date.fromisoformat(dates[0])
            at = dates[forecast_index(base_day)]
            indices = [
                i
                for i, t in enumerate(hourly["time"])
                if t[:10] == at and start <= int(t[11:13]) < end
            ]
            temps = [
                hourly["temperature_2m"][i]
                for i in indices
                if hourly["temperature_2m"][i] is not None
            ]
            if not temps:
                raise ValueError("No hay horas con temperatura")
            info = f"entre {number(min(temps))} y {number(max(temps))} °C"
            for key, description, unit in (
                ("wind_speed_10m", "viento de hasta", "km/h"),
                ("precipitation_probability", "probabilidad máxima de precipitación del", "%"),
            ):
                values = [
                    hourly[key][i] for i in indices if key in hourly and hourly[key][i] is not None
                ]
                if values:
                    info += f", {description} {number(max(values))} {unit}"
            part_label = f" de {start}:00 a {end}:00"
        elif period == "now":
            params["current"] = "temperature_2m,precipitation,wind_speed_10m"
            raw = await weather_data(OPEN_METEO, fetch, transport, params=params)
            current = raw["current"]
            at = current["time"]
            info = f"{number(current['temperature_2m'])} °C y {number(current['precipitation'])} mm de precipitación en el intervalo actual"
            if current.get("wind_speed_10m") is not None:
                info += f", viento de {number(current['wind_speed_10m'])} km/h"
        else:
            params.update(
                daily="temperature_2m_min,temperature_2m_max,precipitation_probability_max,wind_speed_10m_max",
                forecast_days=days,
            )
            daily = (await weather_data(OPEN_METEO, fetch, transport, params=params))["daily"]
            base_day = date.fromisoformat(daily["time"][0])
            index = forecast_index(base_day)
            at = daily["time"][index]
            low = number(daily["temperature_2m_min"][index])
            high = number(daily["temperature_2m_max"][index])
            info = f"entre {low} y {high} °C"
            wind = daily.get("wind_speed_10m_max")
            if wind and wind[index] is not None:
                info += f", viento de hasta {number(wind[index])} km/h"
            rain = daily.get("precipitation_probability_max")
            if rain and rain[index] is not None:
                info += (
                    f", con una probabilidad máxima de precipitación del {number(rain[index])} %"
                )
    else:
        if not google_key:
            return {
                "state": "NEEDS_INPUT",
                "text": "Conecta una clave de Google Weather o elige Open-Meteo en Ajustes para consultar el tiempo sin clave.",
            }
        provider = "Google Weather"
        link = "https://www.google.com/search?" + urlencode({"q": "tiempo " + city})
        params = {
            "location.latitude": latitude,
            "location.longitude": longitude,
            "languageCode": settings.language,
            "unitsSystem": "METRIC",
        }
        path = "currentConditions:lookup" if period == "now" else "forecast/days:lookup"
        if period != "now":
            params["days"] = params["pageSize"] = days
        raw = await weather_data(
            GOOGLE + path, fetch, transport, params=params, headers={"X-Goog-Api-Key": google_key}
        )
        if period == "now":
            at = raw["currentTime"]
            info = f"{raw['weatherCondition']['description']['text'].lower()}, con {number(raw['temperature']['degrees'])} °C"
        else:
            forecast = raw["forecastDays"]
            base_day = date(**forecast[0]["displayDate"])
            day = forecast[forecast_index(base_day)]
            at = date(**day["displayDate"]).isoformat()
            low, high = (
                number(day["minTemperature"]["degrees"]),
                number(day["maxTemperature"]["degrees"]),
            )
            info = f"entre {low} y {high} °C"
            daytime = day.get(
                "nighttimeForecast" if daypart == "evening" else "daytimeForecast", {}
            )
            if daypart:
                part_label = (
                    " durante la noche"
                    if daypart == "evening"
                    else " durante el día (Google agrupa de 07:00 a 19:00)"
                )
                info = (
                    daytime.get("weatherCondition", {}).get("description", {}).get("text")
                    or "sin descripción de la franja"
                )
            speed = daytime.get("wind", {}).get("speed", {})
            if speed.get("unit") == "KILOMETERS_PER_HOUR":
                info += f", viento de {number(speed['value'])} km/h"
            probability = daytime.get("precipitation", {}).get("probability", {}).get("percent")
            if probability is not None:
                info += f", con un {number(probability)} % de probabilidad de precipitación en la franja"
    if not isinstance(at, str) or not at:
        raise ValueError("Falta la fecha del dato meteorológico")
    label = {
        "now": "Ahora",
        "today": "Para hoy",
        "tomorrow": "Para mañana",
        "day_after_tomorrow": "Para pasado mañana",
    }.get(period, f"Para el {period}")
    source = {"title": provider, "url": link, "date": at, "publisher": provider}
    return {
        "state": "APPLIED",
        "text": f"{label}{part_label} en {city}, {info}, según {provider}.",
        "forecast": {
            "location": location or "",
            "resolved_location": city,
            "period": period,
            "daypart": daypart,
            "for_date": date.fromisoformat(at[:10]).isoformat(),
            "base_date": (base_day or date.fromisoformat(at[:10])).isoformat(),
        },
        "sources": [source],
        "results": [source],
    }
