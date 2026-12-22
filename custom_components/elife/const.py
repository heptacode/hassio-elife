"""Constants for the e-Life integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "elife"

# Config entry keys
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"
CONF_DEVICE_UUID: Final = "device_uuid"
CONF_AC_UIDS: Final = "ac_uids"
CONF_LIGHT_UIDS: Final = "light_uids"
CONF_HEAT_UIDS: Final = "heat_uids"
CONF_VENT_UID: Final = "vent_uid"
CONF_DOOR_LOCK_UID: Final = "door_lock_uid"
CONF_ELEVATOR_UID: Final = "elevator_uid"
CONF_ELEVATOR_DIRECTION: Final = "elevator_direction"
CONF_EV_ROOM_KEY: Final = "ev_room_key"
CONF_EV_USER_KEY: Final = "ev_user_key"

ELEVATOR_DIRECTIONS: Final = ("down", "up")
DEFAULT_ELEVATOR_DIRECTION: Final = "down"

# Polling
# Device states (AC / light / heat / vent) change often and are user-visible.
DEVICE_SCAN_INTERVAL: Final = timedelta(seconds=30)
# Weather, energy, visitor log and EV chargers change slowly; poll them less
# often to keep the load on the apartment server low.
SLOW_SCAN_INTERVAL: Final = timedelta(minutes=10)
UPDATE_TIMEOUT: Final = 90  # seconds, whole refresh cycle (includes retries)
REQUEST_TIMEOUT: Final = 30  # seconds, single HTTP request
# Wait before retrying a request that failed with a connection error.
RETRY_DELAY: Final = 1.0  # seconds
MAX_CONCURRENT_REQUESTS: Final = 4
# A poll that started before (or shortly after) a command may return the
# device's old state; keep the optimistic state for that device instead.
COMMAND_GRACE: Final = 5.0  # seconds
# After a command, re-read the device status after this delay so the entity
# shows the state the server actually reports.
CONFIRM_DELAY: Final = 1.0  # seconds

# ELIFE API
BASE_URL: Final = "https://smartelife.apt.co.kr"

# Values the official iOS app sends. The server may start rejecting old app
# versions, so keep every spoofed client value in one place.
APP_VERSION: Final = "1.1.4"
APP_BUILD: Final = "5"
DEVICE_MAKE: Final = "Apple"
DEVICE_MODEL: Final = "iPhone17,2"
DEVICE_OS: Final = "ios"
DEVICE_OS_VERSION: Final = "26.1"

USER_AGENT: Final = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 9_2 like Mac OS X) "
    "AppleWebKit/601.1.46 (KHTML, like Gecko) Mobile/13C75 DAELIM/IOS"
)
CSRF_USER_AGENT: Final = (
    f"elife2021/{APP_VERSION} (kr.co.daelimcorp.elife; build:{APP_BUILD}; "
    f"iOS {DEVICE_OS_VERSION}.0) Alamofire/4.9.1"
)

# Response markers the server uses for an expired / invalid session.
AUTH_ERROR_MARKERS: Final = frozenset(
    {"accountError2", "requireLoginForAjax", "unauthorized", "401"}
)
# Values of "result" in command responses (compared lowercase).
COMMAND_SUCCESS_RESULTS: Final = frozenset({"ok", "success", "true", "0", "200"})
COMMAND_FAILURE_RESULTS: Final = frozenset({"fail", "failure", "error", "false", "n"})

# HA storage
STORAGE_VERSION: Final = 1
LEGACY_STORAGE_KEY: Final = f"{DOMAIN}.tokens"


def storage_key(entry_id: str) -> str:
    """Return the per-entry token storage key."""
    return f"{DOMAIN}.tokens.{entry_id}"


# Services
SERVICE_CLEAR_TOKEN: Final = "clear_token"
SERVICE_REGISTER_VISITOR_CAR: Final = "register_visitor_car"
ATTR_ENTRY_ID: Final = "entry_id"
ATTR_CAR_NUMBER: Final = "car_number"
ATTR_VISIT_DATE: Final = "visit_date"

# Device
MANUFACTURER: Final = "DL E&C"
MODEL: Final = "Smart e-Life"
