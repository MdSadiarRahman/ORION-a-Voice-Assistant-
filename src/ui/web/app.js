/* ═════════════════════════════════════════════════════════════════════
   VOICEMATE AI — app.js  |  Deep Space Neural Command Engine
   Audio Synthesizer · Orbital Visualizer · Bridge Dispatcher
═════════════════════════════════════════════════════════════════════ */

'use strict';

// ── Application State ────────────────────────────────────────────────
const STATE = {
  serviceRunning: false,
  muted: false,
  voiceActive: false,
  autoScroll: true,
  currentTab: 0,
  agentState: 'idle', // 'idle' | 'listening' | 'thinking' | 'speaking' | 'offline'
  splashDismissed: false
};

let allLogs = [];

// ── Web Audio API Context (Optional Sci-Fi UI Feedback) ──────────────
let audioCtx = null;
function getAudioContext() {
  if (!audioCtx) {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) audioCtx = new AudioCtx();
    } catch (_) {}
  }
  if (audioCtx && audioCtx.state === 'suspended') {
    audioCtx.resume();
  }
  return audioCtx;
}

/**
 * Futuristic multi-tone chord played on launch (only when user clicks)
 */
function playSciFiLaunchChime() {
  if (STATE.muted) return;
  const ctx = getAudioContext();
  if (!ctx) return;

  try {
    const now = ctx.currentTime;
    const freqs = [329.63, 493.88, 659.25, 987.77]; // E4, B4, E5, B5 crystal chord

    freqs.forEach((f, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();

      osc.type = i % 2 === 0 ? 'sine' : 'triangle';
      osc.frequency.setValueAtTime(f, now);
      osc.frequency.exponentialRampToValueAtTime(f * 1.5, now + 0.8 + i * 0.1);

      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.04 / (i + 1), now + 0.08);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 1.2 + i * 0.15);

      osc.connect(gain);
      gain.connect(ctx.destination);

      osc.start(now + i * 0.05);
      osc.stop(now + 1.4 + i * 0.15);
    });
  } catch (_) {}
}

/**
 * Subtle UI feedback tick for button clicks
 */
function playUiTick(pitch = 880) {
  if (STATE.muted) return;
  const ctx = getAudioContext();
  if (!ctx) return;

  try {
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = 'sine';
    osc.frequency.setValueAtTime(pitch, now);
    osc.frequency.exponentialRampToValueAtTime(pitch * 1.2, now + 0.04);

    gain.gain.setValueAtTime(0.025, now);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.05);

    osc.connect(gain);
    gain.connect(ctx.destination);

    osc.start(now);
    osc.stop(now + 0.05);
  } catch (_) {}
}

// ── Launch Splash Logic ──────────────────────────────────────────────
function dismissSplash(triggeredByUser = false) {
  if (STATE.splashDismissed) return;
  STATE.splashDismissed = true;

  if (triggeredByUser) {
    playSciFiLaunchChime();
  }

  const splash = document.getElementById('splash');
  if (splash) {
    splash.classList.add('dismissed');
    setTimeout(() => {
      try { splash.remove(); } catch (_) {}
    }, 700);
  }
}

function onSplashClick() {
  dismissSplash(true);
}

// ── DOM Initialization ──────────────────────────────────────────────
window.addEventListener('DOMContentLoaded', () => {
  // Animate splash progress bar smoothly to 100% over 2.4s
  const bar = document.getElementById('splashBar');
  if (bar) {
    let p = 0;
    const interval = setInterval(() => {
      p += 4;
      bar.style.width = Math.min(p, 100) + '%';
      if (p >= 100) {
        clearInterval(interval);
      }
    }, 90);
  }

  // Auto-dismiss after 2.5 seconds if not clicked
  setTimeout(() => {
    dismissSplash(false);
  }, 2500);

  // Initialize Canvas Orbital Visualizer
  initVisualizer();

  // Initialize Pill Glider (and keep synced after webfonts load / resize)
  updatePillGlider(0);
  window.addEventListener('resize', () => updatePillGlider(STATE.currentTab));
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => updatePillGlider(STATE.currentTab));
  }
  const pillTrack = document.querySelector('.pill-track');
  if (pillTrack && typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => updatePillGlider(STATE.currentTab)).observe(pillTrack);
  }

  // Initialize Responsive Button Glow & Floating Hover Popover System
  initInteractiveHoverSystem();

  // Escape closes active modal or popover cleanly
  window.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      closeSettings();
      closeTaskModal(null);
      hidePopover();
    }
  });

  // Telemetry Poll Loop
  startTelemetryPoll();

  // Initial welcome logs
  appendLog('INFO', 'VoiceMate AI Neural Core Initialized (Aethermind Engine)');
  appendLog('SUCCESS', 'pywebview Desktop Web-Shell সংযুক্ত হয়েছে');
});

