/*
 * Service worker minimale di Franchino.
 *
 * Serve SOLO a rendere la dashboard installabile come PWA (Chrome richiede un
 * service worker con un gestore di fetch registrato).
 *
 * Scelta deliberata: NESSUNA cache di HTML o API. La dashboard è un file unico
 * servito dal bot e cambia a ogni aggiornamento: metterla in cache servirebbe
 * una versione vecchia dell'interfaccia. Qui le richieste passano sempre dalla
 * rete; l'unico effetto è abilitare l'installazione.
 */

self.addEventListener('install', () => {
  // attiva subito la nuova versione senza aspettare la chiusura delle schede
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      // se una versione precedente aveva messo qualcosa in cache, la eliminiamo
      try {
        const keys = await caches.keys();
        await Promise.all(keys.map((key) => caches.delete(key)));
      } catch (e) {
        /* nessuna cache da pulire */
      }
      await self.clients.claim();
    })()
  );
});

self.addEventListener('fetch', (event) => {
  // network-only: non chiamiamo event.respondWith → il browser usa la rete.
  // (nessuna risposta dalla cache, quindi nessuna dashboard "vecchia")
  return;
});
