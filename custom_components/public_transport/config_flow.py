"""Config flow: network, stop search, stop, lines. One config entry per stop; on a network that publishes them, an
entry of bike-share stations and park-and-rides alone instead (one per network)."""

from __future__ import annotations

import asyncio
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_API_KEY, CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)
from homeassistant.util.location import distance as geo_distance

from . import entry_stop, is_mobility_entry, provider_options
from .const import (
    CONF_HIDE_PATTERNS,
    CONF_KIND,
    CONF_LINES,
    CONF_MAX_DEPARTURES,
    CONF_MOBILITY,
    CONF_MOBILITY_NAMES,
    CONF_MODE,
    CONF_NETWORK,
    CONF_PAUSE,
    CONF_PROVIDER,
    CONF_QUERY,
    CONF_SCAN_INTERVAL,
    CONF_STOP,
    CONF_STOP_CITY,
    CONF_STOP_ID,
    CONF_STOP_NAME,
    DEFAULT_MAX_DEPARTURES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    KIND_MOBILITY,
    MAX_MOBILITY_CHOICES,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    MOBILITY_RADIUS,
)
from .providers import (
    PROVIDERS,
    GtfsNetwork,
    Line,
    Mobility,
    Provider,
    ProviderAuthError,
    ProviderError,
    Stop,
    create_provider,
    fetch_catalog,
    search_networks,
)

CONF_LINE_NAMES = "line_names"
PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
# The update interval of an entry (a stop, or stations alone).
_INTERVAL = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL, step=10, unit_of_measurement="s", mode=NumberSelectorMode.BOX
    )
)


def _line_label(line: Line) -> str:
    return f"{line.short_name} — {line.long_name}" if line.long_name else line.short_name


def _stations_selector(stations: dict[str, tuple[str, str]]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=key, label=label) for key, (_, label) in stations.items()],
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )


def _station_label(kind: str, name: str) -> str:
    return f"P+R {name}" if kind == "park" else name


def _all_stations(
    stations: list[Mobility], followed: list[str] | None = None, names: dict[str, str] | None = None
) -> dict[str, tuple[str, str]]:
    """(name, label) by key of every station of the network: the park-and-rides, then the bike-share stations, each
    by name; a followed station the network does not list (now or offline) stays, under the name it was chosen with."""
    ranked = sorted(stations, key=lambda s: (s.kind != "park", s.name.lower()))
    choices = {s.key: (s.name, _station_label(s.kind, s.name)) for s in ranked}
    for key in followed or []:
        kind, _, ident = key.partition(":")
        name = (names or {}).get(key, ident)
        choices.setdefault(key, (name, _station_label(kind, name)))
    return choices


def _lines_selector(lines: list[Line]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=line.id, label=_line_label(line)) for line in lines],
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )


class PublicTransportConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a stop of a network."""

    VERSION = 1

    def __init__(self) -> None:
        self._provider_id: str = ""
        self._api_key: str | None = None
        self._stops: dict[str, Stop] = {}
        self._hints: dict[str, tuple[list[str], list[str]]] = {}
        self._stop: Stop | None = None
        # Suggested name of another device on a stop already followed.
        self._suggested_name: str | None = None
        self._lines: list[Line] = []
        self._catalog: list[GtfsNetwork] | None = None
        self._networks: dict[str, GtfsNetwork] = {}
        self._network: GtfsNetwork | None = None
        self._network_query = ""
        self._download: asyncio.Task[None] | None = None
        self._progress_shown = False
        self._provider_instance: Provider | None = None
        self._stations: dict[str, tuple[str, str]] = {}

    def _provider(self) -> Provider:
        """One provider for the whole flow: a generic one keeps the timetable it read for the next steps."""
        if self._provider_instance is None:
            network = self._network.as_dict() if self._network else None
            self._provider_instance = create_provider(
                self._provider_id,
                async_get_clientsession(self.hass),
                self._api_key,
                **provider_options(self.hass, network),
            )
        return self._provider_instance

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._provider_id = user_input[CONF_PROVIDER]
            self._api_key = (user_input.get(CONF_API_KEY) or "").strip() or None
            self._provider_instance = None
            cls = PROVIDERS[self._provider_id]
            if cls.api_key_mode == "required" and not self._api_key:
                return self._user_form({CONF_API_KEY: "api_key_required"})
            if cls.needs_network:
                return await self.async_step_network_search()
            if cls.has_mobility:
                return await self.async_step_kind()
            return await self.async_step_search()
        return self._user_form({})

    async def async_step_kind(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A network that also publishes them: a stop's departures, or bike-share stations and park-and-rides alone."""
        return self.async_show_menu(step_id="kind", menu_options=["search", "mobility"])

    def _user_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        options = [
            SelectOptionDict(value=cls.id, label=f"{cls.name} — {cls.area}")
            for cls in sorted(PROVIDERS.values(), key=lambda c: (c.needs_network, c.name.lower()))
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_PROVIDER, default=self._provider_id or "star"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                ),
                vol.Optional(CONF_API_KEY): PASSWORD,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_network_search(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A generic provider: find the network in the national catalogue."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._network_query = user_input[CONF_QUERY].strip()
            try:
                if self._catalog is None:
                    self._catalog = await fetch_catalog(async_get_clientsession(self.hass))
            except ProviderError:
                errors["base"] = "cannot_connect"
            else:
                found = search_networks(self._catalog, self._network_query)
                if not found:
                    errors[CONF_QUERY] = "no_network_found"
                else:
                    self._networks = {n.id: n for n in found}
                    return await self.async_step_network()
        schema = vol.Schema({vol.Required(CONF_QUERY, default=self._network_query): TextSelector()})
        return self.async_show_form(step_id="network_search", data_schema=schema, errors=errors)

    async def async_step_network(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._network = self._networks[user_input[CONF_NETWORK]]
            self._provider_instance = None
            self._download = None
            return await self.async_step_download()
        options = [SelectOptionDict(value=n.id, label=n.label) for n in self._networks.values()]
        schema = vol.Schema(
            {
                vol.Required(CONF_NETWORK): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(
            step_id="network", data_schema=schema, description_placeholders={"query": self._network_query}
        )

    async def async_step_download(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The network's timetable is downloaded and read once (it can take a minute for a big network)."""
        if self._download is None:
            provider = self._provider()
            self._download = self.hass.async_create_task(provider.prepare(), f"{DOMAIN}_timetable")
            self._progress_shown = False
        if not self._download.done():
            self._progress_shown = True
            return self.async_show_progress(
                step_id="download",
                progress_action="download",
                progress_task=self._download,
                description_placeholders={"network": self._provider().network_name},
            )
        failed = self._download.exception() is not None
        if failed:
            self._download = None
        if not self._progress_shown:
            # Done before any progress was shown (eager tasks, timetable already on disk): no progress step to close.
            return self.async_abort(reason="cannot_connect") if failed else await self.async_step_search()
        return self.async_show_progress_done(next_step_id="download_failed" if failed else "search")

    async def async_step_download_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_abort(reason="cannot_connect")

    async def async_step_search(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        query = ""
        if user_input is not None:
            query = user_input[CONF_QUERY].strip()
            provider = self._provider()
            try:
                stops = await provider.search_stops(query)
                hints = await _hints(provider, stops)
            except ProviderAuthError:
                # The key is typed on the first step: back there to fix it.
                return self._user_form({"base": "invalid_auth"})
            except ProviderError:
                errors["base"] = "cannot_connect"
            else:
                if not stops:
                    errors[CONF_QUERY] = "no_stop_found"
                else:
                    self._stops = {stop.key: stop for stop in stops}
                    self._hints = hints
                    return await self.async_step_stop()
        schema = vol.Schema({vol.Required(CONF_QUERY, default=query): TextSelector()})
        return self.async_show_form(
            step_id="search",
            data_schema=schema,
            errors=errors,
            description_placeholders={"network": self._provider().network_name},
        )

    async def async_step_mobility(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Bike-share stations and park-and-rides followed alone, with no stop: one entry per network."""
        provider = self._provider()
        unique_id = f"{provider.key}_{KIND_MOBILITY}"
        if any(entry.unique_id == unique_id for entry in self._async_current_entries(include_ignore=False)):
            return self.async_abort(reason="mobility_configured")
        await self.async_set_unique_id(unique_id)
        if not self._stations:
            try:
                found = await provider.mobility()
            except ProviderAuthError:
                return self._user_form({"base": "invalid_auth"})
            except ProviderError:
                return self.async_abort(reason="cannot_connect")
            if not found:
                return self.async_abort(reason="no_station")
            self._stations = _all_stations(found)
        errors: dict[str, str] = {}
        if user_input is not None:
            picked = [key for key in user_input.get(CONF_MOBILITY) or [] if key in self._stations]
            if not picked:
                errors[CONF_MOBILITY] = "no_station_selected"
            else:
                data: dict[str, Any] = {CONF_PROVIDER: self._provider_id, CONF_KIND: KIND_MOBILITY}
                if self._api_key:
                    data[CONF_API_KEY] = self._api_key
                return self.async_create_entry(
                    title=f"{provider.network_name} bikes & P+R",
                    data=data,
                    options={
                        CONF_MOBILITY: picked,
                        CONF_MOBILITY_NAMES: {key: self._stations[key][0] for key in picked},
                    },
                )
        schema = vol.Schema({vol.Required(CONF_MOBILITY, default=[]): _stations_selector(self._stations)})
        return self.async_show_form(
            step_id="mobility",
            data_schema=schema,
            errors=errors,
            description_placeholders={"network": provider.network_name},
        )

    async def async_step_stop(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            stop = self._stops[user_input[CONF_STOP]]
            # A stop can be followed several times, each with its own lines and hidden departures.
            unique_id = base_id = f"{self._provider().key}_{stop.key}"
            taken = {entry.unique_id for entry in self._async_current_entries()}
            number = 1
            while unique_id in taken:
                number += 1
                unique_id = f"{base_id}_{number}"
            await self.async_set_unique_id(unique_id)
            self._suggested_name = f"{stop.name} {number}" if number > 1 else None
            try:
                self._lines = await self._provider().lines_at_stop(stop)
            except ProviderError:
                errors["base"] = "cannot_connect"
            else:
                self._stop = stop
                if not self._lines:
                    return self.async_abort(reason="no_line")
                return await self.async_step_lines()
        options = [
            SelectOptionDict(value=key, label=_stop_label(stop, self._hints.get(key)))
            for key, stop in self._stops.items()
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_STOP): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(step_id="stop", data_schema=schema, errors=errors)

    async def async_step_lines(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._stop is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = [lid for lid in user_input.get(CONF_LINES, []) if any(line.id == lid for line in self._lines)]
            if not selected:
                errors[CONF_LINES] = "no_line_selected"
            else:
                stop = self._stop
                data: dict[str, Any] = {
                    CONF_PROVIDER: self._provider_id,
                    CONF_STOP_ID: stop.id,
                    CONF_STOP_NAME: stop.name,
                    CONF_STOP_CITY: stop.city,
                    CONF_MODE: stop.mode,
                    CONF_LINE_NAMES: {line.id: line.short_name for line in self._lines},
                }
                if self._api_key:
                    data[CONF_API_KEY] = self._api_key
                if self._network:
                    data[CONF_NETWORK] = self._network.as_dict()
                name = stop.name
                if self._suggested_name:
                    name = data[CONF_NAME] = (user_input.get(CONF_NAME) or "").strip() or self._suggested_name
                return self.async_create_entry(
                    title=f"{self._provider().network_name} {name}",
                    data=data,
                    options={CONF_LINES: selected},
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_LINES, default=[line.id for line in self._lines]): _lines_selector(self._lines),
            }
        )
        if self._suggested_name:
            schema = schema.extend({vol.Required(CONF_NAME, default=self._suggested_name): TextSelector()})
        return self.async_show_form(
            step_id="lines",
            data_schema=schema,
            errors=errors,
            description_placeholders={"stop": self._stop.label},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return PublicTransportOptionsFlow()


def _pause_schema(schema, entry):
    current = entry.options.get(CONF_PAUSE, {})
    fields = {
        "days": SelectSelector(
            SelectSelectorConfig(options=list("1234567"), multiple=True, translation_key="weekdays")
        ),
        "start": TimeSelector(),
        "end": TimeSelector(),
        "first": DateSelector(),
        "last": DateSelector(),
    }
    form = vol.Schema(
        {
            vol.Optional(key, description={"suggested_value": current[key]} if key in current else {}): selector
            for key, selector in fields.items()
        }
    )
    return schema.extend({vol.Optional(CONF_PAUSE): section(form, {"collapsed": True})})


def _pause_options(values, errors):
    pause = {k: v for k, v in (values.get(CONF_PAUSE) or {}).items() if v}
    start, end = pause.get("start"), pause.get("end")
    first, last = pause.get("first"), pause.get("last")
    if (
        bool(start) != bool(end)
        or (start and start[:5] == end[:5])
        or bool(first) != bool(last)
        or (first and last < first)
    ):
        errors["base"] = "invalid_pause"
    return {CONF_PAUSE: pause} if pause else {}


class PublicTransportOptionsFlow(OptionsFlow):
    """Lines followed, polling interval, departures kept and the network's API key."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if is_mobility_entry(self.config_entry):
            return await self.async_step_stations(user_input)
        entry = self.config_entry
        errors: dict[str, str] = {}
        names: dict[str, str] = dict(entry.data.get(CONF_LINE_NAMES, {}))
        lines = await self._lines(entry, names, list(entry.options.get(CONF_LINES, [])))
        followed = list(entry.options.get(CONF_MOBILITY, []))
        stations = await self._stations(entry, followed)
        if user_input is not None:
            pause = _pause_options(user_input, errors)
            if not user_input.get(CONF_LINES):
                errors[CONF_LINES] = "no_line_selected"
            elif not errors:
                options = {
                    **pause,
                    CONF_LINES: list(user_input[CONF_LINES]),
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_MAX_DEPARTURES: int(user_input[CONF_MAX_DEPARTURES]),
                }
                if patterns := [p.strip() for p in user_input.get(CONF_HIDE_PATTERNS) or [] if p.strip()]:
                    options[CONF_HIDE_PATTERNS] = patterns
                if stations or followed:
                    picked = list(user_input.get(CONF_MOBILITY) or [])
                    known: dict[str, str] = {**entry.options.get(CONF_MOBILITY_NAMES, {})}
                    known.update({key: name for key, (name, _) in stations.items()})
                    options[CONF_MOBILITY] = picked
                    options[CONF_MOBILITY_NAMES] = {key: known.get(key, key.split(":", 1)[-1]) for key in picked}
                # An emptied field removes the key (the entry data keeps the one typed at setup otherwise).
                options[CONF_API_KEY] = (user_input.get(CONF_API_KEY) or "").strip()
                # Lines discovered since the entry was made keep their names for the sensors.
                known = {line.id: line.short_name for line in lines}
                if known.keys() - names.keys():
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_LINE_NAMES: {**names, **known}}
                    )
                return self.async_create_entry(data=options)

        current = entry.options
        api_key = current.get(CONF_API_KEY, entry.data.get(CONF_API_KEY))
        schema = vol.Schema(
            {
                vol.Required(CONF_LINES, default=list(current.get(CONF_LINES, []))): _lines_selector(lines),
                vol.Required(
                    CONF_SCAN_INTERVAL, default=current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): _INTERVAL,
                vol.Required(
                    CONF_MAX_DEPARTURES, default=current.get(CONF_MAX_DEPARTURES, DEFAULT_MAX_DEPARTURES)
                ): NumberSelector(NumberSelectorConfig(min=1, max=20, step=1, mode=NumberSelectorMode.BOX)),
                vol.Optional(
                    CONF_HIDE_PATTERNS, description={"suggested_value": current.get(CONF_HIDE_PATTERNS, [])}
                ): TextSelector(TextSelectorConfig(multiple=True)),
                vol.Optional(CONF_API_KEY, description={"suggested_value": api_key}): PASSWORD,
            }
        )
        if stations:
            schema = schema.extend({vol.Optional(CONF_MOBILITY, default=followed): _stations_selector(stations)})
        return self.async_show_form(step_id="init", data_schema=_pause_schema(schema, entry), errors=errors)

    async def async_step_stations(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """An entry of stations alone: the stations followed and the update interval."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        followed = list(entry.options.get(CONF_MOBILITY, []))
        names: dict[str, str] = dict(entry.options.get(CONF_MOBILITY_NAMES, {}))
        coordinator = getattr(entry, "runtime_data", None)
        found: list[Mobility] = []
        if coordinator is not None:
            try:
                found = list(coordinator.mobility.values()) or await coordinator.provider.mobility()
            except ProviderError:
                found = []
        stations = _all_stations(found, followed, names)
        if user_input is not None:
            pause = _pause_options(user_input, errors)
            picked = [key for key in user_input.get(CONF_MOBILITY) or [] if key in stations]
            if not picked:
                errors[CONF_MOBILITY] = "no_station_selected"
            elif not errors:
                return self.async_create_entry(
                    data={
                        **pause,
                        CONF_MOBILITY: picked,
                        CONF_MOBILITY_NAMES: {key: stations[key][0] for key in picked},
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                        # An emptied field removes the key, as for a stop.
                        CONF_API_KEY: (user_input.get(CONF_API_KEY) or "").strip(),
                    }
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_MOBILITY, default=followed): _stations_selector(stations),
                vol.Required(
                    CONF_SCAN_INTERVAL, default=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): _INTERVAL,
                vol.Optional(
                    CONF_API_KEY,
                    description={"suggested_value": entry.options.get(CONF_API_KEY, entry.data.get(CONF_API_KEY))},
                ): PASSWORD,
            }
        )
        return self.async_show_form(step_id="stations", data_schema=_pause_schema(schema, entry), errors=errors)

    async def _stations(self, entry: ConfigEntry, followed: list[str]) -> dict[str, tuple[str, str]]:
        """Bike-share stations and park-and-rides to follow with the stop: (name, label) by key, nearest first within
        `MOBILITY_RADIUS` (all of them, by name, when the stop's place is unknown), plus the followed ones."""
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None or not coordinator.provider.has_mobility:
            return {}
        provider = coordinator.provider
        try:
            found = list(coordinator.mobility.values()) or await provider.mobility()
            place = await provider.stop_location(entry_stop(entry))
        except ProviderError:
            return {}
        return _station_choices(found, place, followed)

    async def _lines(self, entry: ConfigEntry, names: dict[str, str], selected: list[str]) -> list[Line]:
        """Lines serving the stop now (and the followed ones it no longer lists); the known ones offline."""
        known = [Line(id=lid, short_name=name) for lid, name in names.items()]
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None:
            return known
        try:
            found = await coordinator.provider.lines_at_stop(entry_stop(entry), coordinator.lines)
        except ProviderError:
            return known
        ids = {line.id for line in found}
        return found + [line for line in known if line.id not in ids and line.id in selected]


async def _hints(provider: Provider, stops: list[Stop]) -> dict[str, tuple[list[str], list[str]]]:
    """Lines serving each stop found and the destinations of its coming passages, when the network tells:
    they tell apart stops of the same name (both sides of a street, the platforms of a metro station)."""
    found: dict[str, tuple[list[str], list[str]]] = {}
    for index, fetch in enumerate((getattr(provider, "served_lines", None), getattr(provider, "destinations", None))):
        if fetch is None:
            continue
        try:
            values = await fetch(stops)
        except ProviderError:
            continue
        for key, names in values.items():
            found.setdefault(key, ([], []))[index].extend(names)
    return found


# Destinations listed in a stop label, at most: enough to tell the directions apart.
MAX_DESTINATIONS = 3


def _stop_label(stop: Stop, hints: tuple[list[str], list[str]] | None) -> str:
    lines, destinations = hints or ([], [])
    parts = [stop.label, stop.mode.capitalize()]
    if lines:
        parts.append(", ".join(lines))
    if destinations:
        more = "…" if len(destinations) > MAX_DESTINATIONS else ""
        parts.append("→ " + " / ".join(destinations[:MAX_DESTINATIONS]) + more)
    return " · ".join(parts)


def _station_choices(
    stations: list[Mobility], place: tuple[float, float] | None, followed: list[str]
) -> dict[str, tuple[str, str]]:
    """(name, label) by key: nearest first within `MOBILITY_RADIUS` of `place` (by name without a place), at most
    `MAX_MOBILITY_CHOICES`, plus every followed station whatever its distance."""

    def metres(station: Mobility) -> float | None:
        if place is None or station.latitude is None or station.longitude is None:
            return None
        return geo_distance(place[0], place[1], float(station.latitude), float(station.longitude))

    ranked = sorted(((metres(s), s) for s in stations), key=lambda x: (x[0] is None, x[0] or 0, x[1].name.lower()))
    choices: dict[str, tuple[str, str]] = {}
    for dist, station in ranked:
        # With the stop's place, a station with no place of its own is offered only once followed.
        near = place is None or (dist is not None and dist <= MOBILITY_RADIUS)
        if station.key not in followed and (not near or len(choices) >= MAX_MOBILITY_CHOICES):
            continue
        name = _station_label(station.kind, station.name)
        where = (
            "" if dist is None else (f" · {dist / 1000:.1f} km" if dist >= 1000 else f" · {round(dist / 10) * 10} m")
        )
        choices[station.key] = (station.name, name + where)
    return choices