// ── Tab Switching & Glider Navigation ────────────────────────────────
function switchTab(idx) {
  STATE.currentTab = idx;
  playUiTick(600 + idx * 120);

  // Update tabs
  for (let i = 0; i < 3; i++) {
    const btn = document.getElementById(`pill-${i}`);
    const panel = document.getElementById(`tab-${i}`);
    if (btn) {
      btn.classList.toggle('active', i === idx);
      btn.setAttribute('aria-selected', i === idx ? 'true' : 'false');
    }
    if (panel) {
      panel.classList.toggle('active', i === idx);
    }
  }

  updatePillGlider(idx);
}

function updatePillGlider(idx) {
  const glider = document.getElementById('pillGlider');
  const targetBtn = document.getElementById(`pill-${idx}`);
  if (!glider || !targetBtn) return;

  const left = targetBtn.offsetLeft;
  const width = targetBtn.offsetWidth;

  glider.style.transform = `translateX(${left - 4}px)`;
  glider.style.width = `${width}px`;
}

// ── HUD Controls ────────────────────────────────────────────────────
async function toggleService() {
  playUiTick();
  try {
    const result = await safeApi('toggle_service');
    if (result && result.is_running !== undefined) {
      setServiceState(result.is_running);
    }
  } catch (e) {
    appendLog('ERROR', 'Service toggle ব্যর্থ: ' + e);
  }
}

function setServiceState(running, quiet = false) {
  const changed = STATE.serviceRunning !== running;
  STATE.serviceRunning = running;
  const toggle = document.getElementById('svcToggle');
  if (toggle) {
    toggle.classList.toggle('active', running);
  }
  if (!changed) return;
  if (running) {
    setStatus('online', 'ONLINE');
    if (!quiet) appendLog('INFO', 'ভয়েস সার্ভিস সক্রিয় করা হয়েছে');
  } else {
    setStatus('offline', 'OFFLINE');
    if (!quiet) appendLog('WARN', 'ভয়েস সার্ভিস সাময়িক স্থগিত');
  }
}

function toggleMute() {
  STATE.muted = !STATE.muted;
  const icon = document.getElementById('muteIcon');
  if (icon) {
    icon.textContent = STATE.muted ? '🔇' : '🔊';
  }
  if (!STATE.muted) playUiTick(1000);
  appendLog('INFO', `অডিও ফিডব্যাক: ${STATE.muted ? 'নিঃশব্দ (Muted)' : 'সক্রিয় (Unmuted)'}`);
}

async function openSettings() {
  playUiTick();
  const modal = document.getElementById('settingsModal');
  if (!modal) return;
  try {
    const cfg = await safeApi('get_settings');
    if (cfg) {
      const provEl = document.getElementById('cfgProvider');
      const langEl = document.getElementById('cfgLang');
      const noiseEl = document.getElementById('cfgNoiseMode');
      const biEl = document.getElementById('cfgBilingualAuto');
      const hintEl = document.getElementById('cfgKeyHint');
      const keyEl = document.getElementById('cfgApiKey');
      if (provEl) provEl.value = cfg.provider || 'auto';
      if (langEl) langEl.value = cfg.language || 'bn-BD';
      if (noiseEl) noiseEl.value = cfg.noise_mode || 'auto';
      if (biEl) biEl.checked = cfg.bilingual_auto !== undefined ? Boolean(cfg.bilingual_auto) : true;
      if (keyEl) keyEl.value = '';
      if (hintEl) {
        hintEl.textContent = cfg.has_api_key
          ? `Current Key: ${cfg.api_key_masked} (active)`
          : 'No Gemini API Key configured yet';
      }
    }
  } catch (e) {
    appendLog('WARN', 'Settings load fallback: ' + e);
  }
  modal.classList.remove('hidden');
}

function closeSettings() {
  const modal = document.getElementById('settingsModal');
  if (modal) modal.classList.add('hidden');
}

async function saveSettings() {
  playUiTick(950);
  const provider = document.getElementById('cfgProvider')?.value || 'auto';
  const api_key = document.getElementById('cfgApiKey')?.value || '';
  const language = document.getElementById('cfgLang')?.value || 'bn-BD';
  const noise_mode = document.getElementById('cfgNoiseMode')?.value || 'auto';
  const bilingual_auto = Boolean(document.getElementById('cfgBilingualAuto')?.checked);
  try {
    const res = await safeApi('save_settings', { provider, api_key, language, noise_mode, bilingual_auto });
    if (res && res.status === 'ok') {
      appendLog('SUCCESS', `সেটিংস সংরক্ষণ হয়েছে (Engine: ${provider}, Lang: ${language}, Noise: ${noise_mode})`);
      appendChat('SYSTEM', `সেটিংস আপডেট হয়েছে: Provider=${provider}, Language=${language}, NoiseShield=${noise_mode}`, 'system');
      closeSettings();
    } else {
      appendLog('ERROR', 'Settings save error: ' + (res?.message || 'unknown'));
    }
  } catch (e) {
    appendLog('ERROR', 'Settings save failed: ' + e);
  }
}

