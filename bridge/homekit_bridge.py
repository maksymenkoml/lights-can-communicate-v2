"""Files of the built-in HomeKit bridge (Homebridge running only this plugin).

The bridge folder is ``/data/homekit``: Homebridge keeps its identity and
pairings there, and the core writes its config and the plugin credentials.
"""

from qrcodegen import QrCode

BRIDGE_CATEGORY = 2  # HAP accessory category of a bridge
SETUP_PREFIX = "X-HM://"
IP_TRANSPORT = 1 << 28


def setup_uri(pin, setup_id, category=BRIDGE_CATEGORY):
    """Apple Home setup payload of the bridge, as HAP-NodeJS computes it."""
    value = (category >> 1) << 32 | (category & 1) << 31 | IP_TRANSPORT
    value |= int(pin.replace("-", ""))
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    payload = ""
    while value:
        value, rest = divmod(value, 36)
        payload = digits[rest] + payload
    return SETUP_PREFIX + payload.rjust(9, "0") + setup_id


def qr_rows(text):
    """QR code modules as rows of "0"/"1", without the quiet zone."""
    code = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    size = code.get_size()
    return ["".join("1" if code.get_module(x, y) else "0" for x in range(size))
            for y in range(size)]
