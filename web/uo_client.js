/*
 * uo_client.js - Client Web/Canvas nativo leggero per Ultima Online (ModernUO)
 * ----------------------------------------------------------------------------
 * Si connette in binario via WebSocket (wss://franchino-app.duckdns.org/uo-ws)
 * al ponte websockify -> ModernUO:2593 senza alcun plugin né iframe esterno.
 *
 * Funzionalità:
 *  - Handshake completo login: 0xEF -> 0x80 -> 0xA8 -> 0xA0 -> 0x8C
 *  - Redirect trasparente game server: authKey (4B) + 0x91
 *  - Decompressore Huffman UO bit-esatto (tabella standard 257 simboli)
 *  - Lista personaggi (0xA9), creazione personaggio (0xF8), login (0x5D)
 *  - Canvas 2D live centrato sulle coordinate reali (X, Y, Z)
 *  - Movimento reale WASD / Frecce / D-Pad touch (0x02 / 0x22 / 0x21)
 *  - Mobili / NPC (0x78 / 0x77 / 0x20) e oggetti vicini (0x1A / 0xF3)
 *  - Chat & Journal live bidirezionale (0x1C / 0xAE / 0xAD), comandi GM [save, [CreateWorld
 */
(function () {
  "use strict";

  // Tabella Huffman standard Ultima Online (RunUO / ServUO / ModernUO)
  const HUFF_PAIRS = [
    0x2,0x000,0x5,0x01F,0x6,0x022,0x7,0x034,0x7,0x075,0x6,0x028,0x6,0x03B,0x7,0x032,0x8,0x0E0,0x8,0x062,
    0x7,0x056,0x8,0x079,0x9,0x19D,0x8,0x097,0x6,0x02A,0x7,0x057,0x8,0x071,0x8,0x05B,0x9,0x1CC,0x8,0x0A7,
    0x7,0x025,0x7,0x04F,0x8,0x066,0x8,0x07D,0x9,0x191,0x9,0x1CE,0x7,0x03F,0x9,0x090,0x8,0x059,0x8,0x07B,
    0x8,0x091,0x8,0x0C6,0x6,0x02D,0x9,0x186,0x8,0x06F,0x9,0x093,0xA,0x1CC,0x8,0x05A,0xA,0x1AE,0xA,0x1C0,
    0x9,0x148,0x9,0x14A,0x9,0x082,0xA,0x19F,0x9,0x171,0x9,0x120,0x9,0x0E7,0xA,0x1F3,0x9,0x14B,0x9,0x100,
    0x9,0x190,0x6,0x013,0x9,0x161,0x9,0x125,0x9,0x133,0x9,0x195,0x9,0x173,0x9,0x1CA,0x9,0x086,0x9,0x1E9,
    0x9,0x0DB,0x9,0x1EC,0x9,0x08B,0x9,0x085,0x5,0x00A,0x8,0x096,0x8,0x09C,0x9,0x1C3,0x9,0x19C,0x9,0x08F,
    0x9,0x18F,0x9,0x091,0x9,0x087,0x9,0x0C6,0x9,0x177,0x9,0x089,0x9,0x0D6,0x9,0x08C,0x9,0x1EE,0x9,0x1EB,
    0x9,0x084,0x9,0x164,0x9,0x175,0x9,0x1CD,0x8,0x05E,0x9,0x088,0x9,0x12B,0x9,0x172,0x9,0x10A,0x9,0x08D,
    0x9,0x13A,0x9,0x11C,0xA,0x1E1,0xA,0x1E0,0x9,0x187,0xA,0x1DC,0xA,0x1DF,0x7,0x074,0x9,0x19F,0x8,0x08D,
    0x8,0x0E4,0x7,0x079,0x9,0x0EA,0x9,0x0E1,0x8,0x040,0x7,0x041,0x9,0x10B,0x9,0x0B0,0x8,0x06A,0x8,0x0C1,
    0x7,0x071,0x7,0x078,0x8,0x0B1,0x9,0x14C,0x7,0x043,0x8,0x076,0x7,0x066,0x7,0x04D,0x9,0x08A,0x6,0x02F,
    0x8,0x0C9,0x9,0x0CE,0x9,0x149,0x9,0x160,0xA,0x1BA,0xA,0x19E,0xA,0x39F,0x9,0x0E5,0x9,0x194,0x9,0x184,
    0x9,0x126,0x7,0x030,0x8,0x06C,0x9,0x121,0x9,0x1E8,0xA,0x1C1,0xA,0x11D,0xA,0x163,0xA,0x385,0xA,0x3DB,
    0xA,0x17D,0xA,0x106,0xA,0x397,0xA,0x24E,0x7,0x02E,0x8,0x098,0xA,0x33C,0xA,0x32E,0xA,0x1E9,0x9,0x0BF,
    0xA,0x3DF,0xA,0x1DD,0xA,0x32D,0xA,0x2ED,0xA,0x30B,0xA,0x107,0xA,0x2E8,0xA,0x3DE,0xA,0x125,0xA,0x1E8,
    0x9,0x0E9,0xA,0x1CD,0xA,0x1B5,0x9,0x165,0xA,0x232,0xA,0x2E1,0xB,0x3AE,0xB,0x3C6,0xB,0x3E2,0xA,0x205,
    0xA,0x29A,0xA,0x248,0xA,0x2CD,0xA,0x23B,0xB,0x3C5,0xA,0x251,0xA,0x2E9,0xA,0x252,0x9,0x1EA,0xB,0x3A0,
    0xB,0x391,0xA,0x23C,0xB,0x392,0xB,0x3D5,0xA,0x233,0xA,0x2CC,0xB,0x390,0xA,0x1BB,0xB,0x3A1,0xB,0x3C4,
    0xA,0x211,0xA,0x203,0x9,0x12A,0xA,0x231,0xB,0x3E0,0xA,0x29B,0xB,0x3D7,0xA,0x202,0xB,0x3AD,0xA,0x213,
    0xA,0x253,0xA,0x32C,0xA,0x23D,0xA,0x23F,0xA,0x32F,0xA,0x11C,0xA,0x384,0xA,0x31C,0xA,0x17C,0xA,0x30A,
    0xA,0x2E0,0xA,0x276,0xA,0x250,0xB,0x3E3,0xA,0x396,0xA,0x18F,0xA,0x204,0xA,0x206,0xA,0x230,0xA,0x265,
    0xA,0x212,0xA,0x23E,0xB,0x3AC,0xB,0x393,0xB,0x3E1,0xA,0x1DE,0xB,0x3D6,0xA,0x31D,0xB,0x3E5,0xB,0x3E4,
    0xA,0x207,0xB,0x3C7,0xA,0x277,0xB,0x3D4,0x8,0x0C0,0xA,0x162,0xA,0x3DA,0xA,0x124,0xA,0x1B4,0xA,0x264,
    0xA,0x33D,0xA,0x1D1,0xA,0x1AF,0xA,0x39E,0xA,0x24F,0xB,0x373,0xA,0x249,0xB,0x372,0x9,0x167,0xA,0x210,
    0xA,0x23A,0xA,0x1B8,0xB,0x3AF,0xA,0x18E,0xA,0x2EC,0x7,0x062,0x4,0x00D,
  ];

  // Costruisce l'albero binario Huffman una volta sola
  const HUFF_ROOT = [null, null];
  for (let sym = 0; sym < 257; sym++) {
    const bitLen = HUFF_PAIRS[sym * 2];
    const code = HUFF_PAIRS[sym * 2 + 1];
    let node = HUFF_ROOT;
    for (let b = bitLen - 1; b >= 0; b--) {
      const bit = (code >> b) & 1;
      if (b === 0) {
        node[bit] = sym;
      } else {
        if (!Array.isArray(node[bit])) node[bit] = [null, null];
        node = node[bit];
      }
    }
  }

  class UOHuffman {
    constructor() {
      this.node = HUFF_ROOT;
    }
    reset() {
      this.node = HUFF_ROOT;
    }
    decode(bytes) {
      const out = [];
      for (let i = 0; i < bytes.length; i++) {
        const byte = bytes[i];
        for (let b = 7; b >= 0; b--) {
          const bit = (byte >> b) & 1;
          const next = this.node[bit];
          if (typeof next === "number") {
            if (next === 256) {
              // End-of-packet: scarta i bit di padding del byte corrente
              this.node = HUFF_ROOT;
              break;
            }
            out.push(next);
            this.node = HUFF_ROOT;
          } else if (Array.isArray(next)) {
            this.node = next;
          } else {
            this.node = HUFF_ROOT;
          }
        }
      }
      return new Uint8Array(out);
    }
  }

  // Lunghezze fisse dei pacchetti S->C più comuni (0 = lunghezza variabile uint16 ai byte 1..2)
  const FIXED_LEN = {
    0x1B: 37,  // Login Confirm
    0x20: 19,  // Draw Game Player
    0x21: 8,   // Char Move Reject
    0x22: 3,   // Char Move Ack
    0x24: 7,   // Draw Container
    0x25: 21,  // Add Item to Container
    0x27: 2,   // Reject Move Item
    0x2C: 2,   // Resurrection Menu
    0x2E: 15,  // Worn Item
    0x2F: 10,  // Fight Occurring
    0x3B: 0,
    0x4F: 2,   // Overall Light Level
    0x53: 2,   // Idle Warning
    0x54: 12,  // Play Sound Effect
    0x55: 1,   // Login Complete
    0x5B: 4,   // Time
    0x65: 4,   // Set Weather
    0x6C: 19,  // Target Cursor
    0x6D: 3,   // Play Music
    0x6E: 14,  // Character Animation
    0x72: 5,   // War Mode
    0x73: 2,   // Ping
    0x77: 17,  // Update Player
    0x7B: 2,   // Season? fallback
    0x82: 2,   // Login Denied
    0x85: 2,   // Delete Char Failed
    0x8C: 11,  // Connect to Game Server
    0xA1: 9,   // Update Current Health
    0xA2: 9,   // Update Current Mana
    0xA3: 9,   // Update Current Stamina
    0xAA: 5,   // Allow Attack
    0xAF: 13,  // Display Death
    0xB9: 5,   // Enable Locked Client Features (7.x)
    0xBA: 6,   // Quest Arrow
    0xBC: 3,   // Seasonal Info
    0xBF: 0,   // General Info (variable)
    0xC0: 36,  // Graphical Effect
    0xC8: 2,   // Client View Range
    0xD1: 2,   // Logout Status
    0xD6: 0,   // Mega Cliloc (variable)
    0xDC: 9,   // SE OPL Info
    0xDD: 0,   // Compressed Gump
    0xDF: 0,   // Buff/Debuff
    0xF3: 26,  // Object Info (SA/7.x)
    0x1D: 5,   // Delete Object
    0x11: 0,   // Status Bar Info (variable)
    0x1A: 0,   // Object Info old (variable)
    0x1C: 0,   // ASCII Speech (variable)
    0x3A: 0,   // Send Skills (variable)
    0x3C: 0,   // Add Multiple Items
    0x70: 28,  // Graphical Effect
    0x74: 0,   // Shop List
    0x78: 0,   // Draw Object (variable)
    0x86: 0,   // Resend Chars
    0x98: 0,   // All Names
    0x9E: 0,   // Sell List
    0xA8: 0,   // Server List (variable)
    0xA9: 0,   // Characters / Starting Locations (variable)
    0xAE: 0,   // Unicode Speech (variable)
    0xB0: 0,   // Send Gump
    0xB8: 0,   // Profile
    0xC1: 0,   // Cliloc Message
    0xCC: 0,   // Cliloc Affix
    0xE2: 10,  // New Mobile Animation
    0xF0: 0,   // Krrios/Custom
    0xF1: 0,
    0xF5: 21,  // New Map Message
  };

  const LOGIN_DENIED = {
    0x00: "Account inesistente o non valido",
    0x01: "Account già connesso",
    0x02: "Account bloccato / bannato",
    0x03: "Credenziali non valide",
    0x04: "Errore di comunicazione",
    0x05: "Account inattivo",
  };

  const DIR_DELTAS = [
    [0, -1],  // 0 N
    [1, -1],  // 1 NE
    [1, 0],   // 2 E
    [1, 1],   // 3 SE
    [0, 1],   // 4 S
    [-1, 1],  // 5 SW
    [-1, 0],  // 6 W
    [-1, -1], // 7 NW
  ];
  const DIR_NAMES = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];

  const encAscii = (str, len) => {
    const out = new Uint8Array(len);
    for (let i = 0; i < Math.min(str.length, len); i++) out[i] = str.charCodeAt(i) & 0x7F;
    return out;
  };
  const readAscii = (u8, off, len) => {
    let s = "";
    for (let i = off; i < off + len && i < u8.length; i++) {
      if (u8[i] === 0) break;
      s += String.fromCharCode(u8[i]);
    }
    return s;
  };
  const readUtf16BE = (dv, off, byteLen) => {
    let s = "";
    for (let i = 0; i + 1 < byteLen && off + i + 1 < dv.byteLength; i += 2) {
      const code = dv.getUint16(off + i, false);
      if (code === 0) break;
      s += String.fromCharCode(code);
    }
    return s;
  };
  const concatU8 = (a, b) => {
    const r = new Uint8Array(a.length + b.length);
    r.set(a, 0);
    r.set(b, a.length);
    return r;
  };
  const hex2 = (n) => "0x" + (n & 0xFF).toString(16).toUpperCase().padStart(2, "0");

  // Stato globale del client UO Web
  const S = {
    ws: null,
    wsUrl: "wss://franchino-app.duckdns.org/uo-ws",
    phase: "disconnected", // disconnected | login | servers | game_login | chars | ingame
    username: "",
    password: "",
    authKey: 0,
    compressed: false,
    huff: new UOHuffman(),
    rxBuf: new Uint8Array(0),
    servers: [],
    chars: [],
    cities: [],
    seq: 0,
    pendingMoves: [],
    player: { serial: 0, name: "", body: 0x0190, x: 1496, y: 1629, z: 10, dir: 4, map: 0, hp: 100, maxHp: 100, mana: 50, maxMana: 50, stam: 100, maxStam: 100 },
    mobiles: new Map(), // serial -> {x,y,z,body,dir,name,color}
    items: new Map(),   // serial -> {x,y,z,graphic,amount}
    journal: [],
    packets: [],
    rafId: 0,
    lastMoveAt: 0,
    keysDown: new Set(),
    showGrid: true,
    trail: [],
    pulse: 0,
  };

  const el = (id) => document.getElementById(id);

  function addJournal(text, kind = "sys", speaker = "") {
    const ts = new Date().toLocaleTimeString("it-IT", { hour12: false });
    S.journal.push({ ts, text, kind, speaker });
    if (S.journal.length > 120) S.journal.shift();
    const box = el("uofJournal");
    if (!box) return;
    const line = document.createElement("div");
    line.style.padding = "2px 0";
    line.style.lineHeight = "1.35";
    const col = kind === "err" ? "#f87171" : kind === "ok" ? "#4ade80" : kind === "chat" ? "#f8fafc" : "#e0b45c";
    line.innerHTML = `<span style="opacity:.45;font-size:10.5px">[${ts}]</span> <span style="color:${col}">${escapeHtml(speaker ? speaker + ": " : "")}${escapeHtml(text)}</span>`;
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
  }

  function logPkt(dir, opcode, len) {
    const entry = `${dir} ${hex2(opcode)} (${len}B)`;
    S.packets.push(entry);
    if (S.packets.length > 40) S.packets.shift();
    const box = el("uofPktLog");
    if (box) box.textContent = S.packets.slice(-14).join("  ·  ");
  }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function setUiPhase(phase, statusMsg) {
    S.phase = phase;
    const pill = el("uofClientPill");
    if (pill) {
      const map = {
        disconnected: ["Disconnesso", "#9ca3af"],
        login: ["Connessione...", "#fbbf24"],
        servers: ["Scelta Shard", "#38bdf8"],
        game_login: ["Accesso Mondo...", "#fbbf24"],
        chars: ["Personaggi", "#e0b45c"],
        ingame: ["IN GIOCO", "#4ade80"],
      };
      const [label, color] = map[phase] || [phase, "#9ca3af"];
      pill.textContent = `● ${statusMsg || label}`;
      pill.style.color = color;
    }
    const show = (id, on) => { const n = el(id); if (n) n.style.display = on ? "" : "none"; };
    show("uofLoginPanel", phase === "disconnected" || phase === "login");
    show("uofServersPanel", phase === "servers");
    show("uofCharsPanel", phase === "chars");
    show("uofGamePanel", phase === "ingame");
    show("uofDisconnectBtn", phase !== "disconnected");
    if (phase === "ingame") startCanvasLoop();
  }

  function sendRaw(u8) {
    if (!S.ws || S.ws.readyState !== WebSocket.OPEN) return;
    S.ws.send(u8.buffer.slice(u8.byteOffset, u8.byteOffset + u8.byteLength));
    if (u8.length > 0) logPkt("TX", u8[0], u8.length);
  }

  // ---- Costruttori pacchetti C->S ----
  function sendSeed() {
    const b = new Uint8Array(21);
    const dv = new DataView(b.buffer);
    b[0] = 0xEF;
    b[1] = 127; b[2] = 0; b[3] = 0; b[4] = 1;
    dv.setUint32(5, 7, false);
    dv.setUint32(9, 0, false);
    dv.setUint32(13, 118, false);
    dv.setUint32(17, 46, false);
    sendRaw(b);
  }

  function sendLoginRequest(user, pass) {
    const b = new Uint8Array(62);
    b[0] = 0x80;
    b.set(encAscii(user, 30), 1);
    b.set(encAscii(pass, 30), 31);
    b[61] = 0xFF;
    sendRaw(b);
  }

  function sendSelectServer(idx) {
    const b = new Uint8Array(3);
    const dv = new DataView(b.buffer);
    b[0] = 0xA0;
    dv.setUint16(1, idx, false);
    sendRaw(b);
  }

  function sendGameLogin(authKey, user, pass) {
    // 4-byte raw authKey seed
    const seed = new Uint8Array(4);
    new DataView(seed.buffer).setUint32(0, authKey >>> 0, false);
    sendRaw(seed);
    // 0x91 Game Server Login
    const b = new Uint8Array(65);
    const dv = new DataView(b.buffer);
    b[0] = 0x91;
    dv.setUint32(1, authKey >>> 0, false);
    b.set(encAscii(user, 30), 5);
    b.set(encAscii(pass, 30), 35);
    sendRaw(b);
  }

  function sendPlayCharacter(slot, name) {
    const b = new Uint8Array(73);
    const dv = new DataView(b.buffer);
    b[0] = 0x5D;
    dv.setUint32(1, 0xEDEDEDED, false);
    b.set(encAscii(name, 30), 5);
    dv.setUint32(65, slot >>> 0, false);
    b[69] = 127; b[70] = 0; b[71] = 0; b[72] = 1;
    S.player.name = name;
    sendRaw(b);
    addJournal(`Accesso al mondo con ${name}...`, "sys");
  }

  function sendCreateCharacter(name) {
    const b = new Uint8Array(106);
    const dv = new DataView(b.buffer);
    b[0] = 0xF8;
    dv.setUint32(1, 0xEDEDEDED, false);
    dv.setUint32(5, 0xFFFFFFFF, false);
    b[9] = 0xFF;
    b.set(encAscii(name, 30), 10);
    // flags / profession / gender (male human warrior)
    b[65] = 0; // gender 0 = male, race 0 = human
    b[66] = 60; // STR
    b[67] = 50; // DEX
    b[68] = 20; // INT
    b[69] = 25; b[70] = 50; // Swordsmanship 50
    b[71] = 27; b[72] = 50; // Tactics 50
    b[73] = 17; b[74] = 20; // Healing 20
    dv.setUint16(75, 0x0406, false); // skin hue
    dv.setUint16(77, 0x203B, false); // hair
    dv.setUint16(79, 0x044E, false); // hair hue
    dv.setUint16(85, 0, false);      // slot 0
    b[89] = 127; b[90] = 0; b[91] = 0; b[92] = 1;
    dv.setUint16(93, 0x002C, false); // shirt hue
    dv.setUint16(95, 0x01BB, false); // pants hue
    S.player.name = name;
    sendRaw(b);
    addJournal(`Creazione personaggio '${name}' inviata...`, "sys");
  }

  function sendWalk(dir, run = true) {
    const now = performance.now();
    if (now - S.lastMoveAt < (run ? 185 : 340)) return;
    if (S.pendingMoves.length >= 4) return;
    S.lastMoveAt = now;

    const seq = S.seq & 0xFF;
    S.seq = (S.seq + 1) & 0xFF;
    const b = new Uint8Array(7);
    b[0] = 0x02;
    b[1] = (dir & 0x07) | (run ? 0x80 : 0x00);
    b[2] = seq;
    sendRaw(b);

    const p = S.player;
    const sameDir = (p.dir & 0x07) === (dir & 0x07);
    const oldX = p.x, oldY = p.y, oldDir = p.dir;
    p.dir = dir & 0x07;
    if (sameDir) {
      const [dx, dy] = DIR_DELTAS[dir & 0x07];
      p.x += dx;
      p.y += dy;
      S.trail.push({ x: oldX, y: oldY, t: now });
      if (S.trail.length > 24) S.trail.shift();
    }
    S.pendingMoves.push({ seq, oldX, oldY, oldDir });
    updateHud();
  }

  function sendSpeech(text) {
    const clean = String(text || "").trim();
    if (!clean) return;
    // Pacchetto 0xAD Unicode Speech (null-terminated UTF-16BE)
    const utf16Len = (clean.length + 1) * 2;
    const total = 12 + utf16Len;
    const b = new Uint8Array(total);
    const dv = new DataView(b.buffer);
    b[0] = 0xAD;
    dv.setUint16(1, total, false);
    b[3] = 0x00; // Regular speech (also handles [commands!)
    dv.setUint16(4, 0x003B, false); // hue
    dv.setUint16(6, 0x0003, false); // font
    b.set(encAscii("ITA", 4), 8);
    for (let i = 0; i < clean.length; i++) {
      dv.setUint16(12 + i * 2, clean.charCodeAt(i), false);
    }
    sendRaw(b);
    addJournal(clean, "chat", S.player.name || "Tu");
  }

  // ---- Parser stream S->C ----
  function onWsMessage(ev) {
    let raw = new Uint8Array(ev.data);
    if (S.compressed) {
      raw = S.huff.decode(raw);
    }
    S.rxBuf = concatU8(S.rxBuf, raw);
    parseStream();
  }

  function parseStream() {
    let guard = 0;
    while (S.rxBuf.length > 0 && guard++ < 256) {
      const op = S.rxBuf[0];
      let len = FIXED_LEN[op];
      if (len === undefined) {
        // Pacchetto sconosciuto: svuota il resto del chunk corrente per restare sincronizzati
        logPkt("RX?", op, S.rxBuf.length);
        S.rxBuf = new Uint8Array(0);
        break;
      }
      if (len === 0) {
        if (S.rxBuf.length < 3) break;
        len = (S.rxBuf[1] << 8) | S.rxBuf[2];
        if (len < 3) { S.rxBuf = S.rxBuf.slice(1); continue; }
      }
      if (S.rxBuf.length < len) break;
      const pkt = S.rxBuf.slice(0, len);
      S.rxBuf = S.rxBuf.slice(len);
      logPkt("RX", op, len);
      handlePacket(op, pkt);
    }
  }

  function handlePacket(op, pkt) {
    const dv = new DataView(pkt.buffer, pkt.byteOffset, pkt.byteLength);
    switch (op) {
      case 0x82: { // Login Denied
        const code = pkt[1];
        const msg = LOGIN_DENIED[code] || `Errore login (${hex2(code)})`;
        addJournal(`Login negato: ${msg}`, "err");
        disconnect();
        break;
      }
      case 0xA8: { // Server List
        const count = dv.getUint16(4, false);
        S.servers = [];
        for (let i = 0; i < count; i++) {
          const off = 6 + i * 40;
          if (off + 40 > pkt.length) break;
          S.servers.push({
            index: dv.getUint16(off, false),
            name: readAscii(pkt, off + 2, 32),
            full: pkt[off + 34],
            tz: pkt[off + 35],
          });
        }
        addJournal(`Shard trovati: ${S.servers.map(s => s.name).join(", ")}`, "ok");
        renderServers();
        setUiPhase("servers");
        // Auto-selezione rapida se c'è un solo shard (uo-franchino)
        if (S.servers.length === 1) {
          addJournal(`Ingresso automatico su ${S.servers[0].name}...`, "sys");
          sendSelectServer(S.servers[0].index);
        }
        break;
      }
      case 0x8C: { // Connect to Game Server
        const authKey = dv.getUint32(7, false);
        S.authKey = authKey;
        addJournal(`Redirect al game server (authKey ${authKey.toString(16)})...`, "sys");
        reconnectToGameServer(authKey);
        break;
      }
      case 0xA9: { // Character List
        const charCount = pkt[3];
        S.chars = [];
        let off = 4;
        for (let i = 0; i < charCount; i++) {
          if (off + 60 > pkt.length) break;
          const name = readAscii(pkt, off, 30);
          if (name) S.chars.push({ slot: i, name });
          off += 60;
        }
        renderChars();
        setUiPhase("chars");
        addJournal(S.chars.length ? `Personaggi disponibili: ${S.chars.length}` : "Nessun personaggio: creane uno nuovo qui sotto!", "ok");
        break;
      }
      case 0x1B: { // Login Confirm
        const p = S.player;
        p.serial = dv.getUint32(1, false);
        p.body = dv.getUint16(9, false);
        p.x = dv.getUint16(11, false);
        p.y = dv.getUint16(13, false);
        p.z = dv.getInt8(16);
        p.dir = pkt[17] & 0x07;
        S.mobiles.clear();
        S.items.clear();
        S.pendingMoves = [];
        S.trail = [];
        addJournal(`Sei entrato nel mondo! Posizione (${p.x}, ${p.y}, ${p.z})`, "ok");
        setUiPhase("ingame");
        updateHud();
        break;
      }
      case 0x20: { // Draw Game Player
        const p = S.player;
        p.serial = dv.getUint32(1, false);
        p.body = dv.getUint16(5, false);
        p.x = dv.getUint16(11, false);
        p.y = dv.getUint16(13, false);
        p.dir = pkt[17] & 0x07;
        p.z = dv.getInt8(18);
        updateHud();
        break;
      }
      case 0x22: { // Move Ack
        const seq = pkt[1];
        S.pendingMoves = S.pendingMoves.filter((m) => m.seq !== seq);
        break;
      }
      case 0x21: { // Move Reject
        const seq = pkt[1];
        S.player.x = dv.getUint16(2, false);
        S.player.y = dv.getUint16(4, false);
        S.player.dir = pkt[6] & 0x07;
        S.player.z = dv.getInt8(7);
        S.pendingMoves = S.pendingMoves.filter((m) => m.seq !== seq);
        updateHud();
        break;
      }
      case 0x77: { // Update Player / Mobile
        const serial = dv.getUint32(1, false);
        const m = {
          serial,
          body: dv.getUint16(5, false),
          x: dv.getUint16(7, false),
          y: dv.getUint16(9, false),
          z: dv.getInt8(11),
          dir: pkt[12] & 0x07,
          hue: dv.getUint16(13, false),
        };
        if (serial === S.player.serial) {
          S.player.x = m.x; S.player.y = m.y; S.player.z = m.z; S.player.dir = m.dir;
          updateHud();
        } else {
          const prev = S.mobiles.get(serial) || {};
          S.mobiles.set(serial, { ...prev, ...m });
        }
        break;
      }
      case 0x78: { // Draw Object (Mobile)
        if (pkt.length < 19) break;
        const serial = dv.getUint32(3, false);
        const body = dv.getUint16(7, false);
        const x = dv.getUint16(9, false);
        const y = dv.getUint16(11, false);
        const z = dv.getInt8(13);
        const dir = pkt[14] & 0x07;
        const hue = dv.getUint16(15, false);
        if (serial !== S.player.serial) {
          S.mobiles.set(serial, { serial, body, x, y, z, dir, hue });
        }
        break;
      }
      case 0xF3: { // Object Info (SA/7.x)
        if (pkt.length < 22) break;
        const serial = dv.getUint32(4, false);
        const graphic = dv.getUint16(8, false);
        const amount = dv.getUint16(11, false);
        const x = dv.getUint16(15, false);
        const y = dv.getUint16(17, false);
        const z = dv.getInt8(19);
        S.items.set(serial, { serial, graphic, amount, x, y, z });
        break;
      }
      case 0x1D: { // Delete Object
        const serial = dv.getUint32(1, false);
        S.mobiles.delete(serial);
        S.items.delete(serial);
        break;
      }
      case 0xA1: // Health
        if (dv.getUint32(1, false) === S.player.serial) {
          S.player.maxHp = dv.getUint16(5, false);
          S.player.hp = dv.getUint16(7, false);
          updateHud();
        }
        break;
      case 0xA2: // Mana
        if (dv.getUint32(1, false) === S.player.serial) {
          S.player.maxMana = dv.getUint16(5, false);
          S.player.mana = dv.getUint16(7, false);
          updateHud();
        }
        break;
      case 0xA3: // Stamina
        if (dv.getUint32(1, false) === S.player.serial) {
          S.player.maxStam = dv.getUint16(5, false);
          S.player.stam = dv.getUint16(7, false);
          updateHud();
        }
        break;
      case 0x1C: { // ASCII Speech
        const name = readAscii(pkt, 14, 30);
        const text = readAscii(pkt, 44, pkt.length - 44);
        if (text) addJournal(text, "chat", name || "Sistema");
        break;
      }
      case 0xAE: { // Unicode Speech
        const name = readAscii(pkt, 18, 30);
        const text = readUtf16BE(dv, 48, pkt.length - 48);
        if (text) addJournal(text, "chat", name || "Sistema");
        break;
      }
      case 0x73: { // Ping
        sendRaw(pkt);
        break;
      }
      case 0x55: // Login Complete
        addJournal("Mondo pronto! Usa WASD / Frecce per muoverti.", "ok");
        break;
    }
  }

  function reconnectToGameServer(authKey) {
    if (S.ws) {
      S.ws.onclose = null;
      S.ws.onerror = null;
      S.ws.onmessage = null;
      try { S.ws.close(); } catch (_) {}
    }
    S.compressed = true;
    S.huff.reset();
    S.rxBuf = new Uint8Array(0);
    setUiPhase("game_login");

    const ws = new WebSocket(S.wsUrl);
    ws.binaryType = "arraybuffer";
    S.ws = ws;
    ws.onopen = () => {
      sendGameLogin(authKey, S.username, S.password);
    };
    ws.onmessage = onWsMessage;
    ws.onerror = () => addJournal("Errore WebSocket sul game server.", "err");
    ws.onclose = () => {
      if (S.phase !== "disconnected") {
        addJournal("Connessione al game server chiusa.", "err");
        setUiPhase("disconnected");
      }
    };
  }

  function connect() {
    const user = (el("uofUser")?.value || "").trim();
    const pass = el("uofPass")?.value || "";
    if (!user || !pass) {
      addJournal("Inserisci username e password del tuo account.", "err");
      return;
    }
    if (window._uofWsUrl) S.wsUrl = window._uofWsUrl;
    S.username = user;
    S.password = pass;
    S.compressed = false;
    S.rxBuf = new Uint8Array(0);
    S.huff.reset();
    setUiPhase("login");
    addJournal(`Connessione a ${S.wsUrl}...`, "sys");

    const ws = new WebSocket(S.wsUrl);
    ws.binaryType = "arraybuffer";
    S.ws = ws;
    ws.onopen = () => {
      sendSeed();
      sendLoginRequest(user, pass);
    };
    ws.onmessage = onWsMessage;
    ws.onerror = () => addJournal("Impossibile contattare il ponte WebSocket.", "err");
    ws.onclose = () => {
      if (S.phase === "login") {
        addJournal("Connessione chiusa durante il login.", "err");
        setUiPhase("disconnected");
      }
    };
  }

  function disconnect() {
    if (S.ws) {
      S.ws.onclose = null;
      try { S.ws.close(); } catch (_) {}
      S.ws = null;
    }
    if (S.rafId) { cancelAnimationFrame(S.rafId); S.rafId = 0; }
    S.compressed = false;
    S.rxBuf = new Uint8Array(0);
    setUiPhase("disconnected");
  }

  function renderServers() {
    const box = el("uofServerList");
    if (!box) return;
    box.innerHTML = "";
    for (const s of S.servers) {
      const btn = document.createElement("button");
      btn.className = "btn";
      btn.style.cssText = "background:linear-gradient(135deg,#e0b45c,#c48f2e);color:#14110b;font-weight:800;border-radius:12px;padding:10px 16px";
      btn.textContent = `⚔️ Entra in ${s.name}`;
      btn.onclick = () => sendSelectServer(s.index);
      box.appendChild(btn);
    }
  }

  function renderChars() {
    const box = el("uofCharList");
    if (!box) return;
    box.innerHTML = "";
    if (!S.chars.length) {
      box.innerHTML = '<div class="muted" style="font-size:12.5px">Nessun personaggio ancora su questo account. Creane uno qui sotto!</div>';
      return;
    }
    for (const c of S.chars) {
      const btn = document.createElement("button");
      btn.className = "btn";
      btn.style.cssText = "background:linear-gradient(135deg,#e0b45c,#c48f2e);color:#14110b;font-weight:800;border-radius:12px;padding:10px 16px";
      btn.textContent = `▶ Gioca come ${c.name}`;
      btn.onclick = () => sendPlayCharacter(c.slot, c.name);
      box.appendChild(btn);
    }
  }

  function updateHud() {
    const p = S.player;
    const set = (id, v) => { const n = el(id); if (n) n.textContent = v; };
    set("uofHudPos", `(${p.x}, ${p.y}, ${p.z}) · ${DIR_NAMES[p.dir] || "S"}`);
    set("uofHudVitals", `HP ${p.hp}/${p.maxHp} · MP ${p.mana}/${p.maxMana} · ST ${p.stam}/${p.maxStam}`);
    set("uofHudNear", `${S.mobiles.size} mob · ${S.items.size} ogg`);
  }

  // ---- Renderizzatore Canvas 2D Isometric-style ----
  function startCanvasLoop() {
    if (S.rafId) return;
    const tick = (now) => {
      S.pulse = now * 0.004;
      handleHeldKeys();
      drawWorld();
      S.rafId = requestAnimationFrame(tick);
    };
    S.rafId = requestAnimationFrame(tick);
  }

  function handleHeldKeys() {
    if (S.phase !== "ingame") return;
    const activeTag = document.activeElement?.tagName;
    if (activeTag === "INPUT" || activeTag === "TEXTAREA") return;
    let dx = 0, dy = 0;
    if (S.keysDown.has("ArrowUp") || S.keysDown.has("KeyW")) dy -= 1;
    if (S.keysDown.has("ArrowDown") || S.keysDown.has("KeyS")) dy += 1;
    if (S.keysDown.has("ArrowLeft") || S.keysDown.has("KeyA")) dx -= 1;
    if (S.keysDown.has("ArrowRight") || S.keysDown.has("KeyD")) dx += 1;
    if (dx === 0 && dy === 0) return;
    const dir = DIR_DELTAS.findIndex(([x, y]) => x === dx && y === dy);
    if (dir >= 0) sendWalk(dir, true);
  }

  function drawWorld() {
    const canvas = el("uofCanvas");
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth || 640;
    const h = canvas.clientHeight || 360;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);

    // Sfondo dark-fantasy Britannia
    const bg = ctx.createRadialGradient(w / 2, h / 2, 20, w / 2, h / 2, Math.max(w, h) * 0.7);
    bg.addColorStop(0, "#1c2220");
    bg.addColorStop(1, "#0b0d10");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    const tile = 28;
    const cx = w / 2;
    const cy = h / 2;
    const px = S.player.x;
    const py = S.player.y;
    const halfCols = Math.ceil(w / tile / 2) + 1;
    const halfRows = Math.ceil(h / tile / 2) + 1;

    // Griglia tile procedurale basata sulle coordinate reali del mondo
    for (let dy = -halfRows; dy <= halfRows; dy++) {
      for (let dx = -halfCols; dx <= halfCols; dx++) {
        const wx = px + dx;
        const wy = py + dy;
        const sx = cx + dx * tile;
        const sy = cy + dy * tile;
        const checker = ((wx + wy) & 1) === 0;
        const hash = Math.abs(Math.sin(wx * 12.9898 + wy * 78.233) * 43758.5453) % 1;
        ctx.fillStyle = checker ? "rgba(62, 86, 60, 0.24)" : "rgba(44, 62, 44, 0.20)";
        ctx.fillRect(sx - tile / 2, sy - tile / 2, tile, tile);
        if (hash > 0.90) {
          ctx.fillStyle = "rgba(180, 165, 110, 0.14)";
          ctx.fillRect(sx - 2, sy - 2, 4, 4);
        }
        if (S.showGrid) {
          ctx.strokeStyle = "rgba(255,255,255,0.045)";
          ctx.lineWidth = 1;
          ctx.strokeRect(sx - tile / 2, sy - tile / 2, tile, tile);
        }
      }
    }

    // Scia dei passi
    const now = performance.now();
    for (const tr of S.trail) {
      const age = (now - tr.t) / 4000;
      if (age >= 1) continue;
      const sx = cx + (tr.x - px) * tile;
      const sy = cy + (tr.y - py) * tile;
      ctx.fillStyle = `rgba(224,180,92,${(1 - age) * 0.28})`;
      ctx.beginPath();
      ctx.arc(sx, sy, 5, 0, Math.PI * 2);
      ctx.fill();
    }

    // Oggetti vicini (0xF3)
    for (const it of S.items.values()) {
      const sx = cx + (it.x - px) * tile;
      const sy = cy + (it.y - py) * tile;
      if (sx < -20 || sx > w + 20 || sy < -20 || sy > h + 20) continue;
      ctx.fillStyle = "rgba(250, 204, 21, 0.85)";
      ctx.fillRect(sx - 4, sy - 4, 8, 8);
      ctx.strokeStyle = "rgba(0,0,0,0.6)";
      ctx.strokeRect(sx - 4, sy - 4, 8, 8);
    }

    // Mobili / NPC vicini (0x78 / 0x77)
    for (const m of S.mobiles.values()) {
      const sx = cx + (m.x - px) * tile;
      const sy = cy + (m.y - py) * tile;
      if (sx < -30 || sx > w + 30 || sy < -30 || sy > h + 30) continue;
      ctx.fillStyle = "#38bdf8";
      ctx.beginPath();
      ctx.arc(sx, sy, 7.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "#082f49";
      ctx.lineWidth = 2;
      ctx.stroke();
    }

    // Player centrale con aura dorata
    const glow = 13 + Math.sin(S.pulse) * 2.5;
    ctx.fillStyle = "rgba(224, 180, 92, 0.22)";
    ctx.beginPath();
    ctx.arc(cx, cy, glow, 0, Math.PI * 2);
    ctx.fill();

    // Indicatore direzione
    const [ddx, ddy] = DIR_DELTAS[S.player.dir & 0x07] || [0, 1];
    ctx.strokeStyle = "#fef08a";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + ddx * 15, cy + ddy * 15);
    ctx.stroke();

    // Corpo player
    ctx.fillStyle = "#e0b45c";
    ctx.beginPath();
    ctx.arc(cx, cy, 8.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#1c1917";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Etichetta nome
    ctx.font = "700 11px system-ui, -apple-system, sans-serif";
    ctx.textAlign = "center";
    ctx.fillStyle = "#fef3c7";
    ctx.fillText(S.player.name || "Avventuriero", cx, cy - 16);

    ctx.restore();
  }

  window.addEventListener("keydown", (e) => {
    if (S.phase === "ingame" && ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.code)) {
      e.preventDefault();
    }
    S.keysDown.add(e.code);
  });
  window.addEventListener("keyup", (e) => S.keysDown.delete(e.code));

  // API pubblica usata dai pulsanti HTML
  window.UOClient = {
    connect,
    disconnect,
    walk: (dir) => sendWalk(dir, true),
    sendSpeech,
    createChar: () => {
      const name = (el("uofNewCharName")?.value || "").trim() || S.username || "Hero";
      sendCreateCharacter(name);
    },
    toggleGrid: () => { S.showGrid = !S.showGrid; },
    sendCommand: (cmd) => sendSpeech(cmd),
  };
})();
