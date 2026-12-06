/* Ненавязчивые синтезированные звуки интерфейса. AudioContext создаётся только после жеста пользователя. */
const STORAGE_KEY = 'nomera-sound';
const MAX_ACTIVE = 6;
const SAME_SOUND_GAP_MS = 60;
const debug = new URLSearchParams(location.search).get('sfxdebug') === '1';

function readEnabled() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved == null ? true : saved === '1';
  } catch { return true; }
}

let enabled = readEnabled();
let context = null;
let master = null;
let noiseBuffer = null;
let unlocked = false;
let unlockPending = null;
let unlockGeneration = 0;
const lastPlayed = new Map();
const voices = new Set();
const pendingSounds = new Map();
let requestedCount = 0;
let suppressedCount = 0;
let lastSound = '';
let lastSuppression = 'none';

if (debug) {
  window.__sfxLog = [];
  window.__sfxContextCreated = false;
  window.__sfxContextCreations = 0;
}

function syncDebug() {
  if (!debug) return;
  const state = context?.state;
  const ctx = state === 'running' ? 'running' : state === 'closed' ? 'closed' : state ? 'suspended' : 'none';
  const root = document.documentElement;
  root.dataset.sfxEnabled = String(enabled);
  root.dataset.sfxCtx = ctx;
  root.dataset.sfxCount = String(requestedCount);
  root.dataset.sfxLast = lastSound;
  root.dataset.sfxSuppressed = `${suppressedCount}:${lastSuppression}`;
}

const log = debug
  ? (name, reason = null) => {
      requestedCount++;
      lastSound = String(name);
      if (reason) { suppressedCount++; lastSuppression = String(reason); }
      try { window.__sfxLog.push({ name, time: Date.now(), played: !reason, ...(reason ? { reason } : {}) }); } catch { /* отладка не влияет на игру */ }
      syncDebug();
    }
  : () => {};

syncDebug();

function createAudioGraph() {
  if (!enabled) return false;
  if (context?.state === 'closed') {
    context = null; master = null; noiseBuffer = null; unlocked = false;
  }
  if (context) return true;
  const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextCtor) return false;
  try {
    context = new AudioContextCtor();
    master = context.createGain();
    master.gain.value = 0.5;
    const compressor = context.createDynamicsCompressor();
    compressor.threshold.value = -6;
    compressor.knee.value = 6;
    compressor.ratio.value = 16;
    compressor.attack.value = 0.003;
    compressor.release.value = 0.16;
    const limiter = context.createWaveShaper();
    const curve = new Float32Array(4096);
    const kneeStart = 0.72, ceiling = 0.95, kneeWidth = ceiling - kneeStart;
    for (let i = 0; i < curve.length; i++) {
      const input = (i / (curve.length - 1)) * 2 - 1;
      const magnitude = Math.abs(input);
      const limited = magnitude <= kneeStart
        ? magnitude
        : kneeStart + kneeWidth * (1 - Math.exp(-(magnitude - kneeStart) / kneeWidth));
      curve[i] = Math.sign(input) * Math.min(ceiling, limited);
    }
    limiter.curve = curve;
    limiter.oversample = '4x';
    master.connect(compressor);
    compressor.connect(limiter);
    limiter.connect(context.destination);

    noiseBuffer = context.createBuffer(1, context.sampleRate, context.sampleRate);
    const data = noiseBuffer.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;

    if (debug) {
      window.__sfxContextCreated = true;
      window.__sfxContextCreations++;
    }
    const graphContext = context;
    graphContext.addEventListener?.('statechange', () => {
      if (context !== graphContext) return;
      if (graphContext.state !== 'running') unlocked = false;
      syncDebug();
    });
    syncDebug();
    return true;
  } catch {
    const failedContext = context;
    context = null;
    master = null;
    noiseBuffer = null;
    try { failedContext?.close().catch(() => {}); } catch { /* тихий отказ */ }
    syncDebug();
    return false;
  }
}

function cleanupVoice(voice, stopSources = false) {
  if (voice.closed) return;
  voice.closed = true;
  clearTimeout(voice.timer);
  for (const source of voice.sources) {
    source.onended = null;
    if (stopSources) { try { source.stop(); } catch { /* уже остановлен */ } }
  }
  for (const node of voice.nodes) { try { node.disconnect(); } catch { /* уже отключён */ } }
  voices.delete(voice);
}

function makeVoice() {
  const voice = { nodes: [], sources: [], pending: 0, closed: false, timer: 0, endTime: context.currentTime };
  voices.add(voice);
  return voice;
}

