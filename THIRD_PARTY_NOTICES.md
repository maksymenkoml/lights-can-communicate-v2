# Third-party notices

This repository includes data derived from the projects below. The data is
committed as plain Python literals in `lights_can_communicate_v2_core/`; nothing
is downloaded at run time. Sources were retrieved on 2026-12-09 at the commits
named below (except govee-lan-bridge, which is cited for a frame layout).

## govee2mqtt (MIT License)

- Project: https://github.com/wez/govee2mqtt, by Wez Furlong.
- Source commit: `6f5a8449ca63da8bdc7cc696288a993681ff2a69`.
- Used for: the icon of each Govee light SKU (`src/undoc_api` quirks table,
  `quirks.rs`), mapped to a lamp type in
  `lights_can_communicate_v2_core/govee_catalog.py`.

```
MIT License

Copyright (c) 2024-Present Wez Furlong

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## govee-local-api (Apache License 2.0)

- Project: https://github.com/Galorhallen/govee-local-api, by Galorhallen.
- Source commit: `18aa5338fe3ae0071d227885816265edd2072b5d` (branch `develop`).
- Used for: the explicit white (color temperature) range and the RGB flag of each
  Govee light SKU (`light_capabilities.py`), in
  `lights_can_communicate_v2_core/govee_catalog.py`.
- License text: https://www.apache.org/licenses/LICENSE-2.0

The data was extracted into a table and reformatted; the library's code is not
included.

## aiohue (Apache License 2.0)

- Project: https://github.com/home-assistant-libs/aiohue (Home Assistant
  Libraries), by Paulus Schoutsen and Marcel van der Veldt.
- Source commit: `24cf4ce2eec6dddb9fa6936be4693041bdf9db20`.
- Used for: the list of Hue device archetype names (`DeviceArchetypes`), mapped to
  lamp types in `lights_can_communicate_v2_core/lamp_types.py`.
- License text: https://www.apache.org/licenses/LICENSE-2.0

The archetype names were copied into a table; the library's code is not
included.

## govee-lan-bridge (MIT License)

- Project: https://github.com/SamWiIIiams/govee-lan-bridge, by SamWiIIiams.
- Used for: the layout of the `ptReal` section frames of the Govee H60B0 floor lamp
  (switch, colour, white and brightness of one section) and the approximation of
  the RGB of a white from its kelvin, in `bridge/govee_sections.py`. The frames
  were checked on a real lamp on 2026-12-12.
- License text: https://github.com/SamWiIIiams/govee-lan-bridge/blob/main/LICENSE

The frame layout was reimplemented; the project's code is not included.
