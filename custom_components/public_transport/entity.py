"""Base entity: one service device per followed stop (or per entry of bike-share stations and park-and-rides)."""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any

from homeassistant.const import CONF_NAME
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_HIDE_PATTERNS, CONF_LINES, DOMAIN
from .coordinator import NetworkCoordinator, PublicTransportConfigEntry
from .providers import Alert, Departure, Line, Stop
from .providers.base import fold


class PublicTransportEntity(CoordinatorEntity[NetworkCoordinator]):
    """An entity of a followed stop, attached to the stop's device."""

    _attr_has_entity_name = True

    def __init__(self, entry: PublicTransportConfigEntry, stop: Stop | None, key: str) -> None:
        super().__init__(entry.runtime_data)
        provider = entry.runtime_data.provider
        self.entry = entry
        self.stop = stop
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_attribution = f"Data: {provider.network_name} open data"
        if stop is None:
            # Stations alone: « STAR bikes and park-and-rides », named in the user's language.
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, entry.entry_id)},
                translation_key="mobility",
                translation_placeholders={"network": provider.network_name},
                manufacturer=provider.network_name,
                entry_type=DeviceEntryType.SERVICE,
                configuration_url=provider.url,
            )
            return
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"{provider.network_name} {self.stop_name}",
            manufacturer=provider.network_name,
            model=stop.mode.capitalize(),
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=provider.url,
        )

    @property
    def available(self) -> bool:
        # Unavailable until the first departures of the network are fetched (in the background, after setup).
        return super().available and self.coordinator.data is not None

    @property
    def stop_name(self) -> str:
        """The stop's name, or the one given to another device on the same stop."""
        return self.entry.data.get(CONF_NAME) or self.stop.name

    @property
    def line_ids(self) -> list[str]:
        return list(self.entry.options.get(CONF_LINES, []))

    def line(self, line_id: str, fallback: str | None = None) -> Line:
        names: dict[str, str] = self.entry.data.get("line_names", {})
        return self.coordinator.lines.get(line_id) or Line(
            id=line_id, short_name=fallback or names.get(line_id, line_id)
        )

    def departures(self, line_ids: list[str]) -> list[Departure]:
        """The coming departures of these lines at the stop, without those hidden by the device's patterns.

        `*` stands for any text and `?` for one character, whatever the case and the accents; a pattern applies to the
        whole destination, or to the line and the destination ("C4 Gare*").
        """
        found = self.coordinator.departures_for(self.stop, line_ids)
        patterns = [fold(p).replace("[", "[[]") for p in self.entry.options.get(CONF_HIDE_PATTERNS, [])]
        if not patterns:
            return found
        return [d for d in found if not self._hidden(d, patterns)]

    def _hidden(self, departure: Departure, patterns: list[str]) -> bool:
        destination = fold(departure.destination or "").strip()
        line = fold(self.line(departure.line_id, departure.line).short_name)
        return any(fnmatchcase(text, p) for p in patterns for text in (destination, f"{line} {destination}"))

    def departure_dict(self, departure: Departure) -> dict[str, Any]:
        line = self.line(departure.line_id, departure.line)
        return {
            "line_id": departure.line_id,
            "mode": line.mode or self.stop.mode,
            "line": line.short_name,
            "train_number": departure.train_number,
            "color": line.color,
            "text_color": line.text_color,
            "destination": departure.destination,
            "direction": departure.direction,
            "departure": departure.departure.isoformat(),
            "scheduled": departure.scheduled.isoformat() if departure.scheduled else None,
            "delay": departure.delay,
            "realtime": departure.realtime,
        }

    def alert_dicts(self, alerts: list[Alert]) -> list[dict[str, Any]]:
        return [
            {**alert.as_dict(), "lines": [self.line(lid).short_name for lid in alert.line_ids if lid in self.line_ids]}
            for alert in alerts
        ]