async function recalibrateMic() {
  playUiTick(840);
  try {
    const res = await safeApi('recalibrate_microphone');
    if (res && res.status === 'ok') {
      appendLog('INFO', `মাইক্রোফোন নয়েজ ফ্লোর নতুন করে ক্যালিব্রেট হচ্ছে (RMS Floor: ${res.noise_floor_rms ?? 'auto'})`);
      appendChat('SYSTEM', 'মাইক্রোফোন নয়েজ ফ্লোর ক্যালিব্রেশন চালু হয়েছে — ১ সেকেন্ড চুপ থাকলে পরিবেশের শব্দের মাপ নেওয়া হবে।', 'system');
    } else {
      appendLog('WARN', 'Mic recalibrate notice: ' + (res?.message || 'unavailable'));
    }
  } catch (e) {
    appendLog('ERROR', 'Mic recalibrate failed: ' + e);
  }
}

// ── Status Dot & Label Helper ───────────────────────────────────────
function setStatus(cls, label) {
  const pill = document.getElementById('statusPill');
  const text = document.getElementById('statusText');
  if (!pill || !text) return;

  pill.className = `status-pill ${cls}`;
  text.textContent = label;
}

// ── Voice Mode Toggle ───────────────────────────────────────────────
async function toggleVoice() {
  playUiTick(750);
  try {
    const res = await safeApi('toggle_voice');
    STATE.voiceActive = (res && res.is_listening !== undefined) ? Boolean(res.is_listening) : !STATE.voiceActive;
    const btn = document.getElementById('micBtn');
    if (btn) {
      btn.classList.toggle('active', STATE.voiceActive);
    }
  } catch (e) {
    appendLog('ERROR', 'Voice mode পরিবর্তন ব্যর্থ: ' + e);
  }
}

// ── Send Command ────────────────────────────────────────────────────
async function sendCommand() {
  const input = document.getElementById('cmdInput');
  if (!input) return;

  const text = input.value.trim();
  if (!text) return;

  input.value = '';
  appendChat('আপনি', text, 'user');
  playUiTick(900);

  try {
    await safeApi('send_command', text);
  } catch (e) {
    appendChat('SYSTEM', 'ব্যাকএন্ড কমান্ড পৌঁছায়নি: ' + e, 'system');
  }
}

// ── Quick Action Chip ───────────────────────────────────────────────
async function quickAction(prompt) {
  playUiTick(800);
  appendChat('আপনি', prompt, 'user');
  try {
    await safeApi('trigger_quick_action', prompt);
  } catch (e) {
    appendChat('SYSTEM', 'Quick Action ব্যর্থ: ' + e, 'system');
  }
}

// ── Responsive Hover Popover & Dynamic Pointer Glow ─────────────────
let popHideTimer = null;

function showPopoverFor(el) {
  const pop = document.getElementById('vmPopover');
  if (!pop || !el) return;

  const title = el.dataset.popTitle || '';
  const desc = el.dataset.popDesc || '';
  const hint = el.dataset.popHint || '';
  if (!title && !desc) return;

  if (popHideTimer) {
    clearTimeout(popHideTimer);
    popHideTimer = null;
  }

  const titleEl = document.getElementById('vmPopTitle');
  const descEl = document.getElementById('vmPopDesc');
  const hintEl = document.getElementById('vmPopHint');
  if (titleEl) {
    titleEl.textContent = title || 'VoiceMate Control';
    titleEl.style.display = title ? 'flex' : 'none';
  }
  if (descEl) {
    descEl.textContent = desc;
    descEl.style.display = desc ? 'block' : 'none';
  }
  if (hintEl) {
    hintEl.textContent = hint;
    hintEl.style.display = hint ? 'inline-block' : 'none';
  }

  pop.classList.remove('hidden');
  pop.setAttribute('aria-hidden', 'false');

  // Measure then smartly clamp inside viewport
  const rect = el.getBoundingClientRect();
  const popW = pop.offsetWidth || 240;
  const popH = pop.offsetHeight || 72;
  const gap = 10;

  let top = el.dataset.popPos === 'bottom'
    ? rect.bottom + gap
    : rect.top - popH - gap;

  if (top < 10) {
    top = rect.bottom + gap;
  } else if (top + popH > window.innerHeight - 10) {
    top = Math.max(10, rect.top - popH - gap);
  }

  let left = rect.left + (rect.width - popW) / 2;
  left = Math.max(12, Math.min(left, window.innerWidth - popW - 12));

  pop.style.top = `${Math.round(top)}px`;
  pop.style.left = `${Math.round(left)}px`;

  requestAnimationFrame(() => pop.classList.add('visible'));
}

