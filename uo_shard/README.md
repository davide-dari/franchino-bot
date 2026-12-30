# UO Franchino — ModernUO Server

Stack Docker nativo **ARM64** per il server **ModernUO** (`.NET 11`), collegato esclusivamente al client web **UO Nexus** (`https://uo-franchino.duckdns.org/`, stack separato in `/opt/franchino-uonexus/`).

## Architettura

```text
Browser (Chrome / Edge)
   │  https://uo-franchino.duckdns.org/
   ▼
franchino-caddy (TLS)
   │  http://127.0.0.1:8096
   ▼
uonexus-minimal (nginx + proxy WS/TCP)
   │  tcp://172.22.0.2:2593
   ▼
franchino-modernuo (ModernUO .NET 11)
```

## Gestione

- **Server ModernUO:** `/opt/franchino-uo/` (`docker compose up -d --build`)
- **Client Web UO Nexus:** `/opt/franchino-uonexus/` (`docker compose -f docker-compose.minimal.yml -f docker-compose.override.yml up -d`)
- **Isolamento:** entrambi gli stack sono completamente separati da `/opt/franchino-bot/` (`update.sh` non li tocca né li riavvia).
