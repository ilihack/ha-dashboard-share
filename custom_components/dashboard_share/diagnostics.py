"""Describe shares for bug reports without names, addresses or keys."""

from collections import Counter

RIGHTS = (
    "native",
    "details",
    "control",
    "history",
    "statistics",
    "camera",
    "calendar",
    "templates",
    "fp2",
)


async def async_get_config_entry_diagnostics(hass, entry):
    service = entry.runtime_data
    accounts = []
    for username, account in service.accounts.items():
        overview = service.sessions.overview(username)
        accounts.append(
            {
                "active": account["active"],
                "personal_link": bool(account.get("key")),
                "remember": account.get("remember") is True,
                "limited_dates": bool(account["first"] or account["last"]),
                "limited_hours": bool(account["start"]),
                "sessions": overview["signed_in"],
                "wrong_passwords": overview["failures"],
                "shares": [
                    {
                        "rights": [r for r in RIGHTS if grant.get(r) is True],
                        "edit": grant.get("edit"),
                        "tabs": len(grant["tabs"]) if "tabs" in grant else "all",
                        "entities": Counter(
                            eid.split(".")[0] for eid in grant["entities"]
                        ),
                        "controls": len(grant.get("controls") or ()),
                        "actions": len(grant.get("actions", ())),
                    }
                    for grant in account["grants"].values()
                ],
            }
        )
    return {
        "accounts": accounts,
        "problems": Counter(reason for reason, *_ in await service.problems()),
        "live_views": len(service.live.streams),
    }