function hidePopover() {
  const pop = document.getElementById('vmPopover');
  if (!pop) return;
  pop.classList.remove('visible');
  pop.setAttribute('aria-hidden', 'true');
  if (popHideTimer) clearTimeout(popHideTimer);
  popHideTimer = setTimeout(() => {
    pop.classList.add('hidden');
  }, 160);
}

function initInteractiveHoverSystem() {
  const targets = document.querySelectorAll('[data-pop-title], [title], .glow-target');
  targets.forEach((el) => {
    // Upgrade legacy title attributes cleanly so native tooltip never overlaps
    if (el.hasAttribute('title') && !el.dataset.popTitle) {
      el.dataset.popTitle = el.getAttribute('title');
      el.removeAttribute('title');
    }

    if (el.dataset.hoverBound) return;
    el.dataset.hoverBound = '1';

    el.addEventListener('pointermove', (e) => {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        const mx = ((e.clientX - r.left) / r.width) * 100;
        const my = ((e.clientY - r.top) / r.height) * 100;
        el.style.setProperty('--mx', `${mx.toFixed(1)}%`);
        el.style.setProperty('--my', `${my.toFixed(1)}%`);
      }
    });

    el.addEventListener('mouseenter', () => {
      if (el.dataset.popTitle || el.dataset.popDesc) showPopoverFor(el);
    });
    el.addEventListener('mouseleave', hidePopover);
    el.addEventListener('focusin', () => {
      if (el.dataset.popTitle || el.dataset.popDesc) showPopoverFor(el);
    });
    el.addEventListener('focusout', hidePopover);
    el.addEventListener('click', hidePopover);
  });
}

// ── Themed Toolkit Input Modal (replaces native window.prompt) ──────
let pendingTaskResolver = null;

function openTaskModal(title, promptLabel, hintText = '') {
  return new Promise((resolve) => {
    const modal = document.getElementById('taskModal');
    const titleEl = document.getElementById('taskModalTitle');
    const labelEl = document.getElementById('taskModalLabel');
    const inputEl = document.getElementById('taskModalInput');
    const hintEl = document.getElementById('taskModalHint');

    if (!modal || !inputEl) {
      resolve(window.prompt(promptLabel || 'টাস্ক লিখুন:', ''));
      return;
    }

    pendingTaskResolver = resolve;
    if (titleEl) titleEl.textContent = title || '⚡ Run AI Workflow';
    if (labelEl) labelEl.textContent = promptLabel || 'কমান্ড বা তথ্য লিখুন:';
    if (hintEl) hintEl.textContent = hintText || '';
    inputEl.value = '';
    modal.classList.remove('hidden');
    setTimeout(() => inputEl.focus(), 40);
  });
}

function submitTaskModal() {
  playUiTick(920);
  const inputEl = document.getElementById('taskModalInput');
  const val = inputEl ? inputEl.value : '';
  closeTaskModal(val);
}

function closeTaskModal(resultValue) {
  const modal = document.getElementById('taskModal');
  if (modal) modal.classList.add('hidden');
  if (pendingTaskResolver) {
    const resolve = pendingTaskResolver;
    pendingTaskResolver = null;
    resolve(resultValue);
  }
}

// ── Toolkit Action Trigger ──────────────────────────────────────────
const AGENT_BADGE_MAP = {
  youtube_workflow: 'badge-browser',
  google_workflow: 'badge-browser',
  browser_agent: 'badge-browser',
  web_automation: 'badge-browser',
  assignment_solver: 'badge-doc',
  docling_converter: 'badge-doc',
  doc_reader: 'badge-doc',
  document_qa: 'badge-doc',
  whatsapp_workflow: 'badge-msg',
  telegram_workflow: 'badge-msg',
  web_research: 'badge-research',
  product_price: 'badge-research',
  file_search: 'badge-research'
};

async function runToolkit(agentName, promptTitle, hintText = '') {
  playUiTick(650);
  hidePopover();
  const param = await openTaskModal('⚡ VoiceMate Workflow Launch', promptTitle || 'টাস্ক লিখুন:', hintText);
  if (param === null) return;

  const badgeId = AGENT_BADGE_MAP[agentName];
  const badgeEl = badgeId ? document.getElementById(badgeId) : null;
  if (badgeEl) {
    badgeEl.className = 'mc-badge active font-mono';
    badgeEl.textContent = 'ACTIVE';
  }

  appendLog('AGENT', `টুলকিট সক্রিয়: [${agentName}] — "${param || 'auto-launch'}"`);
  switchTab(0); // View agent feedback in Tab 0

  try {
    await safeApi('run_toolkit_action', agentName, param);
  } catch (e) {
    appendLog('ERROR', `টুলকিট চালনায় ত্রুটি: ${e}`);
  } finally {
    setTimeout(() => {
      if (badgeEl) {
        badgeEl.className = 'mc-badge ready font-mono';
        badgeEl.textContent = 'READY';
      }
    }, 4500);
  }
}

