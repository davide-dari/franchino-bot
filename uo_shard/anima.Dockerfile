# ==============================================================================
# Anima Web Client (uotavern/anima-client) - Multi-stage ARM64 Rust build
# Serves real isometric UO graphics (artLegacyMUL/anim/hues/light) via PixiJS
# WebGPU/WebGL2 right inside the browser, speaking native TCP to ModernUO.
# ==============================================================================
FROM rust:1.86-bookworm AS build

RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        pkg-config \
        libssl-dev \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN git clone --depth 1 https://github.com/uotavern/anima-client.git .

# Build only the lightweight human-playable `play` server binary
RUN cargo build --release -p anima-net --bin play

# ==============================================================================
# Runtime stage (minimal)
# ==============================================================================
FROM debian:bookworm-slim AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        libssl3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /src/target/release/play /app/play
COPY --from=build /src/web /app/web
COPY franchino_anima_patch.js /app/web/franchino_anima_patch.js
RUN sed -i 's|</body>|<script src="franchino_anima_patch.js?v=4"></script></body>|' /app/web/index.html \
    && sed -i 's|fetch("/input"|fetch("input"|g; s|fetch("/housecatalog"|fetch("housecatalog"|g; s|fetch("/log"|fetch("log"|g' /app/web/js/*.js \
    && sed -i 's|const src = "worldmap.png?v=2" + (facet ? "&facet=" + facet : "");|const src = "worldmap.png?v=2";|' /app/web/js/07-hud.js \
    && sed -i 's|grayFar: true,|grayFar: false,|g' /app/web/js/00-state.js

ENV ANIMA_LOGIN=1 \
    ANIMA_BIND=0.0.0.0 \
    ANIMA_PROFILE_DIR=/app/profile

EXPOSE 8095

CMD ["/app/play", "modernuo", "2593", "", "", "8095", "/app/web", "/app/uodata"]
