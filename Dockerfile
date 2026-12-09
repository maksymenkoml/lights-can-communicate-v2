# The core image: the pinned diyHue runtime (the gateway's Hue implementation and
# Python) with the core's archive and gateway modules. See
# docs/design/2026-11-26-container-image.md.
ARG BASE=diyhue/core@sha256:392c1c39a5b46168d1d6d8582abd266586bdd45d61fb3459fa95821c710ffcba
# Node 24.22.3 for the built-in HomeKit bridge (Homebridge running only this plugin).
# See docs/design/2026-11-29-built-in-homekit-bridge.md.
ARG NODE=node:24-trixie-slim@sha256:4d00acb4bcc42c454c4eb801526f7ad7f772ea3bd4fd168c5cc2e384abcbb9d4

# Homebridge and its dependencies are plain JavaScript: installed once on the build
# platform from the pinned lockfile, without install scripts.
FROM --platform=$BUILDPLATFORM ${NODE} AS homekit
WORKDIR /opt/homekit
COPY homekit/package.json homekit/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
COPY homebridge/package.json /opt/homekit/plugins/homebridge-lights-can-communicate-v2/
COPY homebridge/index.js /opt/homekit/plugins/homebridge-lights-can-communicate-v2/
COPY homebridge/lib/ /opt/homekit/plugins/homebridge-lights-can-communicate-v2/lib/
# The Node image carries no license text for the node binary: fetch the LICENSE of
# the exact release tag (the same version on every platform of the pinned image).
RUN node -e 'fetch(`https://raw.githubusercontent.com/nodejs/node/${process.version}/LICENSE`).then(async (r) => { const t = await r.text(); if (!r.ok || !t.startsWith("Node.js is licensed for use as follows")) throw new Error(`Node.js LICENSE ${r.status}`); require("fs").writeFileSync("/node-LICENSE", t); })'

FROM ${NODE} AS node

FROM ${BASE} AS build
WORKDIR /src
COPY . .
RUN python3 -B -m lights_can_communicate_v2_core.dist --output /release

FROM ${BASE}
COPY --from=build /release/gateway/ /probe/
# The gateway imports the core package from the archive next to its modules; the
# entrypoint runs the same archive.
COPY --from=build /release/lights-can-communicate-v2.pyz /probe/lights-can-communicate-v2.pyz
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=homekit /opt/homekit/ /opt/homekit/
# The project license, the third-party notice and the Node.js license travel with
# the image.
COPY LICENSE NOTICE /usr/share/doc/lights-can-communicate-v2/
COPY --from=homekit /node-LICENSE /usr/share/doc/lights-can-communicate-v2/node-LICENSE
WORKDIR /data
VOLUME /data
STOPSIGNAL SIGTERM
LABEL org.opencontainers.image.source="https://github.com/maksymenkoml/lights-can-communicate-v2" \
      org.opencontainers.image.description="Lights Can Communicate v2 core: virtual Hue bridge, Govee adapter and Light Studio, HomeKit bridge"
ENTRYPOINT ["python3", "-I", "-B", "/probe/lights-can-communicate-v2.pyz", "container"]
CMD []
