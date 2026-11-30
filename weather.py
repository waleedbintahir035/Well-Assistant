"""Compatibility imports for code that still imports the weather tool at the project root."""

from tools.weather import WEATHER_TOOL, get_weather

__all__ = ["WEATHER_TOOL", "get_weather"]