function trackSource(voice, source, endTime) {
  voice.sources.push(source);
  voice.pending++;
  voice.endTime = Math.max(voice.endTime, endTime);
  source.onended = () => {
    if (voice.closed) return;
    voice.pending--;
    if (voice.pending <= 0) cleanupVoice(voice);
  };
}

function tone(voice, frequency, options = {}) {
  const {
    delay = 0, duration = 0.12, volume = 0.1, type = 'sine', endFrequency,
    attack = 0.006, filterFrequency = 0,
  } = options;
  const start = context.currentTime + 0.008 + delay;
  const end = start + duration;
  const oscillator = context.createOscillator();
  voice.nodes.push(oscillator);
  const gain = context.createGain();
  voice.nodes.push(gain);
  oscillator.type = type;
  oscillator.frequency.setValueAtTime(Math.max(1, frequency), start);
  if (endFrequency) oscillator.frequency.exponentialRampToValueAtTime(Math.max(1, endFrequency), end);
  oscillator.connect(gain);
  if (filterFrequency) {
    const filter = context.createBiquadFilter();
    voice.nodes.push(filter);
    filter.type = 'lowpass';
    filter.frequency.setValueAtTime(filterFrequency, start);
    gain.disconnect();
    oscillator.disconnect();
    oscillator.connect(filter);
    filter.connect(gain);
  }
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(Math.max(0.001, volume), Math.min(end - 0.012, start + attack));
  gain.gain.exponentialRampToValueAtTime(0.0001, end);
  gain.connect(master);
  trackSource(voice, oscillator, end + 0.02);
  oscillator.start(start);
  oscillator.stop(end + 0.01);
}

function noise(voice, options = {}) {
  const { delay = 0, duration = 0.08, volume = 0.025, filterFrequency = 1200 } = options;
  const start = context.currentTime + 0.008 + delay;
  const end = start + duration;
  const source = context.createBufferSource();
  voice.nodes.push(source);
  const filter = context.createBiquadFilter();
  voice.nodes.push(filter);
  const gain = context.createGain();
  voice.nodes.push(gain);
  source.buffer = noiseBuffer;
  filter.type = 'lowpass';
  filter.frequency.setValueAtTime(filterFrequency, start);
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(Math.max(0.001, volume), start + Math.min(0.012, duration / 3));
  gain.gain.exponentialRampToValueAtTime(0.0001, end);
  source.connect(filter);
  filter.connect(gain);
  gain.connect(master);
  trackSource(voice, source, end + 0.02);
  source.start(start);
  source.stop(end + 0.01);
}

function bell(voice, frequency, delay = 0, volume = 0.11, duration = 0.2) {
  tone(voice, frequency, { delay, duration, volume, type: 'sine', attack: 0.003 });
  tone(voice, frequency * 2.76, { delay, duration: duration * 0.62, volume: volume * 0.22, type: 'sine', attack: 0.002 });
}

function engine(voice) {
  const start = context.currentTime + 0.015;
  const end = start + 0.82;
  const oscillator = context.createOscillator();
  voice.nodes.push(oscillator);
  const filter = context.createBiquadFilter();
  voice.nodes.push(filter);
  const gain = context.createGain();
  voice.nodes.push(gain);
  oscillator.type = 'sawtooth';
  oscillator.frequency.setValueAtTime(58, start);
  oscillator.frequency.exponentialRampToValueAtTime(178, start + 0.58);
  oscillator.frequency.exponentialRampToValueAtTime(118, end);
  filter.type = 'lowpass';
  filter.frequency.setValueAtTime(160, start);
  filter.frequency.exponentialRampToValueAtTime(1350, start + 0.58);
  filter.frequency.exponentialRampToValueAtTime(620, end);
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.linearRampToValueAtTime(0.12, start + 0.09);
  gain.gain.exponentialRampToValueAtTime(0.0001, end);
  oscillator.connect(filter);
  filter.connect(gain);
  gain.connect(master);
  trackSource(voice, oscillator, end + 0.02);
  oscillator.start(start);
  oscillator.stop(end + 0.01);
  noise(voice, { delay: 0.03, duration: 0.72, volume: 0.014, filterFrequency: 1700 });
}

