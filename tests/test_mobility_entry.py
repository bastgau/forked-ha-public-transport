"""An entry of bike-share stations and park-and-rides alone, with no stop (issue #51): flow, sensors, options."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.public_transport.config_flow import _all_stations
from custom_components.public_transport.const import DOMAIN
from custom_components.public_transport.diagnostics import async_get_config_entry_diagnostics
from custom_components.public_transport.providers import Mobility

from . import star_data as data
from .test_init import make_entry, setup


def make_mobility_entry(hass: HomeAssistant, *keys: str) -> MockConfigEntry:
    names = {"bike:5505": "Sainte-Anne", "bike:5509": "Saint-Georges Piscine", "park:HFR": "Henri Fréville"}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="STAR bikes & P+R",
        unique_id="star_mobility",
        data={"provider": "star", "kind": "mobility"},
        options={"mobility": list(keys), "mobility_names": {k: names[k] for k in keys}},
    )
    entry.add_to_hass(hass)
    return entry


async def _to_mobility(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "star"})
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "mobility"})


async def test_flow_creates_an_entry_of_stations_alone(hass: HomeAssistant, aioclient_mock) -> None:
    data.mock_network(aioclient_mock)
    result = await _to_mobility(hass)
    assert result["step_id"] == "mobility"
    assert result["description_placeholders"] == {"network": "STAR"}
    options = result["data_schema"].schema["mobility"].config["options"]
    # The park-and-rides first, then the bike stations, each by name.
    assert [o["value"] for o in options] == ["park:CVI", "park:HFR", "bike:5509", "bike:5505"]
    assert options[1]["label"] == "P+R Henri Fréville"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mobility": []})
    assert result["errors"] == {"mobility": "no_station_selected"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mobility": ["park:HFR", "bike:5505"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "STAR bikes & P+R"
    assert result["data"] == {"provider": "star", "kind": "mobility"}
    assert result["options"] == {
        "mobility": ["park:HFR", "bike:5505"],
        "mobility_names": {"park:HFR": "Henri Fréville", "bike:5505": "Sainte-Anne"},
    }
    assert result["result"].unique_id == "star_mobility"

    # One such entry per network.
    result = await _to_mobility(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "mobility_configured"


async def test_flow_aborts_without_stations(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(data.BIKES_URL, json=data.page([]))
    aioclient_mock.get(data.PARKS_URL, json=data.page([]))
    result = await _to_mobility(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_station"


async def test_flow_aborts_when_unreachable(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(data.BIKES_URL, status=503)
    aioclient_mock.get(data.PARKS_URL, status=503)
    result = await _to_mobility(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_sensors_without_a_stop(hass: HomeAssistant, aioclient_mock) -> None:
    entry = make_mobility_entry(hass, "bike:5505", "park:HFR")
    await setup(hass, aioclient_mock, entry)
    assert entry.state is ConfigEntryState.LOADED
    states = {s.entity_id: s for s in hass.states.async_all() if s.entity_id.startswith(("sensor.", "binary_sensor."))}
    # Its own device, named in the user's language; no departures sensor and no traffic alert.
    assert set(states) == {
        "sensor.star_bikes_and_p_r_bikes_at_sainte_anne",
        "sensor.star_bikes_and_p_r_free_spaces_at_henri_freville",
    }
    bikes = states["sensor.star_bikes_and_p_r_bikes_at_sainte_anne"]
    assert bikes.state == "7"
    assert bikes.attributes["kind"] == "bike" and bikes.attributes["docks"] == 17
    assert bikes.attributes["network"] == "STAR"
    assert bikes.attributes["logo"] == "/public_transport_static/logos/star.svg"
    assert states["sensor.star_bikes_and_p_r_free_spaces_at_henri_freville"].state == "196"
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.name for d in devices] == ["STAR bikes and P+R"]
    # Neither departures, lines nor alerts are asked for.
    for url in (data.PASSAGES_BUS, data.PASSAGES_METRO, data.LINES_BUS, data.ALERTS_URL):
        assert not data.calls_to(aioclient_mock, url), url

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["departures"] == []
    assert [s["id"] for s in diagnostics["stations"]] == ["bike:5505", "park:HFR"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert DOMAIN not in hass.data or not hass.data[DOMAIN]


async def test_shares_the_network_with_a_stop(hass: HomeAssistant, aioclient_mock) -> None:
    stop = make_entry(hass, lines=("0004",))
    await setup(hass, aioclient_mock, stop)
    # Added once the stop's departures are there: its stations are fetched right away, not at the next update.
    stations = make_mobility_entry(hass, "park:HFR")
    await hass.config_entries.async_setup(stations.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert stop.runtime_data is stations.runtime_data
    assert hass.states.get("sensor.star_republique_next_departure").state != "unavailable"
    assert hass.states.get("sensor.star_bikes_and_p_r_free_spaces_at_henri_freville").state == "196"
    # The stop's entry goes: the coordinator stays for the stations.
    assert await hass.config_entries.async_unload(stop.entry_id)
    assert hass.data[DOMAIN]
    await stations.runtime_data.async_refresh()
    assert stations.runtime_data.last_update_success


async def test_stations_failing_from_the_start(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(data.BIKES_URL, status=503)
    aioclient_mock.get(data.PARKS_URL, status=503)
    entry = make_mobility_entry(hass, "park:HFR")
    assert await async_setup_component(hass, "http", {})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not entry.runtime_data.last_update_success
    assert hass.states.get("sensor.star_bikes_and_p_r_free_spaces_at_henri_freville").state == "unavailable"


async def test_options_of_an_entry_of_stations(hass: HomeAssistant, aioclient_mock) -> None:
    entry = make_mobility_entry(hass, "park:HFR")
    await setup(hass, aioclient_mock, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "stations"
    offered = [o["value"] for o in result["data_schema"].schema["mobility"].config["options"]]
    assert offered == ["park:CVI", "park:HFR", "bike:5509", "bike:5505"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"mobility": [], "scan_interval": 60})
    assert result["errors"] == {"mobility": "no_station_selected"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"mobility": ["park:HFR", "bike:5509"], "scan_interval": 120, "api_key": " key "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        "mobility": ["park:HFR", "bike:5509"],
        "mobility_names": {"park:HFR": "Henri Fréville", "bike:5509": "Saint-Georges Piscine"},
        "scan_interval": 120,
        "api_key": "key",
    }


def test_all_stations_keep_a_followed_one_gone() -> None:
    park = Mobility("HFR", "park", "Henri Fréville", 3)
    bike = Mobility("1", "bike", "Anne", 2)
    choices = _all_stations([bike, park], ["bike:9"], {"bike:9": "Gone"})
    assert list(choices) == ["park:HFR", "bike:1", "bike:9"]
    assert choices["bike:9"] == ("Gone", "Gone")
    assert _all_stations([], ["park:X"])["park:X"] == ("X", "P+R X")


async def test_stations_failing_later_are_flagged_stale(hass: HomeAssistant, aioclient_mock) -> None:
    entry = make_mobility_entry(hass, "park:HFR")
    await setup(hass, aioclient_mock, entry)
    sensor = "sensor.star_bikes_and_p_r_free_spaces_at_henri_freville"
    assert hass.states.get(sensor).attributes["stale"] is False
    aioclient_mock.clear_requests()
    aioclient_mock.get(data.BIKES_URL, status=503)
    aioclient_mock.get(data.PARKS_URL, status=503)
    coordinator = entry.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    # The last figures are kept, flagged stale, and the network's error is told.
    state = hass.states.get(sensor)
    assert state.state == "196" and state.attributes["stale"] is True
    assert coordinator.last_error is not None


async def test_stations_failing_beside_a_stop_are_flagged_stale(hass: HomeAssistant, aioclient_mock) -> None:
    entry = make_entry(hass, lines=("0004",), mobility=["park:HFR"], mobility_names={"park:HFR": "Henri Fréville"})
    await setup(hass, aioclient_mock, entry)
    sensor = "sensor.star_republique_free_spaces_at_henri_freville"
    assert hass.states.get(sensor).state == "196"
    aioclient_mock.clear_requests()
    # The first mock that matches answers: the car parks fail, the rest of the network answers.
    aioclient_mock.get(data.PARKS_URL, status=503)
    data.mock_network(aioclient_mock)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    # The departures are fine: only the stations are flagged.
    assert entry.runtime_data.last_error is None
    state = hass.states.get(sensor)
    assert state.state == "196" and state.attributes["stale"] is True


def test_no_endless_station_fetch_for_a_network_without_any() -> None:
    from custom_components.public_transport.coordinator import NetworkCoordinator

    coordinator = object.__new__(NetworkCoordinator)
    coordinator.data = {}
    coordinator.stops = {}
    coordinator._intervals = {"e": 60}  # noqa: SLF001
    coordinator._pauses = {}  # noqa: SLF001
    coordinator._mobility_wanted = {"e": ["park:X"]}  # noqa: SLF001
    coordinator.provider = type("P", (), {"has_mobility": True})()
    coordinator.mobility = {}
    coordinator.mobility_fetched = False
    assert coordinator.missing_stops()
    # Fetched once, even with no station listed: nothing left to fetch at setup.
    coordinator.mobility_fetched = True
    assert not coordinator.missing_stops()
