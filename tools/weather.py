import json
from urllib.parse import urlencode
from urllib.request import urlopen


# This schema tells Ollama the function name, purpose, and arguments it can request.
WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get live current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {
                    "type": "string",
                    "description": "The city to get current weather for.",
                }
            },
            "required": ["city"],
        },
    },
}


def get_weather(city):
    """Look up a city's coordinates and return its current weather conditions."""
    # Convert the requested city into coordinates with Open-Meteo's geocoder.
    if not isinstance(city, str) or not city.strip() or len(city) > 120:
        raise ValueError("Provide a city name between 1 and 120 characters.")

    geo_url = "https://geocoding-api.open-meteo.com/v1/search?" + urlencode(
        {"name": city.strip(), "count": 1}
    )
    with urlopen(geo_url, timeout=15) as response:
        geo_data = json.loads(response.read())

    results = geo_data.get("results", [])
    if not results:
        return {"error": f"City not found: {city.strip()}"}

    location = results[0]
    # Use those coordinates to fetch current conditions.
    weather_url = "https://api.open-meteo.com/v1/forecast?" + urlencode(
        {
            "latitude": location["latitude"],
            "longitude": location["longitude"],
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,"
                "precipitation,wind_speed_10m"
            ),
            "timezone": "auto",
        }
    )
    with urlopen(weather_url, timeout=15) as response:
        weather_data = json.loads(response.read())

    current = weather_data.get("current")
    if not isinstance(current, dict):
        raise ValueError("The weather service did not return current conditions.")

    return {
        "city": location["name"],
        "country": location.get("country", ""),
        "temperature": current["temperature_2m"],
        "feelsLike": current["apparent_temperature"],
        "humidity": current["relative_humidity_2m"],
        "precipitation": current["precipitation"],
        "windSpeed": current["wind_speed_10m"],
        "unit": "Celsius",
    }
