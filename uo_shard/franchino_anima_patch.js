/* franchino_anima_patch.js - Login pulito UO Franchino + precompilazione Discord */
(function () {
  "use strict";

  const STYLE = `
    #lg-library,
    #lg-server-settings,
    .launcher-account-picker,
    #lg-account-settings {
      display: none !important;
    }
    #lg-shell.launcher-shell {
      grid-template-columns: minmax(0, 440px) !important;
      justify-content: center !important;
      align-items: center !important;
      max-width: 480px !important;
      margin: 0 auto !important;
      min-height: 100vh !important;
      padding: 16px !important;
    }
    .login-box {
      width: 100% !important;
      max-width: 440px !important;
      border-radius: 18px !important;
      border: 1px solid rgba(224, 180, 92, 0.35) !important;
      background: rgba(16, 15, 13, 0.94) !important;
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.6) !important;
      padding: 24px !important;
    }
    .login-title {
      color: #e0b45c !important;
      font-weight: 800 !important;
      letter-spacing: -0.02em !important;
    }
    #franchino-discord-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin: 6px 0 12px;
      padding: 5px 11px;
      border-radius: 99px;
      font-size: 12px;
      font-weight: 700;
      color: #c7d2fe;
      background: rgba(88, 101, 242, 0.18);
      border: 1px solid rgba(88, 101, 242, 0.45);
    }
    #franchino-server-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin: 6px 0 12px 6px;
      padding: 5px 11px;
      border-radius: 99px;
      font-size: 12px;
      font-weight: 700;
      color: #4ade80;
      background: rgba(74, 222, 128, 0.12);
      border: 1px solid rgba(74, 222, 128, 0.35);
    }
    /* Minimappa sempre ben visibile e con bordo dorato UO */
    #minimap {
      z-index: 25 !important;
      border: 1.5px solid rgba(224, 180, 92, 0.65) !important;
      box-shadow: 0 4px 18px rgba(0, 0, 0, 0.65) !important;
      border-radius: 10px !important;
    }
    #minilabel {
      z-index: 25 !important;
      color: #e0b45c !important;
      font-weight: 700 !important;
      text-shadow: 0 1px 4px rgba(0, 0, 0, 0.9) !important;
    }
    #franchino-remember-row {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 10px 0 4px;
      font-size: 12.5px;
      color: rgba(255, 255, 255, 0.85);
      cursor: pointer;
      user-select: none;
    }
    #franchino-remember-row input {
      width: 15px;
      height: 15px;
      accent-color: #e0b45c;
      cursor: pointer;
    }
  `;

  const REMEMBER_KEY = "franchino_uo_remember_v1";

  function loadRemembered() {
    try {
      const raw = localStorage.getItem(REMEMBER_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (_) {
      return null;
    }
  }

  function saveRemembered(user, pass) {
    try {
      localStorage.setItem(REMEMBER_KEY, JSON.stringify({ user, pass }));
    } catch (_) {}
  }

  function clearRemembered() {
    try {
      localStorage.removeItem(REMEMBER_KEY);
    } catch (_) {}
  }

  function disableGrayFar() {
    try {
      if (typeof settings === "object" && settings) {
        if (settings.grayFar !== false) {
          settings.grayFar = false;
          if (typeof saveSettings === "function") saveSettings();
          if (typeof rebuildTiles === "function") rebuildTiles();
          if (typeof rebuildStatics === "function") rebuildStatics();
        }
      }
    } catch (_) {}
  }

  function wireRememberCheckbox() {
    if (document.getElementById("franchino-remember-row")) return;
    const passInput = document.getElementById("lg-pass");
    const userInput = document.getElementById("lg-user");
    const hostLabel = passInput && passInput.closest("label");
    if (!passInput || !userInput || !hostLabel) return;

    const row = document.createElement("label");
    row.id = "franchino-remember-row";
    row.innerHTML = `<input type="checkbox" id="franchino-remember-cb"> <span>Ricorda utenza e password su questo browser</span>`;
    hostLabel.insertAdjacentElement("afterend", row);

    const cb = document.getElementById("franchino-remember-cb");
    const saved = loadRemembered();
    if (saved && saved.user) {
      cb.checked = true;
      setVal("lg-user", saved.user);
      if (saved.pass) setVal("lg-pass", saved.pass);
    }

    const syncIfChecked = () => {
      if (cb.checked) {
        saveRemembered(userInput.value.trim(), passInput.value);
      } else {
        clearRemembered();
      }
    };
    cb.addEventListener("change", syncIfChecked);
    userInput.addEventListener("input", () => { if (cb.checked) syncIfChecked(); });
    passInput.addEventListener("input", () => { if (cb.checked) syncIfChecked(); });

    const goBtn = document.getElementById("lg-go");
    if (goBtn) goBtn.addEventListener("click", syncIfChecked);
  }

  function injectStyle() {
    if (document.getElementById("franchino-anima-style")) return;
    const s = document.createElement("style");
    s.id = "franchino-anima-style";
    s.textContent = STYLE;
    document.head.appendChild(s);
  }

  function setVal(id, val) {
    const el = document.getElementById(id);
    if (!el) return;
    el.value = val;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function applyDefaults() {
    const title = document.querySelector(".login-title");
    if (title) title.textContent = "🏰 UO Franchino";
    setVal("lg-server-name", "uo-franchino");
    setVal("lg-host", "modernuo");
    setVal("lg-port", "2593");
    setVal("lg-shard", "0");

    // Rimuove eventuali testi di aiuto ridondanti
    const heading = document.querySelector(".launcher-account-heading");
    if (heading && !document.getElementById("franchino-badges")) {
      heading.textContent = "Accedi al gioco";
      const wrap = document.createElement("div");
      wrap.id = "franchino-badges";
      wrap.innerHTML = `<span id="franchino-server-pill">● uo-franchino:2593</span><span id="franchino-discord-pill" style="display:none"></span>`;
      heading.insertAdjacentElement("afterend", wrap);
    }
  }

  async function prefillDiscordUser() {
    try {
      const res = await fetch("/api/me", { credentials: "same-origin" });
      if (!res.ok) return;
      const data = await res.json();
      const user = data && (data.user || data);
      const rawName = (user && (user.username || user.global_name)) || "";
      if (!rawName) return;
      const pill = document.getElementById("franchino-discord-pill");
      if (pill) {
        pill.style.display = "inline-flex";
        pill.textContent = `Discord: ${user.global_name || rawName}`;
      }
      const userInput = document.getElementById("lg-user");
      if (userInput && !userInput.value.trim()) {
        // Mantiene un username compatibile UO (max 30 char ASCII)
        const clean = rawName.toLowerCase().replace(/[^a-z0-9_.-]/g, "").slice(0, 30);
        if (clean) setVal("lg-user", clean);
      }
      const passInput = document.getElementById("lg-pass");
      if (passInput && userInput && userInput.value.trim()) {
        passInput.focus();
      }
    } catch (_) {
      /* sessione Discord assente: lascia l'input vuoto */
    }
  }

  function boot() {
    injectStyle();
    applyDefaults();
    wireRememberCheckbox();
    disableGrayFar();
    const saved = loadRemembered();
    if (!saved || !saved.user) prefillDiscordUser();
    // Ri-applica server/porta e disattiva grigio se il launcher/opzioni ricaricano
    setTimeout(() => { applyDefaults(); wireRememberCheckbox(); disableGrayFar(); }, 350);
    setTimeout(() => { applyDefaults(); wireRememberCheckbox(); disableGrayFar(); }, 900);
    setTimeout(disableGrayFar, 2500);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
