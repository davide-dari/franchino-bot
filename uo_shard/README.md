# Mini Shard Ultima Online (ModernUO + WebSocket Bridge)

Stack Docker nativo **ARM64** per eseguire un mini-server **ModernUO** affiancato a Franchino e collegarlo a **ClassicUO Web** tramite ponte WebSocket→TCP (`websockify` + `Caddy` WSS).

## Architettura

```text
Browser (ClassicUO Web)
   │  wss://franchino-app.duckdns.org/uo-ws
   ▼
Caddy (TLS termination)
   │  ws://127.0.0.1:6080
   ▼
franchino-uo-ws (novnc/websockify)
   │  tcp://modernuo:2593
   ▼
franchino-modernuo (ModernUO .NET 9)
```

I client desktop ClassicUO possono anche connettersi direttamente su `franchino-app.duckdns.org:2593` (aprendo la porta TCP `2593` nella Security List Oracle VCN e nel firewall VM).

## 1. Caricare i file dati UO (`uodata/`)

ModernUO non include i file protetti da copyright di Ultima Online. Prima di avviare il server copia i file originali del client UO (`.mul` / `.uop`, `.idx`, `tiledata.mul`, `map0.mul`, ecc.) in:

```bash
/opt/franchino-uo/uodata/
```

Esempio da macOS/PC tramite `scp`:

```bash
scp -i "<chiave-ssh>" -r /percorso/UltimaOnline/* opc@10.8.0.1:/opt/franchino-uo/uodata/
```

## 2. Configurare il percorso dati e avviare

Al primo avvio ModernUO genera `./config/modernuo.json`. Verifica che `dataDirectories` punti a `["/app/uodata"]` e che il primo account admin sia configurato in console.

```bash
cd /opt/franchino-uo
mkdir -p config saves logs uodata
sudo docker compose up -d --build
```

## 3. Route WebSocket in Caddy (`/opt/franchino-caddy/Caddyfile`)

```caddy
franchino-app.duckdns.org {
    handle /uo-ws* {
        uri strip_prefix /uo-ws
        reverse_proxy 127.0.0.1:6080
    }
    reverse_proxy 127.0.0.1:8090
}
```

Ricaricare Caddy:

```bash
sudo docker exec franchino-caddy caddy reload --config /etc/caddy/Caddyfile
```

## 4. Note di sicurezza & risorse

- `franchino-modernuo`: limite RAM `1536M` (lascia ampio margine a Ollama e Franchino sulla VM da 10 GiB).
- `franchino-uo-ws`: limite RAM `64M`, esposto **solo** su `127.0.0.1:6080` dietro HTTPS/WSS di Caddy.
- Il client **ClassicUO Web** (`play.classicuo.org`) ha il layer web/WASM closed-source: il ponte `wss://franchino-app.duckdns.org/uo-ws` è già pronto per essere collegato da un shard compatibile o dal bridge WebSocket.