// ── Telemetry Polling ───────────────────────────────────────────────
function startTelemetryPoll() {
  async function poll() {
    try {
      const data = await safeApi('get_telemetry');
      if (data) updateTelemetry(data);
    } catch (_) {}
    setTimeout(poll, 15000); // 15 sec periodic poll
  }
  setTimeout(poll, 1500);
}

// ── Python Bridge Push Callbacks (invoked via evaluate_js) ───────────
window.onAgentStateChange = function(state) {
  const isRunning = state.is_running !== undefined ? state.is_running : true;
  STATE.serviceRunning = isRunning;

  let st = state.state || (isRunning ? 'idle' : 'offline');
  if (!isRunning) st = 'offline';
  STATE.agentState = st;

  const map = {
    idle:      ['online', 'ONLINE'],
    listening: ['listening', 'LISTENING'],
    thinking:  ['thinking', 'THINKING'],
    speaking:  ['speaking', 'SPEAKING'],
    offline:   ['offline', 'OFFLINE']
  };

  const [cls, lbl] = map[st] || (isRunning ? ['online', 'ONLINE'] : ['offline', 'OFFLINE']);
  setStatus(cls, lbl);

  const badge = document.getElementById('vizBadge');
  if (badge) badge.textContent = lbl;

  updateOrbState(st);

  STATE.voiceActive = (st === 'listening');
  const micBtn = document.getElementById('micBtn');
  if (micBtn) micBtn.classList.toggle('active', STATE.voiceActive);

  if (state.message && state.emit_chat !== false) {
    appendChat('VoiceMate AI', state.message, 'agent');
  }
};

window.appendChat = appendChat;
window.appendLog = appendLog;

window.updateTelemetry = function(data) {
  if (data.battery !== undefined && data.battery !== null) {
    const pct = document.getElementById('batPct');
    if (pct) pct.textContent = data.battery + '%';

    const charge = document.getElementById('batCharge');
    if (charge) charge.style.display = data.charging ? 'inline' : 'none';
  }

  if (data.engine) {
    const engName = document.getElementById('engineName');
    if (engName) engName.textContent = data.engine;
  }

  if (data.is_running !== undefined) {
    setServiceState(data.is_running, true);
  }
  if (data.is_listening !== undefined) {
    STATE.voiceActive = Boolean(data.is_listening);
    const micBtn = document.getElementById('micBtn');
    if (micBtn) micBtn.classList.toggle('active', STATE.voiceActive);
  }
};

function updateTelemetry(d) {
  window.updateTelemetry(d);
}

// ── Chat Stream Render Helper ───────────────────────────────────────
let _lastUserBubble = { text: '', ts: 0 };

function appendChat(sender, text, type) {
  const stream = document.getElementById('chatStream');
  if (!stream) return;

  if (type === 'user') {
    const nowMs = Date.now();
    const cleanTxt = String(text || '').trim();
    if (_lastUserBubble.text === cleanTxt && (nowMs - _lastUserBubble.ts) < 1800) {
      return;
    }
    _lastUserBubble = { text: cleanTxt, ts: nowMs };
  }

  const welcome = document.getElementById('chatWelcome');
  if (welcome) welcome.remove();

  const bubble = document.createElement('div');
  bubble.className = `chat-bubble ${type || 'agent'}`;

  const avatar = document.createElement('div');
  avatar.className = 'bubble-avatar';
  avatar.textContent = type === 'user' ? '👤' : (type === 'system' ? '⚙' : '◈');

  const body = document.createElement('div');
  body.className = 'bubble-body font-bengali';
  body.textContent = text;

  const time = document.createElement('div');
  time.className = 'bubble-time font-mono';
  time.textContent = new Date().toLocaleTimeString('bn-BD', { hour: '2-digit', minute: '2-digit' });

  if (type === 'system') {
    body.className = 'bubble-body font-mono text-xs text-emerald-400 bg-emerald-950/20 border border-emerald-500/30';
    bubble.appendChild(body);
  } else {
    body.appendChild(time);
    bubble.appendChild(avatar);
    bubble.appendChild(body);
  }

  stream.appendChild(bubble);
  while (stream.children.length > 80) {
    stream.firstElementChild.remove();
  }
  stream.scrollTop = stream.scrollHeight;
}

// ── Cyber Telemetry Console Log Helper ──────────────────────────────
function appendLog(tag, msg) {
  const ts = new Date().toLocaleTimeString('en-GB', { hour12: false });
  allLogs.push({ ts, tag, msg });
  if (allLogs.length > 250) {
    allLogs.shift();
  }

  const consoleBox = document.getElementById('teleConsole');
  if (!consoleBox) return;

  const searchInput = document.getElementById('teleSearch');
  const filter = searchInput ? searchInput.value.toLowerCase() : '';

  const line = buildLogLine(ts, tag, msg);
  if (filter && !msg.toLowerCase().includes(filter) && !tag.toLowerCase().includes(filter)) {
    line.classList.add('hidden');
  }

  consoleBox.appendChild(line);
  while (consoleBox.children.length > 200) {
    consoleBox.firstElementChild.remove();
  }
  if (STATE.autoScroll) {
    consoleBox.scrollTop = consoleBox.scrollHeight;
  }
}