function engineRace(voice) {
  const start = context.currentTime + 0.015;
  const end = start + 2.0;
  const oscillator = context.createOscillator();
  voice.nodes.push(oscillator);
  const filter = context.createBiquadFilter();
  voice.nodes.push(filter);
  const gain = context.createGain();
  voice.nodes.push(gain);

  oscillator.type = 'sawtooth';
  const rpm = oscillator.frequency;
  rpm.setValueAtTime(58, start);
  rpm.exponentialRampToValueAtTime(158, start + 0.52);
  rpm.exponentialRampToValueAtTime(112, start + 0.62);
  rpm.exponentialRampToValueAtTime(176, start + 1.02);
  rpm.exponentialRampToValueAtTime(124, start + 1.12);
  rpm.exponentialRampToValueAtTime(198, start + 1.5);
  rpm.exponentialRampToValueAtTime(142, start + 1.6);
  rpm.exponentialRampToValueAtTime(216, start + 1.86);

  filter.type = 'lowpass';
  filter.frequency.setValueAtTime(180, start);
  filter.frequency.exponentialRampToValueAtTime(1450, start + 0.54);
  filter.frequency.exponentialRampToValueAtTime(760, start + 0.64);
  filter.frequency.exponentialRampToValueAtTime(1650, start + 1.04);
  filter.frequency.exponentialRampToValueAtTime(850, start + 1.14);
  filter.frequency.exponentialRampToValueAtTime(1850, start + 1.52);
  filter.frequency.exponentialRampToValueAtTime(930, start + 1.62);
  filter.frequency.exponentialRampToValueAtTime(1300, start + 1.88);

  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.linearRampToValueAtTime(0.12, start + 0.09);
  gain.gain.setValueAtTime(0.12, start + 0.53);
  gain.gain.exponentialRampToValueAtTime(0.07, start + 0.62);
  gain.gain.exponentialRampToValueAtTime(0.12, start + 0.7);
  gain.gain.exponentialRampToValueAtTime(0.072, start + 1.12);
  gain.gain.exponentialRampToValueAtTime(0.12, start + 1.2);
  gain.gain.exponentialRampToValueAtTime(0.075, start + 1.6);
  gain.gain.exponentialRampToValueAtTime(0.11, start + 1.69);
  gain.gain.setValueAtTime(0.11, start + 1.82);
  gain.gain.exponentialRampToValueAtTime(0.0001, end);

  oscillator.connect(filter);
  filter.connect(gain);
  gain.connect(master);
  trackSource(voice, oscillator, end + 0.02);
  oscillator.start(start);
  oscillator.stop(end + 0.01);
  noise(voice, { delay: 0.04, duration: 1.88, volume: 0.018, filterFrequency: 2100 });
}

const synth = {
  tap: (v) => tone(v, 760, { duration: 0.045, volume: 0.055, attack: 0.002 }),
  nav: (v) => tone(v, 1060, { duration: 0.055, volume: 0.06, attack: 0.002 }),
  spin_start: (v) => [470, 590, 720, 880].forEach((hz, i) => tone(v, hz, { delay: i * 0.035, duration: 0.045, volume: 0.055, type: 'triangle', attack: 0.002 })),
  spin_tick: (v) => tone(v, 880, { duration: 0.027, volume: 0.035, type: 'triangle', attack: 0.001 }),
  spin_result_common: (v) => bell(v, 760, 0, 0.1, 0.2),
  spin_result_rare: (v) => { bell(v, 720, 0, 0.1, 0.2); bell(v, 960, 0.13, 0.105, 0.22); },
  spin_result_epic: (v) => [620, 790, 1030].forEach((hz, i) => bell(v, hz, i * 0.105, 0.105, 0.24)),
  spin_result_legendary: (v) => { [590, 740, 930, 1180].forEach((hz, i) => bell(v, hz, i * 0.09, 0.105, 0.28)); bell(v, 1680, 0.39, 0.07, 0.34); },
  spin_result_mythic: (v) => { [620, 790, 980, 1240, 1540].forEach((hz, i) => bell(v, hz, i * 0.085, 0.11, 0.32)); bell(v, 1960, 0.43, 0.075, 0.38); },
  car_buy: (v) => { tone(v, 840, { delay: 0.075, duration: 0.09, volume: 0.085, type: 'triangle' }); tone(v, 1120, { delay: 0.19, duration: 0.13, volume: 0.09, type: 'triangle' }); },
  coins: (v) => [1120, 1390, 1660, 1280].forEach((hz, i) => bell(v, hz * (0.985 + Math.random() * 0.03), i * 0.052, 0.08, 0.15 + (i % 2) * 0.03)),
  engine,
  engine_race: engineRace,
  msg_send: (v) => tone(v, 720, { duration: 0.11, endFrequency: 360, volume: 0.075, attack: 0.005 }),
  msg_recv: (v) => { tone(v, 620, { duration: 0.1, volume: 0.07 }); tone(v, 780, { delay: 0.12, duration: 0.12, volume: 0.075 }); },
  success: (v) => { tone(v, 670, { duration: 0.13, volume: 0.08 }); tone(v, 930, { delay: 0.12, duration: 0.18, volume: 0.085 }); },
  fail: (v) => tone(v, 300, { delay: 0.055, duration: 0.18, endFrequency: 220, volume: 0.065, filterFrequency: 650, attack: 0.012 }),
};

