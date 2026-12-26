#!/usr/bin/env bash
set -euo pipefail

# Carica cookies.txt (esportato da finestra in incognito su account YouTube secondario)
# sulla VM Oracle. Franchino rileva e ricarica il file automaticamente senza riavvio.

VM_HOST="${FRANCHINO_VM:-opc@10.8.0.1}"
SSH_KEY="${FRANCHINO_SSH_KEY:-/Users/davidedari/Documents/Progetti/chiavi ssh/ssh-key-2026-10-11.key}"
REMOTE_DEST="/opt/franchino-bot/cookies.txt"

SRC="${1:-}"
if [[ -z "$SRC" ]]; then
  for candidate in \
    "./cookies.txt" \
    "$HOME/Downloads/cookies.txt" \
    "$HOME/Downloads/www.youtube.com_cookies.txt"; do
    if [[ -f "$candidate" ]]; then
      SRC="$candidate"
      break
    fi
  done
fi

if [[ -z "$SRC" || ! -f "$SRC" ]]; then
  echo "❌ File cookies.txt non trovato."
  echo "Uso: ./scripts/upload_cookies.sh [/percorso/a/cookies.txt]"
  exit 1
fi

if [[ ! -s "$SRC" ]]; then
  echo "❌ Il file '$SRC' è vuoto."
  exit 1
fi

if ! grep -q "LOGIN_INFO" "$SRC"; then
  echo "⚠️  Attenzione: LOGIN_INFO non trovato in '$SRC'."
  echo "    Assicurati di esportare i cookie mentre sei loggato su YouTube (meglio da finestra in incognito su https://www.youtube.com/robots.txt)."
fi

echo "📤 Caricamento '$SRC' → $VM_HOST:$REMOTE_DEST ..."
scp -i "$SSH_KEY" -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new "$SRC" "$VM_HOST:/tmp/franchino_cookies_upload.txt"
ssh -i "$SSH_KEY" -o ConnectTimeout=10 "$VM_HOST" "sudo mv /tmp/franchino_cookies_upload.txt $REMOTE_DEST && sudo chmod 644 $REMOTE_DEST"
echo "✅ cookies.txt aggiornato sulla VM! Franchino lo ricarica in automatico."