function buildLogLine(ts, tag, msg) {
  const line = document.createElement('div');
  line.className = 'log-line';
  line.dataset.msg = msg.toLowerCase();
  line.dataset.tag = tag.toLowerCase();

  const tagMap = {
    INFO: 'info',
    AGENT: 'agent',
    SUCCESS: 'success',
    WARN: 'warn',
    ERROR: 'error'
  };
  const tagCls = tagMap[tag.toUpperCase()] || 'info';

  line.innerHTML = `
    <span class="log-ts">${ts}</span>
    <span class="log-tag ${tagCls}">[${tag.toUpperCase()}]</span>
    <span class="log-msg">${escapeHtml(msg)}</span>
  `;
  return line;
}

function escapeHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function filterLogs() {
  const searchInput = document.getElementById('teleSearch');
  const q = searchInput ? searchInput.value.toLowerCase() : '';

  document.querySelectorAll('.log-line').forEach(line => {
    const match = !q || line.dataset.msg.includes(q) || line.dataset.tag.includes(q);
    line.classList.toggle('hidden', !match);
  });
}

function clearLogs() {
  playUiTick();
  const consoleBox = document.getElementById('teleConsole');
  if (consoleBox) consoleBox.innerHTML = '';
  allLogs = [];
  appendLog('INFO', 'লগ কনসোল পরিষ্কার করা হয়েছে');
}

function toggleAutoScroll() {
  playUiTick();
  STATE.autoScroll = !STATE.autoScroll;
  const btn = document.getElementById('autoScrollBtn');
  if (btn) {
    btn.classList.toggle('on', STATE.autoScroll);
    btn.textContent = STATE.autoScroll ? '⬇ Auto-Scroll ON' : '⏸ Auto-Scroll OFF';
  }
}

