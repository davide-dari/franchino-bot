#!/bin/bash
# ========================================================
# Aggiornamento rapido del container Franchino
# Uso:
#   ./update.sh         -> build incrementale ultra-veloce (~3-8s)
#   ./update.sh --full  -> rebuild completo senza cache
# ========================================================

set -e
cd "$(dirname "$0")"

FULL_REBUILD=0
if [ "$1" = "--full" ]; then
    FULL_REBUILD=1
fi

echo "📥 Scaricamento ultimi aggiornamenti da git..."
git pull --ff-only origin main || echo "⚠️ Git pull non riuscito o già aggiornato, proseguo..."

DOCKER_CMD="docker compose"
if ! docker compose version &> /dev/null; then
    if sudo docker compose version &> /dev/null; then
        DOCKER_CMD="sudo docker compose"
    fi
fi

if [ "$FULL_REBUILD" -eq 1 ]; then
    echo "🔄 Rebuild completo (--no-cache) di Franchino..."
    $DOCKER_CMD build --no-cache franchino-bot
    $DOCKER_CMD up -d --force-recreate
else
    echo "⚡ Build rapido (con cache layer) di Franchino..."
    $DOCKER_CMD build franchino-bot
    # Ricrea solo i servizi cambiati, senza riavviare Postgres e Ollama inutilmente
    $DOCKER_CMD up -d --remove-orphans
fi

echo "🧠 Verifica modello Gemma 2 2B..."
if ! $DOCKER_CMD exec -T ollama ollama list 2>/dev/null | grep -q "gemma2:2b"; then
    $DOCKER_CMD exec -T ollama ollama pull gemma2:2b || true
else
    echo "✅ Gemma 2 2B già presente in locale (salto pull)."
fi

echo "✅ Franchino aggiornato e operativo!"
$DOCKER_CMD ps
