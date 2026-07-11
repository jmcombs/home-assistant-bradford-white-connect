# Testing harness — auth recursion fix

This branch (`fix/auth-recursion`) is a **local HACS test build**, not intended for upstream merge as-is.

## What is different from upstream

| Item | Upstream | This branch |
| --- | --- | --- |
| Version | `0.2.12` | `0.2.12-authfix1` |
| Client | PyPI `bradford-white-connect-client==0.0.21` | Vendored under `custom_components/bradford_white_connect/bradford_white_connect_client/` (fixed) |
| `manifest.json` `requirements` | pinned PyPI | `[]` (so HA does not reinstall broken 0.0.21) |

The vendored client comes from
https://github.com/jmcombs/bradford_white_connect_client/tree/fix/auth-recursion

## Install via HACS (custom repository)

1. If the official Bradford White Connect integration is installed via HACS, **remove** it first (HACS → integration → ⋮ → Remove) so only one copy of the domain exists. Restart HA if prompted.
2. HACS → **⋮** → **Custom repositories**
3. Repository: `https://github.com/jmcombs/home-assistant-bradford-white-connect`
4. Type: **Integration** → Add
5. Download / redownload **Bradford White Connect**
6. Confirm `config/custom_components/bradford_white_connect/manifest.json` shows `"version": "0.2.12-authfix1"`
7. Restart Home Assistant
8. Re-enable or re-add the integration (email + password only)

## What to verify

- Good credentials → devices/entities update; **no** `RecursionError`
- Bad password → clean auth failure; **no** recursion stack
- Logs stay quiet after a 15–30 min soak

## Upstream path (after testing)

1. Land the client fix + PyPI release
2. Integration PR should only bump `requirements` (no vendored tree)
3. Switch HACS back to the official `ablyler` repository
