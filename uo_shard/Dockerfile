# ==============================================================================
# ModernUO Server - Multi-stage ARM64-native build (.NET)
# Builds ModernUO from source cleanly for Oracle ARM64 (or x86_64) hosts.
# ==============================================================================
FROM mcr.microsoft.com/dotnet/sdk:11.0 AS build

RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
ARG MODERNUO_REF=main
RUN git clone --branch "${MODERNUO_REF}" https://github.com/modernuo/ModernUO.git .

RUN chmod +x ./publish.sh && ./publish.sh release

# ==============================================================================
# Runtime stage (lightweight)
# ==============================================================================
FROM mcr.microsoft.com/dotnet/runtime:11.0 AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
        libargon2-1 \
        libicu-dev \
        libisal2 \
        ca-certificates \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /src/Distribution/ ./

# Persistent volumes
# - /app/Configuration : modernuo.json & server settings (rw)
# - /app/Saves         : world saves & accounts
# - /app/Logs          : server logs
# - /app/uodata        : legal Ultima Online client data files (.mul / .uop)
VOLUME ["/app/Configuration", "/app/Saves", "/app/Logs", "/app/uodata"]

EXPOSE 2593

CMD ["dotnet", "ModernUO.dll"]
