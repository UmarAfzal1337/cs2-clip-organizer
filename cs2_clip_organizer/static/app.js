(() => {
  "use strict";

  const state = {
    config: null,
    status: null,
    scannedClips: [],
    proposals: [],
    activeJobId: null,
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function showToast(message, type = "success") {
    const el = $("toast");
    el.textContent = message;
    el.className = `toast ${type}`;
    clearTimeout(el._hideTimer);
    el._hideTimer = setTimeout(() => el.classList.add("hidden"), 5000);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatTimestamp(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function formatKillsClient(kills) {
    const n = Number(kills) || 0;
    if (n <= 0) return "";
    return n === 5 ? "Ace" : `${n}K`;
  }

  function buildPreviewLocal(meta, ext = ".mp4") {
    const tpl = (state.config && state.config.filename_template) || "{date}_{map}_{kills}_{weapon}_{clutch}";
    const clean = (v) => String(v || "").replace(/[<>:"/\\|?*]/g, "").replace(/\s+/g, "").trim();
    const map = clean(meta.map_name) || "UnknownMap";
    const mapVal = map.toLowerCase() === "unknown" ? "UnknownMap" : map;
    const mapTokens = {
      date: clean(meta.date),
      map: mapVal,
      kills: clean(formatKillsClient(meta.kills)),
      weapon: clean(meta.weapon),
      clutch: clean(meta.clutch),
      hs: meta.headshots > 0 ? `${meta.headshots}HS` : "",
      round: meta.round_num > 0 ? `R${meta.round_num}` : "",
    };
    let rendered = tpl.replace(/\{([a-zA-Z0-9_]+)\}/g, (_, k) => mapTokens[k.toLowerCase()] || "");
    rendered = rendered.replace(/[_\-\s]{2,}/g, "_").replace(/^[._\-\s]+|[._\-\s]+$/g, "");
    return `${rendered || "CS2Clip"}${ext}`;
  }

  // --- Theme Switcher ---
  const THEME_STORAGE_KEY = "cs2_organizer_theme";
  const VALID_THEMES = new Set(["tactical-gold", "fade-doppler", "ct-vs-t", "printstream"]);

  function applyTheme(themeId) {
    const chosen = VALID_THEMES.has(themeId) ? themeId : "tactical-gold";
    document.documentElement.setAttribute("data-theme", chosen);
    document.querySelectorAll(".theme-chip").forEach((chip) => {
      chip.classList.toggle("active", chip.dataset.themeChoice === chosen);
    });
    try {
      localStorage.setItem(THEME_STORAGE_KEY, chosen);
    } catch {
      // ignore storage restrictions
    }
  }

  document.querySelectorAll(".theme-chip").forEach((chip) => {
    chip.addEventListener("click", () => applyTheme(chip.dataset.themeChoice));
  });

  try {
    applyTheme(localStorage.getItem(THEME_STORAGE_KEY) || "tactical-gold");
  } catch {
    applyTheme("tactical-gold");
  }

  // --- Tabs ---
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "history") loadHistory();
    });
  });

  // --- Live Status Polling ---
  async function loadStatus() {
    try {
      const data = await api("/api/status");
      state.status = data;
      renderStatus(data);
    } catch (err) {
      console.error("Status poll error:", err);
    }
  }

  function renderStatus(data) {
    const gsi = data.gsi || {};
    const watcher = data.watcher || {};
    const caps = data.capabilities || {};

    // Populate datalists once
    if (data.constants && !$("cs2-maps-list").children.length) {
      $("cs2-maps-list").innerHTML = data.constants.maps
        .map((m) => `<option value="${escapeHtml(m)}"></option>`)
        .join("");
      $("cs2-weapons-list").innerHTML = data.constants.weapons
        .map((w) => `<option value="${escapeHtml(w)}"></option>`)
        .join("");
    }

    // Header pill
    const pill = $("gsi-pill");
    const pillText = $("gsi-pill-text");
    if (gsi.connected) {
      pill.className = "status-pill connected";
      pillText.textContent = `CS2 Live • ${gsi.map || "In Game"}`;
    } else {
      pill.className = "status-pill standby";
      pillText.textContent = "Waiting for CS2 GSI";
    }

    // KPIs
    $("live-map").textContent = gsi.map && gsi.map !== "Unknown" ? gsi.map : "—";
    $("live-phase").textContent = gsi.round_phase ? `Phase: ${gsi.round_phase}` : "No active match";
    $("live-score").textContent = `${gsi.score_ct ?? 0} — ${gsi.score_t ?? 0}`;
    $("live-round").textContent = `Round ${gsi.round ?? 0}`;
    $("live-weapon").textContent = gsi.active_weapon || "—";
    $("live-player").textContent = `Player: ${gsi.player_name || "—"}${gsi.player_team ? ` (${gsi.player_team})` : ""}`;
    $("live-kills-count").textContent = String(gsi.buffered_kills_count ?? 0);

    // Recent Kills Table
    const killsTbody = $("live-kills-tbody");
    const kills = gsi.recent_kills || [];
    if (!kills.length) {
      killsTbody.innerHTML =
        '<tr><td colspan="5" class="empty-muted">No kills captured yet. Launch CS2 or click "Simulate 4K Clutch".</td></tr>';
    } else {
      killsTbody.innerHTML = kills
        .map((k) => {
          const flags = [];
          if (k.headshot) flags.push('<span class="badge crimson">HS</span>');
          if (k.alive_teammates === 1 && k.alive_enemies >= 1) {
            flags.push(`<span class="badge gold">1v${k.alive_enemies}</span>`);
          }
          return `<tr>
            <td class="mono">${formatTimestamp(k.timestamp)}</td>
            <td><strong>${escapeHtml(k.map_name)}</strong></td>
            <td>R${k.round_num}</td>
            <td>${escapeHtml(k.weapon || "—")}</td>
            <td>${flags.join(" ") || '<span class="badge muted">Kill</span>'}</td>
          </tr>`;
        })
        .join("");
    }

    // Watched Folders
    const badge = $("watcher-badge");
    badge.textContent = watcher.running ? "Watching Active" : "Watcher Idle";
    badge.className = watcher.running ? "badge emerald" : "badge muted";

    const folderList = $("watched-folders-list");
    const folders = watcher.folders || [];
    if (!folders.length) {
      folderList.innerHTML = '<div class="empty-muted">No enabled watch folders. Add one in Settings.</div>';
    } else {
      folderList.innerHTML = folders
        .map((f) => {
          const modeLabel =
            f.mode === "move" ? "CUT / MOVE" : f.mode === "copy" ? "COPY" : "RENAME";
          const statusBadge =
            f.status === "watching"
              ? '<span class="badge emerald">Watching</span>'
              : '<span class="badge gold">Folder Missing</span>';
          const destHtml =
            f.output_dir && f.mode !== "rename"
              ? `<div class="dest-path">→ ${escapeHtml(f.output_dir)}</div>`
              : "";
          return `<div class="folder-status-item">
            <div>
              <div><strong>${escapeHtml(f.name)}</strong> <span class="badge muted">${modeLabel}</span></div>
              <div class="path">${escapeHtml(f.path)}</div>
              ${destHtml}
            </div>
            ${statusBadge}
          </div>`;
        })
        .join("");
    }

    // Watcher activity log
    const eventsEl = $("watcher-events");
    const evs = watcher.recent_events || [];
    if (!evs.length) {
      eventsEl.innerHTML = '<div class="empty-muted">Waiting for new clips…</div>';
    } else {
      eventsEl.innerHTML = [...evs]
        .reverse()
        .map(
          (e) =>
            `<div class="log-line ${escapeHtml(e.level)}"><span class="t">[${escapeHtml(e.time)}]</span><span>${escapeHtml(e.message)}</span></div>`
        )
        .join("");
    }

    // Engine capability badges in Batch tab
    const capBadges = [];
    if (caps.gemini_configured && caps.gemini_sdk) {
      capBadges.push('<span class="badge emerald">Gemini Vision Ready</span>');
    } else {
      capBadges.push('<span class="badge gold">Gemini Key Not Set (Offline Fallback Active)</span>');
    }
    capBadges.push(
      caps.opencv
        ? '<span class="badge">OpenCV Ready</span>'
        : '<span class="badge crimson">OpenCV Missing</span>'
    );
    $("engine-capability-badges").innerHTML = capBadges.join("");

    // Detected CS2 cfg dir info
    const dirs = caps.detected_cs2_cfg_dirs || [];
    $("detected-cfg-info").textContent = dirs.length
      ? `Detected CS2 cfg folder: ${dirs[0]}`
      : "CS2 folder not auto-detected on this machine. Click Download .cfg and place it in Counter-Strike Global Offensive/game/csgo/cfg/.";
  }

  // --- Config & Settings ---
  async function loadConfig() {
    const cfg = await api("/api/config");
    state.config = cfg;
    populateSettingsUI(cfg);
    populateBatchPresets(cfg);
  }

  function populateBatchPresets(cfg) {
    const sel = $("batch-preset-select");
    const folders = cfg.watch_folders || [];
    sel.innerHTML =
      '<option value="">— Pick a saved folder —</option>' +
      folders
        .map((f, idx) => {
          const modeTag =
            f.mode === "move" ? "Cut / Move" : f.mode === "copy" ? "Copy" : "Rename";
          const label = f.name.toLowerCase().includes(modeTag.toLowerCase())
            ? f.name
            : `${f.name} (${modeTag})`;
          return `<option value="${idx}">${escapeHtml(label)}</option>`;
        })
        .join("");

    if (folders.length && !$("batch-folder-path").value) {
      applyPresetToBatch(folders[0]);
      sel.value = "0";
    }
  }

  function applyPresetToBatch(f) {
    if (!f) return;
    $("batch-folder-path").value = f.path || "";
    $("batch-mode").value = f.mode || "rename";
    $("batch-output-dir").value = f.output_dir || "";
    $("batch-group-map").checked = Boolean(f.group_by_map);
    $("batch-recursive").checked = f.preset === "medal";
  }

  $("batch-preset-select").addEventListener("change", (e) => {
    const idx = e.target.value;
    if (idx !== "" && state.config?.watch_folders?.[idx]) {
      applyPresetToBatch(state.config.watch_folders[idx]);
    }
  });

  function populateSettingsUI(cfg) {
    $("cfg-template").value = cfg.filename_template || "{date}_{map}_{kills}_{weapon}_{clutch}";
    $("cfg-player-name").value = cfg.player_name || "";
    $("cfg-lookback").value = cfg.default_clip_lookback_seconds || 45;
    $("cfg-auto-live").checked = Boolean(cfg.auto_process_live_clips);
    $("cfg-fallback-ai").checked = Boolean(cfg.fallback_to_video_analyzer_on_live_miss);
    $("cfg-gemini-key").value = cfg.gemini_api_key || "";
    const modelSel = $("cfg-gemini-model");
    const chosenModel = cfg.gemini_model || "gemini-helium";
    if (!Array.from(modelSel.options).some((o) => o.value === chosenModel)) {
      const opt = document.createElement("option");
      opt.value = chosenModel;
      opt.textContent = chosenModel;
      modelSel.appendChild(opt);
    }
    modelSel.value = chosenModel;
    $("live-output-dir").value = cfg.live_output_dir || "";
    $("live-output-mode").value = cfg.live_output_mode === "copy" ? "copy" : "move";
    $("live-group-map").checked = Boolean(cfg.live_group_by_map);
    updateTemplatePreview();
    renderFolderEditors(cfg.watch_folders || []);
  }

  $("btn-browse-live-out").addEventListener("click", () =>
    browseFolderIntoInput($("live-output-dir"), "Select Custom Destination Folder for Live Clips")
  );
  $("btn-browse-live-new-src").addEventListener("click", () =>
    browseFolderIntoInput($("live-new-src"), "Select Source Folder to Watch for Live Clips")
  );
  $("btn-browse-live-new-out").addEventListener("click", () =>
    browseFolderIntoInput($("live-new-out"), "Select Output Folder for This Watch Rule")
  );

  async function saveLiveOutputLocation(clear = false) {
    if (!state.config) return;
    const outDir = clear ? "" : $("live-output-dir").value.trim();
    const updated = {
      ...state.config,
      live_output_dir: outDir,
      live_output_mode: $("live-output-mode").value,
      live_group_by_map: $("live-group-map").checked,
    };
    try {
      const saved = await api("/api/config", { method: "PUT", body: JSON.stringify(updated) });
      state.config = saved;
      populateSettingsUI(saved);
      await loadStatus();
      showToast(
        outDir
          ? `Live clips will now be saved to: ${outDir}`
          : "Cleared custom live output folder — using per-folder rules.",
        "success"
      );
    } catch (err) {
      showToast(`Failed saving live folder: ${err.message}`, "error");
    }
  }

  $("btn-save-live-out").addEventListener("click", () => saveLiveOutputLocation(false));
  $("btn-clear-live-out").addEventListener("click", () => saveLiveOutputLocation(true));

  $("btn-toggle-live-custom").addEventListener("click", () => {
    $("live-add-folder-form").classList.toggle("hidden");
  });
  $("btn-cancel-live-custom").addEventListener("click", () => {
    $("live-add-folder-form").classList.add("hidden");
  });

  $("btn-submit-live-custom").addEventListener("click", async () => {
    if (!state.config) return;
    const srcPath = $("live-new-src").value.trim();
    if (!srcPath) {
      showToast("Please choose a Watch Source Folder first.", "error");
      return;
    }
    const newFolder = {
      id: `custom-${Date.now().toString(36)}`,
      name: $("live-new-name").value.trim() || "Custom Live Clips",
      path: srcPath,
      preset: "custom",
      mode: $("live-new-mode").value,
      output_dir: $("live-new-out").value.trim(),
      group_by_map: $("live-new-group-map").checked,
      enabled: true,
    };
    const updated = {
      ...state.config,
      watch_folders: [...(state.config.watch_folders || []), newFolder],
    };
    try {
      const saved = await api("/api/config", { method: "PUT", body: JSON.stringify(updated) });
      state.config = saved;
      populateSettingsUI(saved);
      populateBatchPresets(saved);
      await loadStatus();
      $("live-new-name").value = "";
      $("live-new-src").value = "";
      $("live-new-out").value = "";
      $("live-new-group-map").checked = false;
      $("live-add-folder-form").classList.add("hidden");
      showToast(`Added "${newFolder.name}" and reloaded live watcher!`, "success");
    } catch (err) {
      showToast(`Failed adding live folder: ${err.message}`, "error");
    }
  });

  $("btn-fetch-models").addEventListener("click", async () => {
    const key = $("cfg-gemini-key").value.trim();
    if (!key) {
      showToast("Enter your Gemini API key first, then click Fetch Models.", "error");
      return;
    }
    try {
      const res = await api("/api/gemini/models", {
        method: "POST",
        body: JSON.stringify({ api_key: key }),
      });
      const sel = $("cfg-gemini-model");
      const current = sel.value;
      const available = res.available || [];
      if (!available.length) {
        showToast("No compatible Gemini models returned for this API key.", "error");
        return;
      }
      const recLabels = Object.fromEntries((res.recommended || []).map((r) => [r.id, r.label]));
      // Keep recommended models that exist in available at the top, followed by any others
      const ordered = [
        ...(res.recommended || []).map((r) => r.id).filter((id) => available.includes(id)),
        ...available.filter((id) => !recLabels[id]),
      ];
      sel.innerHTML = ordered
        .map((id) => `<option value="${escapeHtml(id)}">${escapeHtml(recLabels[id] || id)}</option>`)
        .join("");
      if (ordered.includes(current)) {
        sel.value = current;
      }
      showToast(`Loaded ${ordered.length} live Gemini model(s) from your API key.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  function updateTemplatePreview() {
    const tpl = $("cfg-template").value;
    const prevCfg = state.config ? { ...state.config, filename_template: tpl } : { filename_template: tpl };
    const oldCfg = state.config;
    state.config = prevCfg;
    $("template-preview").textContent = buildPreviewLocal({
      date: "2026-12-25",
      map_name: "Mirage",
      kills: 4,
      headshots: 3,
      weapon: "AK47",
      clutch: "1v2Clutch",
      round_num: 14,
    });
    state.config = oldCfg;
  }

  $("cfg-template").addEventListener("input", updateTemplatePreview);

  document.querySelectorAll(".token-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const inp = $("cfg-template");
      const token = chip.dataset.token;
      inp.value = inp.value ? `${inp.value}_${token}` : token;
      updateTemplatePreview();
    });
  });

  $("btn-toggle-key").addEventListener("click", () => {
    const inp = $("cfg-gemini-key");
    const isPwd = inp.type === "password";
    inp.type = isPwd ? "text" : "password";
    $("btn-toggle-key").textContent = isPwd ? "Hide" : "Show";
  });

  async function browseFolderIntoInput(inputEl, title) {
    try {
      const res = await api("/api/system/browse-folder", {
        method: "POST",
        body: JSON.stringify({
          initial_dir: inputEl.value.trim(),
          title: title || "Select Folder",
        }),
      });
      if (res.path) {
        inputEl.value = res.path;
        inputEl.dispatchEvent(new Event("input", { bubbles: true }));
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  $("btn-browse-batch-src").addEventListener("click", () =>
    browseFolderIntoInput($("batch-folder-path"), "Select CS2 Clips Folder")
  );
  $("btn-browse-batch-out").addEventListener("click", () =>
    browseFolderIntoInput($("batch-output-dir"), "Select Organized Output Folder")
  );

  function renderFolderEditors(folders) {
    const container = $("settings-folders-container");
    container.innerHTML = "";
    folders.forEach((f, idx) => {
      const card = document.createElement("div");
      card.className = "folder-editor-card";
      card.dataset.index = idx;
      card.innerHTML = `
        <div class="folder-editor-top">
          <label class="checkbox-inline">
            <input type="checkbox" class="fe-enabled" ${f.enabled ? "checked" : ""} />
            <strong>${escapeHtml(f.name || "Clip Folder")}</strong>
          </label>
          <button type="button" class="btn btn-danger btn-sm fe-remove">Remove</button>
        </div>
        <div class="form-grid">
          <div class="field span-2">
            <label>Label</label>
            <input type="text" class="fe-name" value="${escapeHtml(f.name)}" />
          </div>
          <div class="field span-2">
            <label>Recorder Preset</label>
            <select class="fe-preset">
              <option value="nvidia" ${f.preset === "nvidia" ? "selected" : ""}>NVIDIA Instant Replay</option>
              <option value="medal" ${f.preset === "medal" ? "selected" : ""}>Medal TV</option>
              <option value="custom" ${f.preset === "custom" ? "selected" : ""}>Custom</option>
            </select>
          </div>
          <div class="field span-2">
            <label>Action Mode</label>
            <select class="fe-mode">
              <option value="move" ${f.mode === "move" ? "selected" : ""}>Cut / Move to output folder (No Duplicates)</option>
              <option value="rename" ${f.mode === "rename" ? "selected" : ""}>Rename in place (Same Folder)</option>
              <option value="copy" ${f.mode === "copy" ? "selected" : ""}>Copy to output folder (Keep Original)</option>
            </select>
          </div>
          <div class="field span-3">
            <label>Source Clips Folder</label>
            <div class="input-with-btn">
              <input type="text" class="fe-path" value="${escapeHtml(f.path)}" />
              <button type="button" class="btn btn-secondary btn-sm fe-browse-src">Browse…</button>
            </div>
          </div>
          <div class="field span-3">
            <label>Output Folder (for Copy / Move)</label>
            <div class="input-with-btn">
              <input type="text" class="fe-output" value="${escapeHtml(f.output_dir || "")}" placeholder="Leave blank for Rename in place" />
              <button type="button" class="btn btn-secondary btn-sm fe-browse-out">Browse…</button>
            </div>
          </div>
        </div>
        <div style="margin-top: 10px;">
          <label class="checkbox-inline">
            <input type="checkbox" class="fe-group-map" ${f.group_by_map ? "checked" : ""} />
            Organize into Map subfolders (e.g. Mirage/, Inferno/)
          </label>
        </div>
      `;
      card.querySelector(".fe-remove").addEventListener("click", () => {
        card.remove();
      });
      card.querySelector(".fe-browse-src").addEventListener("click", () =>
        browseFolderIntoInput(card.querySelector(".fe-path"), "Select Source Clips Folder")
      );
      card.querySelector(".fe-browse-out").addEventListener("click", () =>
        browseFolderIntoInput(card.querySelector(".fe-output"), "Select Organized Output Folder")
      );
      container.appendChild(card);
    });
  }

  $("btn-detect-folders").addEventListener("click", async () => {
    try {
      const detected = await api("/api/system/detect-folders");
      const current = collectFoldersFromUI();
      const foundMessages = [];

      if (detected.nvidia && detected.nvidia.path) {
        const nv = current.find((f) => f.preset === "nvidia");
        if (nv) {
          nv.path = detected.nvidia.path;
        } else {
          current.push({
            id: `nvidia-${Date.now().toString(36)}`,
            name: "NVIDIA Instant Replay",
            preset: "nvidia",
            mode: "rename",
            path: detected.nvidia.path,
            output_dir: "",
            group_by_map: false,
            enabled: true,
          });
        }
        foundMessages.push(`NVIDIA: ${detected.nvidia.path}`);
      }

      if (detected.medal && detected.medal.path) {
        const md = current.find((f) => f.preset === "medal");
        if (md) {
          md.path = detected.medal.path;
        } else {
          current.push({
            id: `medal-${Date.now().toString(36)}`,
            name: "Medal TV Clips",
            preset: "medal",
            mode: "move",
            path: detected.medal.path,
            output_dir: "",
            group_by_map: true,
            enabled: true,
          });
        }
        foundMessages.push(`Medal: ${detected.medal.path}`);
      }

      if (foundMessages.length) {
        renderFolderEditors(current);
        showToast(`Auto-detected — ${foundMessages.join(" | ")}. Click "Save All Settings" to apply.`, "success");
      } else {
        showToast("Could not auto-detect NVIDIA or Medal folders on this PC. Use the Browse… button to select them.", "error");
      }
    } catch (err) {
      showToast(`Auto-detect failed: ${err.message}`, "error");
    }
  });

  $("btn-add-folder").addEventListener("click", () => {
    const current = collectFoldersFromUI();
    current.push({
      id: `folder-${Date.now().toString(36)}`,
      name: "New Clips Folder",
      path: "",
      preset: "custom",
      mode: "rename",
      output_dir: "",
      group_by_map: false,
      enabled: true,
    });
    renderFolderEditors(current);
  });

  function collectFoldersFromUI() {
    const cards = document.querySelectorAll(".folder-editor-card");
    const result = [];
    cards.forEach((card, idx) => {
      const existingId = state.config?.watch_folders?.[idx]?.id || `folder-${idx}-${Date.now().toString(36)}`;
      result.push({
        id: existingId,
        name: card.querySelector(".fe-name").value.trim() || "Clips Folder",
        preset: card.querySelector(".fe-preset").value,
        mode: card.querySelector(".fe-mode").value,
        path: card.querySelector(".fe-path").value.trim(),
        output_dir: card.querySelector(".fe-output").value.trim(),
        group_by_map: card.querySelector(".fe-group-map").checked,
        enabled: card.querySelector(".fe-enabled").checked,
      });
    });
    return result;
  }

  $("btn-save-settings").addEventListener("click", async () => {
    try {
      const updated = {
        ...state.config,
        filename_template: $("cfg-template").value.trim() || "{date}_{map}_{kills}_{weapon}_{clutch}",
        player_name: $("cfg-player-name").value.trim(),
        default_clip_lookback_seconds: Number($("cfg-lookback").value) || 45,
        auto_process_live_clips: $("cfg-auto-live").checked,
        fallback_to_video_analyzer_on_live_miss: $("cfg-fallback-ai").checked,
        gemini_api_key: $("cfg-gemini-key").value.trim(),
        gemini_model: $("cfg-gemini-model").value,
        watch_folders: collectFoldersFromUI(),
      };
      const saved = await api("/api/config", { method: "PUT", body: JSON.stringify(updated) });
      state.config = saved;
      populateBatchPresets(saved);
      await loadStatus();
      showToast("Settings saved and folder watchers reloaded.", "success");
    } catch (err) {
      showToast(`Failed saving settings: ${err.message}`, "error");
    }
  });

  // --- GSI Simulate & Auto-Install ---
  $("btn-simulate-gsi").addEventListener("click", async () => {
    try {
      const res = await api("/api/gsi/simulate", {
        method: "POST",
        body: JSON.stringify({ map_name: "de_mirage", kills: 4, weapon: "weapon_ak47", clutch_1v: 2 }),
      });
      await loadStatus();
      showToast(`Simulated live 4K 1v2 Clutch! Next clip would be named: ${res.preview_filename}`, "success");
    } catch (err) {
      showToast(`Simulation failed: ${err.message}`, "error");
    }
  });

  async function installGsiCfg() {
    try {
      const res = await api("/api/gsi/install-cfg", { method: "POST", body: JSON.stringify({}) });
      showToast(`Installed CS2 GSI config at: ${res.installed_path}`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }
  $("btn-install-cfg-top").addEventListener("click", installGsiCfg);
  $("btn-install-cfg").addEventListener("click", installGsiCfg);

  // --- Batch Backlog Workflow ---
  $("btn-scan-folder").addEventListener("click", async () => {
    const folderPath = $("batch-folder-path").value.trim();
    if (!folderPath) {
      showToast("Please enter a folder path first.", "error");
      return;
    }
    try {
      const res = await api("/api/batch/scan", {
        method: "POST",
        body: JSON.stringify({
          folder_path: folderPath,
          recursive: $("batch-recursive").checked,
          skip_organized: $("batch-skip-organized").checked,
        }),
      });
      state.scannedClips = res.clips || [];
      state.proposals = state.scannedClips.map((c) => ({
        source_path: c.path,
        original_filename: c.filename,
        duration_sec: c.duration_sec,
        selected: true,
        metadata: {
          map_name: "Unknown",
          kills: 0,
          headshots: 0,
          weapon: "",
          weapons: [],
          date: c.recorded_date,
          clutch: "",
          source: "manual",
          confidence: 0,
          notes: "Scanned — click Analyze Clips to auto-detect",
        },
        proposed_filename: c.filename,
      }));
      $("btn-analyze-clips").disabled = state.scannedClips.length === 0;
      $("batch-table-title").textContent = `Scanned Clips (${state.scannedClips.length})`;
      renderBatchTable();
      const skippedMsg = res.skipped_organized_count
        ? ` (skipped ${res.skipped_organized_count} already organized)`
        : "";
      showToast(`Found ${state.scannedClips.length} video clip(s)${skippedMsg}. Click "2. Analyze Clips".`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  function setAnalysisRunningUI(running) {
    $("btn-analyze-clips").disabled = running || state.scannedClips.length === 0;
    $("btn-scan-folder").disabled = running;
    const stopBtn = $("btn-stop-analysis");
    if (running) {
      stopBtn.classList.remove("hidden");
      stopBtn.disabled = false;
      stopBtn.textContent = "Stop Analysis";
    } else {
      stopBtn.classList.add("hidden");
      stopBtn.disabled = false;
      stopBtn.textContent = "Stop Analysis";
    }
  }

  $("btn-analyze-clips").addEventListener("click", async () => {
    if (!state.scannedClips.length) return;
    try {
      setAnalysisRunningUI(true);
      $("batch-progress-wrap").classList.remove("hidden");
      $("batch-progress-bar").style.width = "3%";
      $("batch-progress-label").textContent = "Starting parallel analysis…";
      $("batch-progress-pct").textContent = "0%";

      const job = await api("/api/batch/analyze", {
        method: "POST",
        body: JSON.stringify({
          file_paths: state.scannedClips.map((c) => c.path),
          engine: $("batch-engine").value,
          speed_preset: $("batch-speed").value,
          concurrency: Number($("batch-concurrency").value) || 4,
          use_cache: $("batch-use-cache").checked,
          mode: $("batch-mode").value,
          output_dir: $("batch-output-dir").value.trim(),
          group_by_map: $("batch-group-map").checked,
        }),
      });
      state.activeJobId = job.job_id;
      pollBatchJob(job.job_id);
    } catch (err) {
      setAnalysisRunningUI(false);
      showToast(err.message, "error");
    }
  });

  $("btn-stop-analysis").addEventListener("click", async () => {
    if (!state.activeJobId) return;
    const stopBtn = $("btn-stop-analysis");
    stopBtn.disabled = true;
    stopBtn.textContent = "Stopping…";
    try {
      await api(`/api/batch/jobs/${state.activeJobId}/cancel`, { method: "POST" });
      showToast("Stopping analysis… already analyzed clips will be kept below.", "success");
    } catch (err) {
      stopBtn.disabled = false;
      stopBtn.textContent = "Stop Analysis";
      showToast(`Failed to stop job: ${err.message}`, "error");
    }
  });

  async function pollBatchJob(jobId) {
    try {
      const job = await api(`/api/batch/jobs/${jobId}`);
      const pct = job.total ? Math.round((job.completed / job.total) * 100) : 100;
      $("batch-progress-bar").style.width = `${pct}%`;
      $("batch-progress-pct").textContent = `${pct}%`;

      const cacheNote = job.cache_hits ? ` • ${job.cache_hits} cached` : "";
      const workerNote = job.concurrency > 1 ? ` • ${job.concurrency} workers` : "";

      if (job.status === "completed") {
        $("batch-progress-label").textContent = `Analyzed ${job.completed}/${job.total} clips${cacheNote} — review and click Apply Selected`;
      } else if (job.status === "cancelled") {
        $("batch-progress-label").textContent = `Stopped at ${job.completed}/${job.total} clips${cacheNote} — completed clips kept below`;
      } else {
        $("batch-progress-label").textContent = `Analyzing (${job.completed}/${job.total}${workerNote}${cacheNote}): ${job.current_file || ""}`;
      }

      if (job.proposals && job.proposals.length) {
        state.proposals = job.proposals;
        renderBatchTable();
      }

      if (job.status === "completed" || job.status === "cancelled" || job.status === "failed") {
        state.activeJobId = null;
        setAnalysisRunningUI(false);
        $("batch-table-title").textContent = `Dry-Run Preview (${state.proposals.length} clips)`;
        if (job.status === "cancelled") {
          showToast(`Analysis stopped. Kept ${job.completed} analyzed clip(s) in the preview table.`, "success");
        } else if (job.status === "failed") {
          showToast(`Analysis failed: ${job.error || "Unknown error"}`, "error");
        } else {
          showToast(`Analysis complete (${job.completed} clips${cacheNote})! Review and click Apply Selected.`, "success");
        }
      } else {
        setTimeout(() => pollBatchJob(jobId), 600);
      }
    } catch (err) {
      state.activeJobId = null;
      setAnalysisRunningUI(false);
      showToast(`Polling error: ${err.message}`, "error");
    }
  }

  function renderBatchTable() {
    const tbody = $("batch-tbody");
    if (!state.proposals.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="empty-muted">No clips loaded.</td></tr>';
      updateApplyCount();
      return;
    }

    tbody.innerHTML = state.proposals
      .map((p, idx) => {
        const m = p.metadata;
        const ext = p.original_filename.includes(".")
          ? `.${p.original_filename.split(".").pop().toLowerCase()}`
          : ".mp4";
        const preview = buildPreviewLocal(m, ext);
        const srcBadge =
          m.source === "gemini"
            ? '<span class="badge emerald">Gemini AI</span>'
            : m.source === "offline"
            ? '<span class="badge gold">Offline CV</span>'
            : '<span class="badge muted">Pending</span>';

        return `<tr data-idx="${idx}">
          <td><input type="checkbox" class="bp-select" ${p.selected ? "checked" : ""} /></td>
          <td>
            <div class="mono">${escapeHtml(p.original_filename)}</div>
            <div class="hint">${p.duration_sec ? `${p.duration_sec}s` : ""}${m.notes ? ` • ${escapeHtml(m.notes)}` : ""}</div>
          </td>
          <td><input type="text" list="cs2-maps-list" class="bp-map" value="${escapeHtml(m.map_name)}" /></td>
          <td><input type="number" min="0" max="10" class="bp-kills" value="${Number(m.kills) || 0}" /></td>
          <td><input type="text" list="cs2-weapons-list" class="bp-weapon" value="${escapeHtml(m.weapon || "")}" placeholder="AK47" /></td>
          <td>
            <select class="bp-clutch">
              <option value="" ${!m.clutch ? "selected" : ""}>None</option>
              <option value="1v1Clutch" ${m.clutch === "1v1Clutch" ? "selected" : ""}>1v1 Clutch</option>
              <option value="1v2Clutch" ${m.clutch === "1v2Clutch" ? "selected" : ""}>1v2 Clutch</option>
              <option value="1v3Clutch" ${m.clutch === "1v3Clutch" ? "selected" : ""}>1v3 Clutch</option>
              <option value="1v4Clutch" ${m.clutch === "1v4Clutch" ? "selected" : ""}>1v4 Clutch</option>
              <option value="1v5Clutch" ${m.clutch === "1v5Clutch" ? "selected" : ""}>1v5 Clutch</option>
              <option value="Clutch" ${m.clutch === "Clutch" ? "selected" : ""}>Clutch</option>
            </select>
          </td>
          <td><input type="text" class="bp-date" value="${escapeHtml(m.date || "")}" /></td>
          <td>${srcBadge}</td>
          <td class="proposed-name bp-preview">${escapeHtml(preview)}</td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll("tr").forEach((tr) => {
      const idx = Number(tr.dataset.idx);
      const syncRow = () => {
        const p = state.proposals[idx];
        p.selected = tr.querySelector(".bp-select").checked;
        p.metadata.map_name = tr.querySelector(".bp-map").value.trim() || "Unknown";
        p.metadata.kills = Number(tr.querySelector(".bp-kills").value) || 0;
        p.metadata.weapon = tr.querySelector(".bp-weapon").value.trim();
        p.metadata.clutch = tr.querySelector(".bp-clutch").value;
        p.metadata.date = tr.querySelector(".bp-date").value.trim();
        const ext = p.original_filename.includes(".")
          ? `.${p.original_filename.split(".").pop().toLowerCase()}`
          : ".mp4";
        tr.querySelector(".bp-preview").textContent = buildPreviewLocal(p.metadata, ext);
        updateApplyCount();
      };
      tr.querySelectorAll("input, select").forEach((el) => el.addEventListener("input", syncRow));
      tr.querySelectorAll("input, select").forEach((el) => el.addEventListener("change", syncRow));
    });

    $("btn-select-all").disabled = false;
    $("btn-deselect-all").disabled = false;
    updateApplyCount();
  }

  function updateApplyCount() {
    const count = state.proposals.filter((p) => p.selected).length;
    const btn = $("btn-apply-batch");
    btn.textContent = `3. Apply Selected (${count})`;
    btn.disabled = count === 0;
  }

  $("btn-select-all").addEventListener("click", () => {
    state.proposals.forEach((p) => (p.selected = true));
    renderBatchTable();
  });

  $("btn-deselect-all").addEventListener("click", () => {
    state.proposals.forEach((p) => (p.selected = false));
    renderBatchTable();
  });

  $("btn-apply-batch").addEventListener("click", async () => {
    const selected = state.proposals.filter((p) => p.selected);
    if (!selected.length) return;

    const btn = $("btn-apply-batch");
    const mode = $("batch-mode").value;
    const outputDir = $("batch-output-dir").value.trim();
    const groupByMap = $("batch-group-map").checked;
    const verb = mode === "copy" ? "Copying" : mode === "move" ? "Moving" : "Renaming";

    btn.disabled = true;
    $("apply-progress-wrap").classList.remove("hidden");
    $("apply-progress-bar").style.width = "3%";
    $("apply-progress-pct").textContent = "0%";
    $("apply-progress-label").textContent = `${verb} 0/${selected.length} clips…`;

    try {
      const job = await api("/api/batch/apply-async", {
        method: "POST",
        body: JSON.stringify({
          items: selected.map((p) => ({
            source_path: p.source_path,
            metadata: p.metadata,
            mode,
            output_dir: outputDir,
            group_by_map: groupByMap,
            folder_name: "Batch Organizer",
          })),
        }),
      });
      pollApplyJob(job.job_id);
    } catch (err) {
      updateApplyCount();
      showToast(`Apply failed: ${err.message}`, "error");
    }
  });

  async function pollApplyJob(jobId) {
    try {
      const job = await api(`/api/batch/apply-jobs/${jobId}`);
      const pct = job.total ? Math.round((job.completed / job.total) * 100) : 100;
      const verb = job.mode === "copy" ? "Copied" : job.mode === "move" ? "Moved" : "Renamed";
      const errNote = job.failed_count ? ` • ${job.failed_count} failed` : "";

      $("apply-progress-bar").style.width = `${pct}%`;
      $("apply-progress-pct").textContent = `${pct}%`;

      if (job.status === "completed") {
        $("apply-progress-label").textContent = `${verb} ${job.applied_count}/${job.total} clip(s) transferred${errNote}`;
        const appliedSet = new Set(job.applied_source_paths || []);
        state.proposals = state.proposals.filter((p) => !appliedSet.has(p.source_path));
        renderBatchTable();
        loadHistory();
        showToast(
          `${verb} ${job.applied_count}/${job.total} clip(s) successfully!${errNote}`,
          job.failed_count ? "error" : "success"
        );
      } else {
        const cur = job.current_file ? ` — ${job.current_file}` : "";
        $("apply-progress-label").textContent = `${verb} ${job.completed}/${job.total} clips${errNote}${cur}`;
        setTimeout(() => pollApplyJob(jobId), 350);
      }
    } catch (err) {
      updateApplyCount();
      showToast(`Transfer progress error: ${err.message}`, "error");
    }
  }

  // --- History & Undo ---
  async function loadHistory() {
    try {
      const res = await api("/api/history");
      const entries = res.entries || [];
      const tbody = $("history-tbody");
      if (!entries.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="empty-muted">No operations recorded yet.</td></tr>';
        return;
      }
      tbody.innerHTML = entries
        .map((e) => {
          const srcName = e.source_path.split(/[\\/]/).pop();
          const dstName = e.dest_path.split(/[\\/]/).pop();
          const m = e.metadata || {};
          const tags = [
            m.map_name && m.map_name !== "Unknown" ? `<span class="badge">${escapeHtml(m.map_name)}</span>` : "",
            m.kills ? `<span class="badge gold">${escapeHtml(formatKillsClient(m.kills))}</span>` : "",
            m.weapon ? `<span class="badge muted">${escapeHtml(m.weapon)}</span>` : "",
            m.clutch ? `<span class="badge crimson">${escapeHtml(m.clutch)}</span>` : "",
          ].filter(Boolean);

          const undoBtn = e.undone
            ? '<span class="badge muted">Undone</span>'
            : `<button class="btn btn-secondary btn-sm btn-undo" data-id="${escapeHtml(e.id)}">Undo</button>`;

          return `<tr>
            <td class="mono">${escapeHtml(e.timestamp)}</td>
            <td><span class="badge ${e.mode === "copy" ? "emerald" : "muted"}">${escapeHtml(e.mode.toUpperCase())}</span></td>
            <td>
              <div class="mono" style="color:var(--muted)">${escapeHtml(srcName)}</div>
              <div class="proposed-name">→ ${escapeHtml(dstName)}</div>
            </td>
            <td><div class="inline-badges">${tags.join("")}</div></td>
            <td><span class="badge muted">${escapeHtml((m.source || "manual").toUpperCase())}</span></td>
            <td>${undoBtn}</td>
          </tr>`;
        })
        .join("");

      tbody.querySelectorAll(".btn-undo").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/history/${btn.dataset.id}/undo`, { method: "POST" });
            showToast("Operation undone successfully.", "success");
            loadHistory();
          } catch (err) {
            showToast(`Undo failed: ${err.message}`, "error");
          }
        });
      });
    } catch (err) {
      console.error("History load error:", err);
    }
  }

  $("btn-refresh-history").addEventListener("click", loadHistory);

  // --- Bootstrap ---
  async function init() {
    await loadConfig();
    await loadStatus();
    await loadHistory();
    state.pollTimer = setInterval(loadStatus, 2500);
  }

  init();
})();