// ── pywebview API Safe Call ──────────────────────────────────────────
async function safeApi(method, ...args) {
  let api = window.pywebview && window.pywebview.api;
  if (!api) {
    await new Promise((resolve, reject) => {
      const onReady = () => {
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(() => {
        window.removeEventListener('pywebviewready', onReady);
        reject(new Error('VoiceMate backend is not connected. Launch the desktop app to run commands.'));
      }, 3000);
      window.addEventListener('pywebviewready', onReady, { once: true });
    });
    api = window.pywebview && window.pywebview.api;
  }
  if (!api || typeof api[method] !== 'function') {
    throw new Error(`VoiceMate backend does not provide "${method}".`);
  }
  return await api[method](...args);
}

// ═════════════════════════════════════════════════════════════════════
//  SOLAR-ORBIT 60 FPS AUDIO-REACTIVE VISUALIZER (HTML5 Canvas)
// ═════════════════════════════════════════════════════════════════════
let orbCanvas, orbCtx, orbAnim;
let orbState = 'idle';
let orbTime = 0;
let liveAudioLevel = 0;
let liveSpeechActive = false;
let lastOrbFrameTs = 0;

// Precomputed trigonometry for 36 radial spectrum bars (avoids 72 Math.cos/sin per frame)
const CIRCLE_BARS = 36;
const CIRCLE_COS = new Float32Array(CIRCLE_BARS);
const CIRCLE_SIN = new Float32Array(CIRCLE_BARS);
for (let j = 0; j < CIRCLE_BARS; j++) {
  const angle = (j / CIRCLE_BARS) * Math.PI * 2;
  CIRCLE_COS[j] = Math.cos(angle);
  CIRCLE_SIN[j] = Math.sin(angle);
}

const STATE_PALETTES = {
  idle:      { core: '#8B5CF6', corona: '#7C3AED', ring1: '#7C3AED', ring2: '#A78BFA', ring3: '#6D28D9', barsRgb: '139,92,246',  speed: 0.75, ripple: 0.35 },
  listening: { core: '#06B6D4', corona: '#0891B2', ring1: '#06B6D4', ring2: '#22D3EE', ring3: '#67E8F9', barsRgb: '6,182,212',   speed: 1.5,  ripple: 1.0  },
  thinking:  { core: '#F59E0B', corona: '#D97706', ring1: '#7C3AED', ring2: '#F59E0B', ring3: '#A78BFA', barsRgb: '251,191,36',  speed: 2.1,  ripple: 0.85 },
  speaking:  { core: '#10B981', corona: '#059669', ring1: '#06B6D4', ring2: '#10B981', ring3: '#34D399', barsRgb: '16,185,129',  speed: 1.4,  ripple: 0.9  },
  offline:   { core: '#F43F5E', corona: '#BE123C', ring1: '#F43F5E', ring2: '#FB7185', ring3: '#E11D48', barsRgb: '244,63,94',   speed: 0.5,  ripple: 0.2  },
};

window.onAudioLevel = function(info) {
  if (!info || typeof info !== 'object') return;
  const lvl = Number(info.level);
  if (!Number.isNaN(lvl)) {
    liveAudioLevel = Math.max(liveAudioLevel * 0.65, Math.min(1.0, lvl));
  }
  liveSpeechActive = Boolean(info.speech);
};

function initVisualizer() {
  orbCanvas = document.getElementById('orbCanvas');
  if (!orbCanvas) return;
  orbCtx = orbCanvas.getContext('2d');
  resizeCanvas();

  window.removeEventListener('resize', resizeCanvas);
  window.addEventListener('resize', resizeCanvas);

  if (orbAnim) cancelAnimationFrame(orbAnim);
  drawVisualizer();
}

function resizeCanvas() {
  if (!orbCanvas) return;
  const p = orbCanvas.parentElement;
  orbCanvas.width = p && p.clientWidth > 50 ? p.clientWidth : 750;
  orbCanvas.height = p && p.clientHeight > 30 ? p.clientHeight : 160;
}

function updateOrbState(st) {
  orbState = st;
}

function drawVisualizer(nowTs = 0) {
  if (!orbCanvas || !orbCtx) return;
  orbAnim = requestAnimationFrame(drawVisualizer);

  // Skip drawing when tab/window is hidden or canvas isn't laid out
  if (document.hidden || orbCanvas.offsetParent === null) {
    return;
  }

  // Adaptive frame pacing: ~30 FPS while active, ~10 FPS while idle/offline to save laptop CPU/GPU
  const isIdle = (orbState === 'idle' || orbState === 'offline') && !liveSpeechActive && liveAudioLevel < 0.02;
  const minFrameGap = isIdle ? 100 : 33;
  if (nowTs && (nowTs - lastOrbFrameTs) < minFrameGap) {
    return;
  }
  const dt = lastOrbFrameTs ? Math.min(0.12, (nowTs - lastOrbFrameTs) / 1000) : 0.033;
  lastOrbFrameTs = nowTs || performance.now();
  orbTime += dt * 1.1;

  try {
    const W = orbCanvas.width || 750;
    const H = orbCanvas.height || 160;
    const cx = W / 2;
    const cy = H / 2;

    orbCtx.clearRect(0, 0, W, H);

    const theme = STATE_PALETTES[orbState] || STATE_PALETTES.idle;
    const spd = theme.speed;
    const barsRgb = theme.barsRgb;

    // ── 1. Bilateral Wide Spectrum Harmonic Bars ─────────────────────────
    const sideBars = 18;
    const barW = 3;
    const maxSpan = Math.min(W * 0.38, 260);
    const step = maxSpan / sideBars;
    const startOffset = 110; // start outside solar rings

    for (let i = 0; i < sideBars; i++) {
      const waveAmp = Math.sin(orbTime * spd * 2.2 + i * 0.4);
      let barH = 5 + Math.abs(waveAmp) * (24 * theme.ripple);

      if (orbState === 'listening') {
        const audioBoost = liveSpeechActive ? (10 + liveAudioLevel * 26) : (liveAudioLevel * 12);
        barH += Math.abs(Math.sin(orbTime * 4.5 + i * 0.8)) * (10 + audioBoost);
      } else if (orbState === 'speaking') {
        barH += Math.abs(Math.cos(orbTime * 3.5 + i * 0.5)) * 16;
      }
      liveAudioLevel = Math.max(0, liveAudioLevel * 0.94);

      const alpha = (0.2 + 0.45 * Math.min(barH / 35, 1)).toFixed(2);
      orbCtx.fillStyle = `rgba(${barsRgb},${alpha})`;

      const rx = cx + startOffset + step * i;
      orbCtx.fillRect(rx - barW / 2, cy - barH / 2, barW, barH);

      const lx = cx - startOffset - step * i;
      orbCtx.fillRect(lx - barW / 2, cy - barH / 2, barW, barH);
    }

    // ── 2. Reactive Circular Audio Spectrum Bars (precomputed cos/sin) ──
    const innerR = 24;
    orbCtx.lineWidth = 1.5;

    for (let j = 0; j < CIRCLE_BARS; j++) {
      const circAmp = Math.sin(orbTime * spd * 3.0 + j * 0.6);
      let barLen = 5 + Math.abs(circAmp) * (14 * theme.ripple);

      if (orbState === 'listening') {
        barLen += Math.abs(Math.sin(orbTime * 5.0 + j * 1.2)) * 12;
      } else if (orbState === 'thinking') {
        barLen += (j % 2 === 0 ? 8 : 2);
      } else if (orbState === 'speaking') {
        barLen += Math.abs(Math.sin(orbTime * 3.5 + j * 0.8)) * 10;
      }

      const cosA = CIRCLE_COS[j];
      const sinA = CIRCLE_SIN[j];
      orbCtx.beginPath();
      orbCtx.moveTo(cx + cosA * innerR, cy + sinA * innerR);
      orbCtx.lineTo(cx + cosA * (innerR + barLen), cy + sinA * (innerR + barLen));
      orbCtx.strokeStyle = `rgba(${barsRgb},${Math.min(1, 0.45 + (barLen / 30) * 0.4).toFixed(2)})`;
      orbCtx.stroke();
    }

    // ── 3. Solar-Orbit Tilted Counter-Rotating Planetary Rings ──────────
    const solarRings = [
      { rx: 54, ry: 22, tilt: -0.32, spd: spd * 1.1,  col: theme.ring1, dash: [6, 4], nodeSize: 3.5 },
      { rx: 76, ry: 28, tilt: 0.42,  spd: -spd * 1.35, col: theme.ring2, dash: [4, 6], nodeSize: 4.0 },
      { rx: 96, ry: 34, tilt: -0.16, spd: spd * 0.75,  col: theme.ring3, dash: [8, 8], nodeSize: 3.0 },
    ];

    for (let r = 0; r < solarRings.length; r++) {
      const rObj = solarRings[r];
      orbCtx.save();
      orbCtx.translate(cx, cy);
      orbCtx.rotate(rObj.tilt);

      orbCtx.save();
      orbCtx.scale(1, rObj.ry / rObj.rx);
      orbCtx.beginPath();
      orbCtx.arc(0, 0, rObj.rx, 0, Math.PI * 2);
      orbCtx.setLineDash(rObj.dash);
      orbCtx.strokeStyle = hexToRgba(rObj.col, 0.65);
      orbCtx.lineWidth = 1.4;
      orbCtx.stroke();
      orbCtx.restore();

      const theta = orbTime * rObj.spd;
      const nx = rObj.rx * Math.cos(theta);
      const ny = rObj.ry * Math.sin(theta);

      orbCtx.beginPath();
      orbCtx.arc(nx, ny, rObj.nodeSize * 2.2, 0, Math.PI * 2);
      orbCtx.fillStyle = hexToRgba(rObj.col, 0.28);
      orbCtx.fill();

      orbCtx.beginPath();
      orbCtx.arc(nx, ny, rObj.nodeSize, 0, Math.PI * 2);
      orbCtx.fillStyle = '#FFFFFF';
      orbCtx.fill();

      orbCtx.restore();
    }

    // ── 4. Central Glowing Energy Core (lightweight multi-stop halo, zero shadowBlur) ─
    const breathFreq = orbState === 'idle' ? 1.6 : (orbState === 'thinking' ? 3.8 : 2.5);
    const pulse = 1 + 0.16 * Math.sin(orbTime * breathFreq);
    const coreRadius = 15 * pulse;

    const coronaGrad = orbCtx.createRadialGradient(cx, cy, 0, cx, cy, coreRadius * 2.6);
    coronaGrad.addColorStop(0, hexToRgba(theme.corona, 0.85));
    coronaGrad.addColorStop(0.45, hexToRgba(theme.core, 0.38));
    coronaGrad.addColorStop(1, 'transparent');

    orbCtx.beginPath();
    orbCtx.arc(cx, cy, coreRadius * 2.6, 0, Math.PI * 2);
    orbCtx.fillStyle = coronaGrad;
    orbCtx.fill();

    const coreGrad = orbCtx.createRadialGradient(cx, cy, 0, cx, cy, coreRadius);
    coreGrad.addColorStop(0, '#FFFFFF');
    coreGrad.addColorStop(0.35, hexToRgba(theme.core, 0.95));
    coreGrad.addColorStop(0.85, hexToRgba(theme.corona, 0.7));
    coreGrad.addColorStop(1, 'transparent');

    orbCtx.beginPath();
    orbCtx.arc(cx, cy, coreRadius, 0, Math.PI * 2);
    orbCtx.fillStyle = coreGrad;
    orbCtx.fill();

  } catch (err) {
    console.error('Visualizer render error:', err);
  }
}

const _rgbaCache = Object.create(null);
function hexToRgba(hex, alpha) {
  const key = hex + '|' + alpha;
  const cached = _rgbaCache[key];
  if (cached) return cached;
  let c = hex.replace('#', '');
  if (c.length === 3) c = c[0] + c[0] + c[1] + c[1] + c[2] + c[2];
  const num = parseInt(c, 16);
  const val = `rgba(${(num >> 16) & 255},${(num >> 8) & 255},${num & 255},${alpha})`;
  _rgbaCache[key] = val;
  return val;
}