async function unlock() {
  if (!enabled || document.hidden) return false;
  if (context?.state === 'closed') {
    context = null; master = null; noiseBuffer = null; unlocked = false;
  }
  if (context?.state === 'running') { unlocked = true; syncDebug(); return true; }
  if (unlockPending) return unlockPending;
  const generation = ++unlockGeneration;
  const attempt = (async () => {
    try {
      if (!createAudioGraph()) return false;
      const activeContext = context;
      if (!activeContext) return false;
      if (activeContext.state !== 'running') await activeContext.resume();
      const ready = generation === unlockGeneration && enabled && !document.hidden
        && context === activeContext && activeContext.state === 'running';
      if (generation === unlockGeneration) unlocked = ready;
      return ready;
    } catch {
      if (generation === unlockGeneration) unlocked = false;
      return false;
    }
  })();
  unlockPending = attempt;
  void attempt.then(() => {
    if (generation === unlockGeneration && unlockPending === attempt) unlockPending = null;
    syncDebug();
  });
  return attempt;
}

function playNow(name) {
  if (!synth[name]) { log(name, 'unknown'); return false; }
  if (!enabled) { log(name, 'disabled'); return false; }
  if (document.hidden) { log(name, 'hidden'); return false; }
  if (!context || !unlocked || context.state !== 'running') { log(name, 'locked'); return false; }
  const now = performance.now();
  const last = lastPlayed.get(name);
  if (last !== undefined && now - last < SAME_SOUND_GAP_MS) { log(name, 'rate-limit'); return false; }
  if (voices.size >= MAX_ACTIVE) { log(name, 'polyphony-limit'); return false; }

  let voice;
  try {
    voice = makeVoice();
    synth[name](voice);
    if (!voice.pending) { cleanupVoice(voice); log(name, 'empty'); return false; }
    voice.timer = setTimeout(() => cleanupVoice(voice, true), Math.max(120, (voice.endTime - context.currentTime) * 1000 + 300));
    lastPlayed.set(name, now);
    log(name);
    return true;
  } catch {
    if (voice) cleanupVoice(voice, true);
    log(name, 'audio-error');
    return false;
  }
}

function clearPendingSounds(reason) {
  for (const [timer, name] of pendingSounds) {
    clearTimeout(timer);
    log(name, reason);
  }
  pendingSounds.clear();
}

function play(name, options = {}) {
  const delay = Math.max(0, Number(options?.delay) || 0);
  if (!delay) return playNow(name);
  if (!synth[name]) { log(name, 'unknown'); return false; }
  if (!enabled) { log(name, 'disabled'); return false; }
  if (document.hidden) { log(name, 'hidden'); return false; }
  const timer = setTimeout(() => {
    pendingSounds.delete(timer);
    playNow(name);
  }, delay);
  pendingSounds.set(timer, name);
  return true;
}

function setEnabled(value) {
  const next = !!value;
  if (next === enabled) { syncDebug(); return enabled; }
  enabled = next;
  unlockGeneration++;
  unlockPending = null;
  try { localStorage.setItem(STORAGE_KEY, enabled ? '1' : '0'); } catch { /* память остаётся источником состояния */ }
  if (!enabled) {
    unlocked = false;
    clearPendingSounds('disabled');
    for (const voice of [...voices]) cleanupVoice(voice, true);
    try {
      if (context && master) {
        master.gain.cancelScheduledValues(context.currentTime);
        master.gain.setTargetAtTime(0, context.currentTime, 0.005);
      }
    } catch { /* тихий отказ */ }
  } else {
    try {
      if (context && master) {
        master.gain.cancelScheduledValues(context.currentTime);
        master.gain.setTargetAtTime(0.5, context.currentTime, 0.005);
      }
    } catch { /* unlock создаст новый граф для закрытого контекста */ }
  }
  syncDebug();
  return enabled;
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) return;
  unlockGeneration++;
  unlockPending = null;
  unlocked = false;
  clearPendingSounds('hidden');
  for (const voice of [...voices]) cleanupVoice(voice, true);
  try { context?.suspend().catch(() => {}); } catch { /* тихий отказ */ }
  syncDebug();
});

export const sfx = {
  get enabled() { return enabled; },
  setEnabled,
  unlock,
  play,
};
