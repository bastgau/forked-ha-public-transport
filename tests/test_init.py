"""Setup, sensors, the shared network coordinator, the refresh action and the card resource."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.public_transport.const import DOMAIN, MAX_NETWORK_ALERTS_PER_STOP
from custom_components.public_transport.coordinator import NetworkCoordinator
from custom_components.public_transport.diagnostics import async_get_config_entry_diagnostics
from custom_components.public_transport.providers import Alert

from . import star_data as data


def test_network_wide_alerts_are_capped_per_stop() -> None:
    """Line-scoped alerts on a followed line are always kept; network-wide ones (no line) are capped, so a feed
    that broadcasts every disruption network-wide (e.g. SNCF) cannot bury a stop under hundreds of them."""
    coordinator = object.__new__(NetworkCoordinator)
    coordinator.alerts = [
        Alert(id="line-a", title="Ligne A", line_ids=("A",), level=3),
        *(Alert(id=f"net-{i}", title=f"Réseau {i}", level=2) for i in range(6)),
        Alert(id="line-b", title="Ligne B", line_ids=("B",), level=1),
    ]
    kept = coordinator.alerts_for(["A"])
    scoped = [a.id for a in kept if a.line_ids]
    network_wide = [a.id for a in kept if not a.line_ids]
    assert scoped == ["line-a"], "the alert on the followed line stays, the one on line B is dropped"
    assert len(network_wide) == MAX_NETWORK_ALERTS_PER_STOP
    assert network_wide == ["net-0", "net-1", "net-2"], "the gravest network-wide alerts survive the cap"


def make_entry(hass: HomeAssistant, stop_id: str = "1201", lines=("0004", "0011"), mode="bus", **options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"STAR {stop_id}",
        unique_id=f"star_{mode}:{stop_id}",
        data={
            "provider": "star",
            "stop_id": stop_id,
            "stop_name": "République" if stop_id == "1201" else "Gares",
            "stop_city": "Rennes",
            "mode": mode,
            "line_names": {"0004": "C4", "0011": "11", "1001": "a"},
            **({CONF_API_KEY: options.pop("api_key")} if "api_key" in options else {}),
        },
        options={"lines": list(lines), **options},
    )
    entry.add_to_hass(hass)
    return entry


async def setup(hass, aioclient_mock, *entries, passages=None):
    data.mock_network(aioclient_mock, passages=passages)
    assert await async_setup_component(hass, "http", {})
    for entry in entries:
        # Setting up the first entry sets up the integration, and with it every entry already added.
        if entry.state is ConfigEntryState.NOT_LOADED:
            await hass.config_entries.async_setup(entry.entry_id)
    # The first departures are fetched in the background, after the setup.
    await hass.async_block_till_done(wait_background_tasks=True)


def _resources(hass):
    lovelace = hass.data["lovelace"]
    return lovelace["resources"] if isinstance(lovelace, dict) else lovelace.resources


async def test_stop_sensor(hass, aioclient_mock) -> None:
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    assert entry.state is ConfigEntryState.LOADED

    state = hass.states.get("sensor.star_republique_next_departure")
    assert state is not None
    a = state.attributes
    assert a["device_class"] == "timestamp"
    assert a["stop_name"] == "République"
    assert a["network"] == "STAR"
    assert a["mode"] == "bus"
    assert a["config_entry_id"] == entry.entry_id
    assert [d["line"] for d in a["departures"]] == ["C4", "11", "C4"]
    first = a["departures"][0]
    assert first["color"] == "#e30613"
    assert first["mode"] == "bus"
    assert first["text_color"] == "#ffffff"
    assert first["realtime"] is True
    assert first["delay"] == 2
    gap = dt_util.parse_datetime(state.state) - dt_util.parse_datetime(first["departure"])
    assert abs(gap.total_seconds()) < 1
    assert [line["name"] for line in a["lines"]] == ["C4", "11"]
    assert [al["id"] for al in a["alerts"]] == ["P1"]
    assert a["alerts"][0]["lines"] == ["C4", "11"]
    assert a["stale"] is False
    assert "STAR" in a["attribution"]


async def test_line_sensors_and_disruption(hass, aioclient_mock) -> None:
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    c4 = hass.states.get("sensor.star_republique_line_c4")
    assert c4 is not None
    assert c4.attributes["line"] == "C4"
    assert c4.attributes["destination"] == "ZA Saint-Sulpice"
    assert len(c4.attributes["next_departures"]) == 2
    assert c4.attributes["stop_name"] == "République"
    line11 = hass.states.get("sensor.star_republique_line_11")
    assert line11.attributes["realtime"] is False
    alert = hass.states.get("binary_sensor.star_republique_traffic_alert")
    assert alert.state == "on"
    assert alert.attributes["level"] == 2


async def test_max_departures_and_lines_filter(hass, aioclient_mock) -> None:
    entry = make_entry(hass, lines=("0004",), max_departures=1)
    await setup(hass, aioclient_mock, entry)
    a = hass.states.get("sensor.star_republique_next_departure").attributes
    assert [d["line"] for d in a["departures"]] == ["C4"]
    assert hass.states.get("sensor.star_republique_line_11") is None


async def test_no_alert_on_the_followed_lines(hass, aioclient_mock) -> None:
    entry = make_entry(hass, stop_id="8000", mode="metro", lines=("1001",))
    await setup(hass, aioclient_mock, entry)
    assert hass.states.get("binary_sensor.star_gares_traffic_alert").state == "off"
    a = hass.states.get("sensor.star_gares_next_departure").attributes
    assert a["departures"][0]["line"] == "a"


async def test_stops_of_a_network_share_one_request(hass, aioclient_mock) -> None:
    first = make_entry(hass)
    second = make_entry(hass, stop_id="1301", lines=("0011",), scan_interval=30)
    await setup(hass, aioclient_mock, first, second)
    assert first.runtime_data is second.runtime_data
    coordinator = first.runtime_data
    assert coordinator.update_interval == timedelta(seconds=30)
    before = len(data.calls_to(aioclient_mock, data.PASSAGES_BUS))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    calls = data.calls_to(aioclient_mock, data.PASSAGES_BUS)
    assert len(calls) == before + 1
    assert calls[-1][1].query["where"] == 'idarret="1201" or idarret="1301"'
    # Lines and alerts are not fetched again at every update.
    assert len(data.calls_to(aioclient_mock, data.LINES_BUS)) == 1
    assert hass.states.get("sensor.star_gares_next_departure").attributes["departures"][0]["line"] == "11"

    # Unloading one stop keeps the coordinator for the other; unloading both drops it.
    assert await hass.config_entries.async_unload(second.entry_id)
    assert hass.data[DOMAIN]["star"] is coordinator
    assert list(coordinator.stops) == [first.entry_id]
    assert await hass.config_entries.async_unload(first.entry_id)
    await hass.async_block_till_done()
    assert "star" not in hass.data[DOMAIN]


async def test_first_update_failure_retries_later(hass, aioclient_mock) -> None:
    """A network down at start does not hold the setup: the stop is unavailable until the polling reaches it."""
    entry = make_entry(hass)
    aioclient_mock.get(data.PASSAGES_BUS, status=500)
    data.mock_network(aioclient_mock)
    assert await async_setup_component(hass, "http", {})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.star_republique_next_departure").state == "unavailable"

    aioclient_mock.clear_requests()
    data.mock_network(aioclient_mock)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    state = hass.states.get("sensor.star_republique_next_departure")
    assert state.state != "unavailable"
    assert len(state.attributes["departures"]) == 3


async def test_stops_set_up_together_share_one_first_fetch(hass, aioclient_mock) -> None:
    """Two stops of a network starting together: one first update asks for both, the setup does not wait for it."""
    first, second = make_entry(hass), make_entry(hass, "1301", lines=("0011",))
    hass.set_state(CoreState.not_running)  # bootstrap: every entry is set up before the start
    data.mock_network(aioclient_mock)
    assert await async_setup_component(hass, "http", {})
    await hass.config_entries.async_setup(first.entry_id)
    assert second.state is ConfigEntryState.LOADED
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert first.runtime_data is second.runtime_data
    calls = data.calls_to(aioclient_mock, data.PASSAGES_BUS)
    assert len(calls) == 1
    assert calls[0][1].query["where"] == 'idarret="1201" or idarret="1301"'
    assert len(data.calls_to(aioclient_mock, data.LINES_BUS)) == 1
    # The start's list of stops is dropped once Home Assistant runs.
    assert "public_transport_starting" not in hass.data


async def test_a_later_failure_keeps_the_departures(hass, aioclient_mock) -> None:
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    aioclient_mock.clear_requests()
    aioclient_mock.get(data.PASSAGES_BUS, status=429)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    state = hass.states.get("sensor.star_republique_next_departure")
    assert state.state != "unavailable"
    assert state.attributes["stale"] is True
    assert "quota" in state.attributes["last_error"]
    assert len(state.attributes["departures"]) == 3


async def test_refresh_action(hass, aioclient_mock) -> None:
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    before = len(data.calls_to(aioclient_mock, data.PASSAGES_BUS))
    await hass.services.async_call(DOMAIN, "refresh", {"config_entry_id": entry.entry_id}, blocking=True)
    assert len(data.calls_to(aioclient_mock, data.PASSAGES_BUS)) == before + 1

    aioclient_mock.clear_requests()
    aioclient_mock.get(data.PASSAGES_BUS, status=500)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "refresh", {}, blocking=True)
    assert err.value.translation_key == "refresh_failed"

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "refresh", {"config_entry_id": "nope"}, blocking=True)


async def test_api_key_reaches_the_provider(hass, aioclient_mock) -> None:
    entry = make_entry(hass, api_key="secret")
    await setup(hass, aioclient_mock, entry)
    assert entry.runtime_data.provider.api_key == "secret"
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry"]["data"][CONF_API_KEY] == "**REDACTED**"
    assert diagnostics["network"]["api_key_set"] is True
    assert diagnostics["network"]["stops"] == ["bus:1201"]
    assert [d["line"] for d in diagnostics["departures"]] == ["C4", "11", "C4"]


async def test_card_is_added_to_the_dashboard_resources(hass, aioclient_mock) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    resources = _resources(hass)
    urls = [item["url"] for item in resources.async_items()]
    assert len(urls) == 1
    assert urls[0].startswith("/public_transport_static/public-transport-card.js?v=")


async def test_card_resource_is_updated_and_deduplicated(hass, aioclient_mock) -> None:
    """A resource of an older card version is moved to the new URL, duplicates are removed."""
    assert await async_setup_component(hass, "lovelace", {})
    resources = _resources(hass)
    await resources.async_load()
    resources.loaded = True
    for version in ("old", "older"):
        await resources.async_create_item(
            {"res_type": "module", "url": f"/public_transport_static/public-transport-card.js?v={version}"}
        )
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    urls = [item["url"] for item in resources.async_items()]
    assert len(urls) == 1
    assert urls[0].startswith("/public_transport_static/public-transport-card.js?v=")
    assert not urls[0].endswith(("=old", "=older"))


async def test_card_resource_failure_falls_back_to_every_page(hass, aioclient_mock, stub_frontend) -> None:
    """When the resources cannot be edited, the card is still loaded on every page."""
    assert await async_setup_component(hass, "lovelace", {})
    resources = _resources(hass)

    async def broken(*_args, **_kwargs):
        raise RuntimeError("storage unavailable")

    resources.async_create_item = broken
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    assert stub_frontend.call_args[0][1].startswith("/public_transport_static/public-transport-card.js?v=")


async def test_card_in_yaml_mode_is_loaded_on_every_page(hass, aioclient_mock, stub_frontend) -> None:
    assert await async_setup_component(hass, "lovelace", {"lovelace": {"mode": "yaml"}})
    entry = make_entry(hass)
    await setup(hass, aioclient_mock, entry)
    assert stub_frontend.call_args[0][1].startswith("/public_transport_static/public-transport-card.js?v=")


async def test_one_key_serves_the_whole_network(hass, aioclient_mock) -> None:
    """The second stop, set up without a key, uses the key of the first one."""
    first = make_entry(hass, api_key="secret")
    second = make_entry(hass, stop_id="1301", lines=("0011",))
    await setup(hass, aioclient_mock, first, second)
    assert second.runtime_data is first.runtime_data
    assert first.runtime_data.provider.api_key == "secret"


async def test_pause_polling(hass, aioclient_mock):
    rules = {"days": list("1234567")}
    entry = make_entry(hass, pause=rules)
    await setup(hass, aioclient_mock, entry)
    coordinator = entry.runtime_data
    await coordinator.async_refresh()
    assert not data.calls_to(aioclient_mock, data.PASSAGES_BUS)
    assert not data.calls_to(aioclient_mock, data.LINES_BUS)
    coordinator.set_pause(entry.entry_id, {})
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert len(data.calls_to(aioclient_mock, data.PASSAGES_BUS)) == 1


async def test_pause_shared_network(hass, aioclient_mock):
    first = make_entry(hass, scan_interval=90)
    second = make_entry(hass, stop_id="1301", scan_interval=30, pause={"days": list("1234567")})
    await setup(hass, aioclient_mock, first, second)
    assert first.runtime_data.update_interval == timedelta(seconds=90)
    calls = data.calls_to(aioclient_mock, data.PASSAGES_BUS)
    assert len(calls) == 1
    assert "1301" not in calls[0][1].query["where"]


def test_local_pause_ranges():
    from datetime import datetime

    from custom_components.public_transport.coordinator import paused

    rules = {"start": "22:00", "end": "06:00", "days": ["6", "7"], "first": "2026-12-21", "last": "2026-12-22"}
    for stamp in ("18 22:00", "18 05:59", "19 12:00", "20 14:00", "21 14:00", "22 12:00"):
        assert paused(rules, datetime.fromisoformat("2026-12-" + stamp))
    assert not paused(rules, datetime.fromisoformat("2026-12-23 06:00"))
    assert not paused(rules, datetime.fromisoformat("2026-12-18 21:59"))
