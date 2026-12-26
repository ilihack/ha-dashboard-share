"""Name guests in the logbook of Home Assistant."""

from homeassistant.components.logbook import (
    LOGBOOK_ENTRY_ENTITY_ID,
    LOGBOOK_ENTRY_MESSAGE,
    LOGBOOK_ENTRY_NAME,
)
from homeassistant.core import callback

from . import DOMAIN
from .i18n import load_catalogs, translate


@callback
def async_describe_events(hass, async_describe_event):
    # Setup has loaded the catalogs already.
    catalogs = load_catalogs()

    @callback
    def describe(event):
        text = "signed_in" if event.event_type.endswith("sign_in") else "performed"
        message = translate(catalogs, hass.config.language, "ui", text)
        entry = {
            LOGBOOK_ENTRY_NAME: event.data.get("username"),
            LOGBOOK_ENTRY_MESSAGE: message.replace(
                "{action}", str(event.data.get("action"))
            ),
        }
        if isinstance(entity := event.data.get("entity_id"), str):
            entry[LOGBOOK_ENTRY_ENTITY_ID] = entity
        return entry

    for kind in ("sign_in", "action"):
        async_describe_event(DOMAIN, f"{DOMAIN}_{kind}", describe)
