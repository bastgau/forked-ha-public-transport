"""Constants for the Public Transport integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "public_transport"

CONF_PROVIDER: Final = "provider"
CONF_STOP_ID: Final = "stop_id"
CONF_STOP_NAME: Final = "stop_name"
CONF_STOP_CITY: Final = "stop_city"
CONF_MODE: Final = "mode"
CONF_NETWORK: Final = "network"
CONF_LINES: Final = "lines"
CONF_QUERY: Final = "query"
CONF_STOP: Final = "stop"
CONF_PAUSE: Final = "pause"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_MAX_DEPARTURES: Final = "max_departures"
# Departures hidden on the stop's device: patterns on the destination, or on the line and the destination.
CONF_HIDE_PATTERNS: Final = "hide_patterns"
# Bike-share stations and park-and-rides followed with the stop (keys "bike:<id>" / "park:<id>"), on networks that
# publish them (Provider.has_mobility).
CONF_MOBILITY: Final = "mobility"
# An entry of bike-share stations and park-and-rides alone, with no stop (data `kind`): one per network.
CONF_KIND: Final = "kind"
KIND_MOBILITY: Final = "mobility"
# Their names when they were chosen (sensor names, offline).
CONF_MOBILITY_NAMES: Final = "mobility_names"
# The options list the stations within this distance of the stop (metres), nearest first, and the followed ones.
MOBILITY_RADIUS: Final = 3000
MAX_MOBILITY_CHOICES: Final = 20

# Real-time data changes about every 30 s: one minute is close enough for a countdown that the card ticks itself,
# and the network coordinator asks for every stop of a network in one request.
DEFAULT_SCAN_INTERVAL: Final = 60
MIN_SCAN_INTERVAL: Final = 30
MAX_SCAN_INTERVAL: Final = 600
DEFAULT_MAX_DEPARTURES: Final = 6
# Traffic alerts and line colors change rarely: fetched less often than the departures.
# Some networks (e.g. SNCF) broadcast every regional disruption network-wide, with no line in the feed, so a
# single stop would otherwise inherit hundreds of them. Line-scoped alerts are always kept; the network-wide
# ones are capped per stop.
MAX_NETWORK_ALERTS_PER_STOP: Final = 3

ALERTS_REFRESH: Final = timedelta(minutes=5)
LINES_REFRESH: Final = timedelta(hours=24)
# A departure stays listed this long after its time (the vehicle may still be at the stop).
DEPARTED_GRACE: Final = timedelta(seconds=30)

SERVICE_REFRESH: Final = "refresh"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"

FRONTEND_URL: Final = "/public_transport_static"
CARD_FILENAME: Final = "public-transport-card.js"
# Network logos served with the card: frontend/logos/<provider key>.svg or .png (":" of generic networks as "-").
LOGOS_DIR: Final = "logos"
