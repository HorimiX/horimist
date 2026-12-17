// Horimist's page. Every screen is drawn from S (the state) by its render function; the Rust side (src/main.rs)
// reads the builds, saves and files and runs the installer, whose JSON events (installer/events.py) drive the build
// screen. The installer's own text catalog (installer/text/<lang>.json) names its steps, phases and messages.
'use strict';

const TAURI = window.__TAURI__;
const invoke = TAURI.core.invoke;
const listen = TAURI.event.listen;
const appWindow = TAURI.window.getCurrentWindow();

const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
// Icon ids carry "i-", so no element id of a page can clash with one ($ finds the first match in the document).
const use = id => `<svg><use href="#i-${id}"/></svg>`;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

// The game languages the installer takes (installer/ini.py LANGUAGES) and the ones that need shared fonts (Noto Sans
// CJK, downloaded by the setup, or the player's own).
const GAME_LANGUAGES = ['en-US', 'en-GB', 'fr', 'fr-CA', 'de', 'it', 'es', 'es-419', 'nl', 'pt', 'pt-BR', 'ru', 'ja', 'ko', 'zh-Hans', 'zh-Hant'];
const NEED_FONTS = ['ko', 'zh-Hans', 'zh-Hant'];
// The game language a launcher language starts with (installer/guilogic.py GAME_LANGUAGE_FOR_UI).
const GAME_LANGUAGE_FOR_UI = {ru: 'ru', de: 'de', fr: 'fr', es: 'es', it: 'it', nl: 'nl', ja: 'ja'};
const TRACK_COLOUR = {stable: 'var(--green)', rc: 'var(--amber)', nightly: 'var(--violet)'};
const NAV = ['home', 'storage', 'saves', 'mods', 'cheats', 'amiibos', 'prefs'];
const WIZARD = {files: 1, settings: 2, build: 3};
// The installer's steps (installer/guilogic.py STEP_ORDER) in the five lines the build screen shows, and a rough
// share of the build's time for each, for the percentage.
const GROUPS = [
  {key: 'g_read', steps: ['check', 'kit', 'fonts', 'extract']},
  {key: 'g_translate', steps: ['lift']},
  {key: 'g_compile', steps: ['compile']},
  {key: 'g_shaders', steps: ['prepare', 'pc_prompts', 'shapes']},
  {key: 'g_finish', steps: ['dlss', 'dlssg', 'fsr', 'cleanup']},
];
const WEIGHT = {check: 2, kit: 1, fonts: 1, extract: 12, lift: 20, compile: 20, prepare: 35, pc_prompts: 2, shapes: 4, dlss: 1, dlssg: 1, fsr: 1, cleanup: 1};
// Message parameters whose raw values the catalog names (installer/guilogic.py PARAM_NAMES).
const PARAM_NAMES = {lang: 'lang.', known: 'lang.', step: 'step.', input: 'param.input.'};
// Errors a resume (which names only the folder) can end on that the wizard answers: game files the extraction needs
// again, one that moved, or a folder that never recorded its language (installer/steps.py, the check step).
const NEEDS_WIZARD = ['check.inputs_needed', 'check.input_missing', 'check.lang_missing'];

const S = {
  info: null, lang: 'en', cat: {}, installs: [], cur: null, page: '',
  scan: null, scanning: false,
  wiz: {exefs: null, romfs: null, fonts: null, lang: 'en-US', dest: '', dlss: true, fsr: false, destInfo: null, extra: []},
  b: null, sizes: {}, sizeSel: null, saves: null, savesFor: null,
};

// ---- text ---------------------------------------------------------------------------------------------------------

function fill(s, p) {
  return p ? String(s).replace(/\{(\w+)\}/g, (m, k) => (p[k] ?? m)) : String(s);
}
function t(key, p) {
  return fill((TEXT[S.lang] || {})[key] ?? TEXT.en[key] ?? key, p);
}
/** A message of the installer's catalog, its parameters named as the installer's window names them. */
function cat(id, params) {
  const p = {game_exe: 'totk.exe', ...(params || {})};
  for (const [k, prefix] of Object.entries(PARAM_NAMES)) {
    if (p[k] != null && S.cat[prefix + p[k]]) p[k] = S.cat[prefix + p[k]];
  }
  return fill(S.cat[id] ?? id, p);
}
const gb = n => t('gb', {n: (n / 1e9).toLocaleString(S.lang, {minimumFractionDigits: 1, maximumFractionDigits: 1})});
/** v0.5.2-rc1; with the commit (v0.5.2-rc1 · 2d64e23) when another known build or the builder has the same version
 *  from another commit, so a fork's build and the upstream one stay apart. */
function short(r) {
  const [base, commit] = String(r || '').split('+');
  const twin = commit && [S.info?.release, ...S.installs.map(i => i.release)].some(x => x && x !== r && x.split('+')[0] === base);
  return 'v' + base + (twin ? ` · ${commit}` : '');
}
const trackOf = r => /nightly|-dev/i.test(r || '') ? 'nightly' : /-rc/i.test(r || '') ? 'rc' : 'stable';
const langName = code => S.cat['lang.' + code] || code;
function when(secs, withTime) {
  if (!secs) return '';
  const d = new Date(secs * 1000), now = new Date();
  const time = d.toLocaleTimeString(S.lang, {hour: '2-digit', minute: '2-digit'});
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff === 0) return t('today_at', {time});
  if (diff === 1) return t('yesterday_at', {time});
  const date = d.toLocaleDateString(S.lang, {day: 'numeric', month: 'short', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric'});
  return withTime ? t('date_at', {date, time}) : date;
}
const hours = s => s >= 3600 ? t('hours_played', {n: Math.floor(s / 3600)}) : t('minutes_played', {n: Math.max(1, Math.round(s / 60))});
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

// ---- small pieces: menus, dialogs, toasts --------------------------------------------------------------------------

function closeMenu() {
  $('.menu')?.remove();
  document.removeEventListener('pointerdown', menuAway, true);
}
function menuAway(e) {
  if (!e.target.closest('.menu')) closeMenu();
}
/** A glass menu under anchor; items are {label, value, on, small}. */
function menu(anchor, items, pick) {
  closeMenu();
  const m = document.createElement('div');
  m.className = 'glass menu';
  m.innerHTML = items.map((it, i) => `<button data-i="${i}" class="${it.on ? 'on' : ''}">${esc(it.label)}${it.small ? `<small>${esc(it.small)}</small>` : ''}${it.on ? use('check') : ''}</button>`).join('');
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  const top = Math.min(r.bottom + 6, innerHeight - m.offsetHeight - 10);
  m.style.top = `${top}px`;
  m.style.left = `${Math.max(10, Math.min(r.right - m.offsetWidth, innerWidth - m.offsetWidth - 10))}px`;
  m.querySelectorAll('button').forEach(b => b.onclick = () => {
    closeMenu();
    pick(items[+b.dataset.i].value);
  });
  setTimeout(() => document.addEventListener('pointerdown', menuAway, true));
}
/** A glass dialog with one text field; resolves the text, or null when cancelled. */
function promptDialog({title, text, value = '', ok, max = 32}) {
  return new Promise(done => {
    const s = document.createElement('div');
    s.className = 'shade';
    s.innerHTML = `<div class="glass dialog" role="dialog"><h2>${esc(title)}</h2>${text ? `<p>${esc(text)}</p>` : ''}
      <input class="field" type="text" maxlength="${max}" spellcheck="false" value="${esc(value)}">
      <div class="acts"><button class="btn" data-r="0">${esc(t('cancel'))}</button><button class="btn main" data-r="1">${esc(ok || t('ok'))}</button></div></div>`;
    document.body.appendChild(s);
    const input = s.querySelector('input');
    const end = r => { s.remove(); done(r ? input.value.trim() || null : null); };
    s.querySelectorAll('[data-r]').forEach(b => b.onclick = () => end(b.dataset.r === '1'));
    input.onkeydown = e => { if (e.key === 'Enter') end(true); if (e.key === 'Escape') end(false); };
    input.focus();
    input.select();
  });
}
/** A glass dialog; resolves true on the main button. */
function confirmDialog({title, text, ok, cancel, danger}) {
  return new Promise(done => {
    const s = document.createElement('div');
    s.className = 'shade';
    s.innerHTML = `<div class="glass dialog" role="dialog"><h2>${esc(title)}</h2><p>${esc(text)}</p><div class="acts">
      ${cancel === false ? '' : `<button class="btn" data-r="0">${esc(cancel || t('cancel'))}</button>`}
      <button class="btn main ${danger ? 'warn' : ''}" data-r="1">${esc(ok || t('ok'))}</button></div></div>`;
    document.body.appendChild(s);
    s.querySelectorAll('[data-r]').forEach(b => b.onclick = () => {
      s.remove();
      done(b.dataset.r === '1');
    });
    s.querySelector('.btn.main').focus();
  });
}
function toast(text) {
  $('.toast')?.remove();
  const d = document.createElement('div');
  d.className = 'glass toast';
  d.textContent = text;
  document.body.appendChild(d);
  setTimeout(() => d.remove(), 4300);
}
function errorText(e) {
  const known = {game_running: 'err_game_running', save_busy: 'err_save_busy', no_saves: 'err_no_saves', not_install: 'err_not_install',
    no_game: 'err_no_game', already_running: 'err_build_running', no_root: 'err_no_builder', cancel_failed: 'err_cancel', missing: 'err_missing', memory_unsupported: 'mem_unsupported', graphics_unsupported: 'graphics_unsupported', cheats_not_txt: 'cheats_not_txt', cheats_empty: 'cheats_empty', cheats_unknown_version: 'cheats_unknown_version', profile_main: 'profile_main_keep', no_profile: 'profile_gone'};
  return known[e] ? t(known[e]) : t('err_other', {detail: String(e)});
}

// ---- background: a faint contour map, the same on every start -----------------------------------------------------

function drawTopo() {
  let seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const svg = $('#topo'), W = 1040, H = 680;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  let out = '';
  for (const [cx, cy, n] of [[860, 560, 22], [140, 90, 16], [620, 40, 8]]) {
    const ph = [...Array(5)].map(() => rnd() * 6.28), am = [...Array(5)].map(() => .05 + rnd() * .08);
    for (let k = 1; k <= n; k++) {
      const R = k * 26;
      let d = '';
      for (let a = 0; a <= 64; a++) {
        const th = a / 64 * 6.283;
        let r = R;
        for (let h = 0; h < 5; h++) r += R * am[h] * Math.sin((h + 2) * th + ph[h] + k * .15) / (h + 1);
        d += (a ? 'L' : 'M') + (cx + r * Math.cos(th)).toFixed(1) + ' ' + (cy + r * Math.sin(th) * .8).toFixed(1);
      }
      out += `<path d="${d}Z" fill="none" stroke="rgba(236,229,211,${k % 5 === 0 ? .075 : .04})" stroke-width="${k % 5 === 0 ? 1.2 : .8}"/>`;
    }
  }
  svg.innerHTML = out;
  document.addEventListener('pointermove', e => {
    const x = (e.clientX / innerWidth - .5) * -10, y = (e.clientY / innerHeight - .5) * -8;
    svg.style.transform = `translate(${x}px,${y}px)`;
  });
}

// ---- frame: navigation, step capsule, bottom bar -------------------------------------------------------------------

function frame() {
  const nav = $('#nav');
  nav.hidden = !NAV.includes(S.page);
  nav.innerHTML = [['home', 'home', 'nav_home'], ['storage', 'disk', 'nav_storage'], ['saves', 'save', 'nav_saves'], ['mods', 'puzzle', 'nav_mods'], ['cheats', 'spark', 'nav_cheats'], ['amiibos', 'figure', 'nav_amiibos'], ['prefs', 'gear', 'nav_settings']]
    .map(([p, icon, key]) => `<button data-go="${p}" class="${S.page === p ? 'on' : ''}">${use(icon)}${t(key)}</button>`).join('');
  nav.querySelectorAll('[data-go]').forEach(b => b.onclick = () => show(b.dataset.go));
  const n = WIZARD[S.page];
  $('#step').hidden = !n;
  if (n) {
    $('#stepn').textContent = n;
    $('#stepname').textContent = t(['', 'step_files', 'step_settings', 'step_build'][n]);
    $$('#step .dots b').forEach((b, i) => b.classList.toggle('on', i < n));
  }
}
function bar(html) {
  const b = $('#bar');
  b.classList.toggle('on', !!html);
  b.innerHTML = html || '';
}
function page(html, cls = '') {
  $('#pages').innerHTML = `<section class="page on ${cls}">${html}</section>`;
  return $('#pages .page');
}

function show(p) {
  closeMenu();
  S.page = p;
  frame();
  ({welcome, files, settings, build: buildPage, home, storage, saves: savesPage, mods: modsPage, cheats: cheatsPage, amiibos: amiibosPage, prefs})[p]();
}

// ---- first launch -----------------------------------------------------------------------------------------------

function welcome() {
  const rel = S.info.release, ok = S.info.root && S.info.python;
  page(`<div class="center">
    <svg class="emblem"><use href="#i-emblem"/></svg>
    <h1>${t('welcome_title')}</h1>
    <p class="sub">${t('welcome_sub')}</p>
    <button class="btn main" id="go" ${ok ? '' : 'disabled'}>${t('build')}</button>
    ${rel ? `<div class="ver">${t('builds_version', {v: `<b>${esc(short(rel))}</b>`})} · <b style="color:${TRACK_COLOUR[trackOf(rel)]}">${t('track_' + trackOf(rel))}</b></div>` : ''}
    ${ok ? '' : `<p class="sub" style="color:var(--red);margin-top:14px">${t('err_no_builder')}</p>`}
    <button class="small-link" id="have">${t('already_built')}</button>
    ${updateNote()}
    <p class="fan-notice">${t('fan_notice')}</p>
  </div>`, 'center-page');
  bar('');
  bindUpdate();
  $('#go').onclick = () => show('files');
  $('#have').onclick = addBuilt;
}

async function addBuilt() {
  const p = await invoke('pick_folder');
  if (!p) return;
  try {
    await invoke('add_install', {path: p});
    await loadInstalls();
    S.cur = p;
    show('home');
  } catch (e) {
    toast(errorText(e));
  }
}

// ---- step 1: the dumped game ---------------------------------------------------------------------------------

async function scanOnce() {
  if (S.scan || S.scanning) return;
  S.scanning = true;
  try {
    S.scan = await invoke('scan_files');
  } catch {
    S.scan = {exefs: [], romfs: []};
  }
  S.scanning = false;
  const W = S.wiz;
  W.exefs ??= S.scan.exefs[0] || null;
  W.romfs ??= S.scan.romfs[0] || null;
  if (S.page === 'files') show(S.page);
}
/** The found and picked dumps of one kind ('exefs' or 'romfs', which takes folders and images). */
function dumps(kind) {
  return [...S.wiz.extra, ...(S.scan?.[kind] || [])].filter(d => kind === 'exefs' ? d.kind === 'exefs' : d.kind !== 'exefs')
    .filter((d, i, a) => a.findIndex(g => g.path.toLowerCase() === d.path.toLowerCase()) === i);
}
function dumpRow(d, selected) {
  const what = d.kind === 'exefs' ? t('dump_exefs') : d.kind === 'romfs' ? t('dump_romfs_folder') : `${t('dump_romfs_image')} · ${gb(d.size)}`;
  return `<div class="r pickable ${selected ? 'sel' : ''}" data-path="${esc(d.path)}"><span class="pick"></span>
    <div class="grow"><div class="t"><span class="name">${esc(d.shown.split(/[\\/]/).pop())}</span> <small>${esc(what)}</small></div><div class="p mono">${esc(d.shown)}</div></div>
    <span class="tag wait">${t('checked_at_build')}</span></div>`;
}
function bindPick(listSel, list, onPick) {
  $$(listSel + ' .r.pickable').forEach(r => r.onclick = () => {
    onPick(list.find(f => f.path === r.dataset.path));
  });
}
function addExtra(d) {
  S.wiz.extra = [d, ...S.wiz.extra.filter(g => g.path !== d.path)];
}
/** Take a picked or dropped path: an ExeFS folder, a RomFS folder or image; anything else says so. */
async function takeDump(path) {
  const d = await invoke('classify', {path}).catch(() => null);
  if (!d) { toast(t('not_a_dump')); return false; }
  addExtra(d);
  if (d.kind === 'exefs') S.wiz.exefs = d; else S.wiz.romfs = d;
  return true;
}

function files() {
  const W = S.wiz, ok = S.info.root && S.info.python;
  scanOnce();
  const exefs = dumps('exefs'), romfs = dumps('romfs');
  const spinner = `<span class="spin" style="display:inline-block;vertical-align:-1px;margin-right:8px"></span>${t('looking')}`;
  const list = (items, sel) => items.length ? items.map(d => dumpRow(d, sel?.path === d.path)).join('')
    : `<div class="empty-note">${S.scanning ? spinner : t('dump_none')}</div>`;
  page(`<h1>${t('files_title')}</h1>
    <p class="sub">${t('dump_sub', {versions: S.info.supported_updates.join(', ')})}</p>
    <div class="r boxed">
      <div class="c ${ok ? 'green' : 'red'}">${use(ok ? 'check' : 'x')}</div>
      <div class="grow"><div class="t">${t('builder_for', {v: esc(short(S.info.release))})}</div><div class="p">${ok ? t('builder_ready') : t('err_no_builder')}</div></div>
    </div>
    <div class="sec">ExeFS <span class="aside"><button class="link" id="pickexefs">${t('browse')}</button></span></div>
    <div class="rows" id="exefs">${list(exefs, W.exefs)}</div>
    <div class="sec">RomFS <span class="aside"><button class="link" id="pickromfs">${t('browse_folder')}</button> · <button class="link" id="pickimage">${t('browse_image')}</button></span></div>
    <div class="rows" id="romfs">${list(romfs, W.romfs)}</div>
    <div class="r boxed help"><div class="grow"><div class="t">${t('dump_help_title')}</div><div class="p">${t('dump_help')}</div>
      <button class="link" id="nxdt">github.com/DarkMatterCore/nxdumptool</button></div></div>`);
  bar(`<span class="hint">${use('folder')}${t('drop_hint')}</span><span class="grow"></span>
    <button class="btn" id="back">${t('back')}</button><button class="btn main" id="next" ${W.exefs && W.romfs && ok ? '' : 'disabled'}>${t('next')}</button>`);
  bindPick('#exefs', exefs, d => { W.exefs = d; files(); });
  bindPick('#romfs', romfs, d => { W.romfs = d; files(); });
  const folder = async () => { const p = await invoke('pick_folder'); if (p && await takeDump(p)) files(); };
  $('#pickexefs').onclick = folder;
  $('#pickromfs').onclick = folder;
  $('#pickimage').onclick = async () => {
    const d = await invoke('pick_file').catch(() => null);
    if (d) { addExtra(d); W.romfs = d; files(); } else toast(t('not_a_dump'));
  };
  $('#nxdt').onclick = () => invoke('open_nxdumptool').catch(e => toast(errorText(e)));
  $('#back').onclick = () => show(S.installs.length ? 'home' : 'welcome');
  $('#next').onclick = () => show('settings');
}

// ---- step 2: settings -------------------------------------------------------------------------------------------

function defaultDest() {
  const dir = S.info.builds_dir, sep = dir.includes('\\') ? '\\' : '/';
  return dir + sep + trackOf(S.info.release);
}
async function settings() {
  const W = S.wiz;
  if (!W.dest) W.dest = defaultDest();
  W.destInfo = await invoke('dest_info', {path: W.dest});
  const gpus = S.info.gpus.join(' ').toUpperCase();
  const nvidia = gpus.includes('NVIDIA'), amd = gpus.includes('AMD') || gpus.includes('RADEON');
  const D = W.destInfo, fw = NEED_FONTS.includes(W.lang);
  const destNote = D.occupied ? `<div class="p warn">${t('dest_occupied')}</div>`
    : D.is_install ? `<div class="p">${t('dest_is_install')}</div>` : '';
  page(`<h1>${t('settings_title')}</h1>
    <div class="sec">${t('upscaling')}</div>
    <div class="rows">
      <div class="r"><div class="grow"><div class="t">NVIDIA DLSS ${nvidia ? `<span class="tag plain small">${t('your_gpu')}</span>` : ''}</div><div class="p">${t('dlss_desc')}</div></div><button class="toggle ${W.dlss ? 'on' : ''}" id="dlss" aria-label="NVIDIA DLSS"></button></div>
      <div class="r"><div class="grow"><div class="t">AMD FSR 4 ${amd ? `<span class="tag plain small">${t('your_gpu')}</span>` : ''}</div><div class="p">${t('fsr_desc')}</div></div><button class="toggle ${W.fsr ? 'on' : ''}" id="fsr" aria-label="AMD FSR 4"></button></div>
    </div>
    <div class="sec">${t('install')}</div>
    <div class="rows">
      <div class="r"><div class="grow"><div class="t">${t('language')}</div><div class="p">${t('language_desc')}</div></div><button class="sel-box" id="lang">${esc(langName(W.lang))}${use('chev')}</button></div>
      ${fw ? `<div class="r"><div class="grow"><div class="t">${t('fonts')}</div><div class="p ${W.fonts ? 'mono' : ''}">${W.fonts ? esc(W.fonts) : t('fonts_desc')}</div></div>${W.fonts ? `<button class="link" id="fwclear">${t('fonts_noto')}</button>` : ''}<button class="iconbtn" id="fw" aria-label="${t('fonts')}">${use('folder')}</button></div>` : ''}
      <div class="r"><div class="grow"><div class="t">${t('build_folder')}</div><div class="p mono">${esc(D.shown)}</div>
        <div class="p">${t('space_line', {free: D.free != null ? gb(D.free) : '?'})}</div>${destNote}</div><button class="iconbtn" id="dest" aria-label="${t('build_folder')}">${use('folder')}</button></div>
    </div>`);
  const enough = D.free == null || D.free > 36e9;
  bar(`<span class="hint ${enough ? '' : 'warn'}">${use('disk')}${enough ? t('needs_space') : t('low_space')}</span><span class="grow"></span>
    <button class="btn" id="back">${t('back')}</button><button class="btn main" id="go" ${D.occupied ? 'disabled' : ''}>${use('dl')}${t('build')}</button>`);
  $('#dlss').onclick = () => { W.dlss = !W.dlss; $('#dlss').classList.toggle('on', W.dlss); };
  $('#fsr').onclick = () => { W.fsr = !W.fsr; $('#fsr').classList.toggle('on', W.fsr); };
  $('#lang').onclick = e => menu(e.currentTarget, GAME_LANGUAGES.map(c => ({label: langName(c), value: c, on: c === W.lang})), v => { W.lang = v; settings(); });
  if (fw) $('#fw').onclick = async () => { const p = await invoke('pick_folder'); if (p) { W.fonts = p; settings(); } };
  if ($('#fwclear')) $('#fwclear').onclick = () => { W.fonts = null; settings(); };
  $('#dest').onclick = async () => { const p = await invoke('pick_folder'); if (p) { W.dest = p; settings(); } };
  $('#back').onclick = () => show('files');
  $('#go').onclick = () => startBuild({
    dest: W.dest, exefs: W.exefs.path, romfs: W.romfs.path, lang: W.lang,
    fonts: fw ? W.fonts : null, dlss: W.dlss, fsr: W.fsr,
  });
}

// ---- step 3: the build ------------------------------------------------------------------------------------------

function freshBuild(options) {
  return {options, running: true, steps: {}, order: [], result: null, errors: [], errorIds: [], warnings: [], lines: [], started: Date.now(), elapsed: 0, showLog: false, release: S.info.release};
}
async function startBuild(options) {
  S.b = freshBuild(options);
  try {
    await invoke('start_build', {options});
  } catch (e) {
    S.b.running = false;
    S.b.result = 'failed';
    S.b.errors.push(errorText(e));
  }
  await loadInstalls();
  show('build');
}
function onEvent(e) {
  const b = S.b;
  if (!b) return;
  const st = id => (b.steps[id] ??= {state: 'pending', frac: 0, seconds: 0});
  switch (e.type) {
    case 'start':
      b.order = e.steps || [];
      b.release = e.release || b.release;
      b.log = e.log;
      break;
    case 'step': {
      const s = st(e.step);
      s.state = e.state;
      if (e.state === 'done') { s.frac = 1; s.seconds = e.seconds || 0; }
      if (e.state === 'skipped') s.frac = 1;
      if (e.state === 'started') { s.frac = 0; s.phase = null; }
      break;
    }
    case 'progress': {
      const s = st(e.step);
      s.phase = e.phase;
      s.amount = e.total ? amount(e) : '';
      if (e.total) s.frac = Math.min(1, (e.done || 0) / e.total);
      break;
    }
    case 'warning':
      b.warnings.push(cat(e.id, e.params));
      break;
    case 'error':
      b.errors.push(cat(e.id, e.params));
      b.errorIds.push(e.id);
      if (e.step) st(e.step).state = 'failed';
      break;
    case 'end':
      b.result = e.result;
      break;
  }
  b.lines.push(describe(e));
  if (S.page === 'build') drawBuild();
}
function amount(e) {
  if (e.unit === 'bytes') return cat('ui.amount_bytes', {done: (e.done / 1e9).toFixed(1), total: (e.total / 1e9).toFixed(1)});
  const id = `ui.amount_${e.unit}`;
  return cat(S.cat[id] ? id : 'ui.amount_other', {done: e.done || 0, total: e.total, unit: e.unit || ''});
}
function describe(e) {
  if (e.type === 'step') return `${cat('step.' + e.step)}: ${cat('ui.state_' + e.state)}${e.seconds != null ? ` (${e.seconds} s)` : ''}`;
  if (e.type === 'progress') return `${cat(`phase.${e.step}.${e.phase}`)}${e.total ? '  ' + amount(e) : ''}`;
  if (e.type === 'warning' || e.type === 'error') return `${cat('ui.log_' + e.type)}: ${cat(e.id, e.params)}`;
  if (e.type === 'end') return `${cat('ui.log_end')}: ${cat('ui.result_' + e.result)}`;
  if (e.type === 'space') return cat('ui.log_space', {need: (e.need / 1e9).toFixed(1), free: (e.free / 1e9).toFixed(1)});
  return '';
}
function percent() {
  const b = S.b, ids = b.order.length ? b.order : Object.keys(WEIGHT);
  let total = 0, done = 0;
  for (const id of ids) {
    const w = WEIGHT[id] ?? 1, s = b.steps[id];
    total += w;
    if (s) done += w * (s.state === 'done' || s.state === 'skipped' ? 1 : s.frac || 0);
  }
  return b.result === 'ok' ? 100 : Math.min(99, Math.round(100 * done / (total || 1)));
}
function groupState(g) {
  const b = S.b, ss = g.steps.filter(id => !b.order.length || b.order.includes(id)).map(id => [id, b.steps[id]]);
  if (ss.some(([, s]) => s?.state === 'failed')) return {state: 'fail'};
  const finished = ss.every(([, s]) => s && (s.state === 'done' || s.state === 'skipped'));
  if (finished && ss.length) return {state: 'ok', seconds: ss.reduce((a, [, s]) => a + (s.seconds || 0), 0)};
  const run = ss.find(([, s]) => s?.state === 'started');
  if (run || ss.some(([, s]) => s && s.state !== 'pending')) {
    const tw = ss.reduce((a, [id]) => a + (WEIGHT[id] ?? 1), 0);
    const dw = ss.reduce((a, [id, s]) => a + (WEIGHT[id] ?? 1) * (s ? (s.state === 'done' || s.state === 'skipped' ? 1 : s.frac || 0) : 0), 0);
    const s = run?.[1];
    return {state: 'run', frac: dw / (tw || 1), phase: s?.phase ? cat(`phase.${run[0]}.${s.phase}`) + (s.amount ? ' · ' + s.amount : '') : cat('step.' + (run?.[0] || ''))};
  }
  return {state: 'wait'};
}
function buildPage() {
  if (!S.b) return show('home');
  page(`<div class="bh"><h1>${t('building', {v: esc(short(S.b.release))})}</h1><span class="pct" id="pct"></span></div>
    <div class="line big" id="bigline"><b></b></div>
    <div id="groups" style="margin-top:12px"></div>
    <div id="problem"></div><div class="log" id="buildlog" hidden></div>`);
  drawBuild();
}
function drawBuild() {
  const b = S.b, pct = percent();
  $('#pct').textContent = pct + '%';
  $('#bigline b').style.width = pct + '%';
  $('#bigline').classList.toggle('done', b.result === 'ok');
  $('#groups').innerHTML = GROUPS.map(g => {
    const s = groupState(g);
    const icon = s.state === 'ok' ? `<span class="c small green draw">${use('check')}</span>`
      : s.state === 'run' ? (b.running ? `<span class="c small" style="color:var(--blue)"><span class="spin" style="width:16px;height:16px"></span></span>` : `<span class="c small grey"></span>`)
      : s.state === 'fail' ? `<span class="c small red">${use('x')}</span>` : `<span class="c small grey"></span>`;
    const status = s.state === 'ok' ? t('done') : s.state === 'run' ? Math.round(s.frac * 100) + '%' : s.state === 'fail' ? t('failed') : '';
    const time = s.state === 'ok' ? clock(s.seconds) : '';
    const phase = s.state === 'run' && s.phase && b.running ? `<span class="ph">${esc(s.phase)}</span>` : '';
    return `<div class="srow ${s.state === 'wait' ? 'wait' : ''} ${s.state === 'fail' ? 'fail' : ''}">${icon}<span class="n">${t(g.key)}</span><span class="s">${status}</span><span class="d">${time}</span>${phase}</div>`;
  }).join('');
  const problems = [...b.errors];
  $('#problem').innerHTML = problems.length && !b.running ? `<div class="problem">${problems.map(esc).join('<br>')}</div>` : '';
  const log = $('#buildlog');
  log.hidden = !b.showLog;
  if (b.showLog) {
    log.textContent = b.lines.filter(Boolean).slice(-300).join('\n');
    log.scrollTop = log.scrollHeight;
  }
  const hint = b.running ? t('elapsed', {time: clock(b.elapsed)}) : b.result === 'ok' ? t('build_done') : b.result === 'cancelled' ? t('build_cancelled') : t('build_failed');
  const acts = b.running ? `<button class="btn" id="cancel">${t('cancel')}</button>`
    : b.result === 'ok' ? `<button class="btn main" id="tohome">${use('play')}${t('play')}</button>`
    : b.errorIds.some(id => NEEDS_WIZARD.includes(id)) ? `<button class="btn" id="tohome">${t('later')}</button><button class="btn main" id="pickfiles">${t('pick_files')}</button>`
    : `<button class="btn" id="tohome">${t('later')}</button><button class="btn main" id="again">${t('resume')}</button>`;
  bar(`<span class="hint">${esc(hint)}</span><span class="grow"></span><button class="btn" id="showlog">${use('log')}${t('log')}</button>${acts}`);
  $('#showlog').onclick = () => { b.showLog = !b.showLog; drawBuild(); };
  if ($('#cancel')) $('#cancel').onclick = askCancel;
  if ($('#tohome')) $('#tohome').onclick = () => { if (b.result === 'ok') S.cur = b.options.dest; show('home'); };
  if ($('#again')) $('#again').onclick = () => startBuild(b.options);
  if ($('#pickfiles')) $('#pickfiles').onclick = () => { S.wiz.dest = b.options.dest; S.wiz.dlss = b.options.dlss; S.wiz.fsr = b.options.fsr; show('files'); };
}
async function askCancel() {
  if (await confirmDialog({title: t('cancel_title'), text: cat('ui.confirm_cancel'), ok: t('stop_build'), cancel: t('keep_building'), danger: true})) {
    try { await invoke('cancel_build'); } catch (e) { toast(errorText(e)); }
  }
}

// ---- home -------------------------------------------------------------------------------------------------------

async function loadInstalls() {
  S.installs = await invoke('installs');
  const cfg = S.info.config = (await invoke('app_info')).config;
  if (!S.installs.some(i => i.path === S.cur)) S.cur = cfg.default && S.installs.some(i => i.path === cfg.default) ? cfg.default : (S.installs.find(i => i.ready) || S.installs[0])?.path || null;
}
const current = () => S.installs.find(i => i.path === S.cur);

// ---- save profiles ----------------------------------------------------------------------------------------------
// Each build has its main profile (its own profile folder) and the ones made here (src/profiles.rs). Play, the Saves
// page and the play time follow the chosen one.

const profName = p => p ? p.name || t('profile_main') : '…';
const chosen = () => S.profiles?.find(p => p.selected);
function loadProfiles(i, again) {
  if (!again && S.profFor === i.path) return;
  if (!again) S.profiles = null;
  S.profFor = i.path;
  invoke('profiles_list', {path: i.path}).then(l => {
    if (S.profFor !== i.path) return;
    S.profiles = l;
    if (S.page === 'home' || S.page === 'saves') show(S.page);
  }).catch(e => toast(errorText(e)));
}
function profileMenu(anchor, i, after) {
  menu(anchor, [...(S.profiles || []).map(p => ({label: profName(p), small: p.playtime ? hours(p.playtime) : '', value: p.id, on: p.selected})),
    {label: t('profiles_manage'), value: '\u0000manage'}], async id => {
    if (id === '\u0000manage') return show('saves');
    try {
      await invoke('profile_select', {path: i.path, id});
      S.profiles.forEach(p => p.selected = p.id === id);
      S.savesFor = null;
      after();
    } catch (e) {
      toast(errorText(e));
    }
  });
}

function home() {
  const i = current();
  if (!i) return welcome();
  loadProfiles(i);
  const prof = chosen();
  const tracks = [...new Set(S.installs.map(x => x.track))];
  const playtime = prof ? prof.playtime : i.playtime;
  const details = [i.built ? t('built_when', {when: when(i.built)}) : null, i.lang ? langName(i.lang) : null, ...i.upscalers, playtime ? hours(playtime) : null].filter(Boolean);
  page(`<div class="center home">
    <h1>Horimist</h1>
    <p class="sub">${t('tagline')}</p>
    <div class="glass dock">
      <button class="f" id="track"><small>${t('track')}</small><span><i class="dot" style="background:${TRACK_COLOUR[i.track]}"></i>${t('track_' + i.track)}${use('chev')}</span></button>
      <div class="sep"></div>
      <button class="f" id="version"><small>${t('version')}</small><span>${esc(short(i.release))}${use('chev')}</span></button>
      <div class="sep"></div>
      <button class="f" id="profile"><small>${t('profile')}</small><span class="pname">${esc(profName(prof))}${use('chev')}</span></button>
      ${i.ready ? `<button class="btn main" id="playgame">${use('play')}<span>${t('play')}</span></button>` : `<button class="btn main" id="resume">${t('resume_build')}</button>`}
    </div>
    <div class="under">${esc(details.join(' · '))}</div>
    ${updateNote()}
  </div>`, 'center-page');
  bar('');
  bindUpdate();
  $('#track').onclick = e => menu(e.currentTarget, tracks.map(tr => ({label: t('track_' + tr), value: tr, on: tr === i.track})), tr => {
    S.cur = S.installs.find(x => x.track === tr && x.ready)?.path || S.installs.find(x => x.track === tr).path;
    home();
  });
  $('#version').onclick = e => menu(e.currentTarget, S.installs.filter(x => x.track === i.track).map(x => ({label: short(x.release), small: x.shown, value: x.path, on: x.path === i.path})), p => { S.cur = p; home(); });
  $('#profile').onclick = e => S.profiles && profileMenu(e.currentTarget, i, home);
  if (i.ready && !(S.info.config.offered || []).includes(i.path) && !S.offering) offerSettings(i);
  if ($('#playgame')) $('#playgame').onclick = async e => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.querySelector('span').textContent = t('starting');
    try {
      await invoke('play', {path: i.path});
    } catch (err) {
      toast(errorText(err));
    }
    setTimeout(() => { btn.disabled = false; btn.querySelector('span').textContent = t('play'); }, 2500);
  };
  // The upscalers the build already has are downloaded again by a resume, not dropped.
  if ($('#resume')) $('#resume').onclick = () => startBuild({dest: i.path, dlss: i.upscalers.some(u => /DLSS/.test(u)), fsr: i.upscalers.some(u => /FSR/.test(u))});
}

// ---- storage ----------------------------------------------------------------------------------------------------

async function sizeOf(path) {
  if (S.sizes[path] || S.sizes[path] === 0) return;
  S.sizes[path] = 0;
  try {
    S.sizes[path] = await invoke('storage', {path});
  } catch {
    S.sizes[path] = null;
  }
  if (S.page === 'storage') storage();
}
function storage() {
  S.sizeSel ??= S.cur;
  S.installs.forEach(i => sizeOf(i.path));
  const sel = S.sizes[S.sizeSel], cfg = S.info.config;
  const meter = sel ? (() => {
    const disk = sel.total + (sel.free || 0) || 1, game = sel.total - sel.shaders - sel.kit - sel.mod_files;
    return `<div class="meter"><i style="width:${100 * game / disk}%;background:var(--ink)"></i><i style="width:${100 * sel.shaders / disk}%;background:var(--gold)"></i><i style="width:${100 * (sel.kit + sel.mod_files) / disk}%;background:var(--grey)"></i></div>
      <div class="legend"><span><i class="dot" style="background:var(--ink)"></i>${t('st_game', {n: gb(game)})}</span><span><i class="dot" style="background:var(--gold)"></i>${t('st_shaders', {n: gb(sel.shaders)})}</span><span><i class="dot" style="background:var(--grey)"></i>${t('st_kit', {n: gb(sel.kit + sel.mod_files)})}</span>${sel.free != null ? `<span class="free">${t('st_free', {n: gb(sel.free)})}</span>` : ''}</div>`;
  })() : `<div class="meter"></div><div class="legend"><span>${t('measuring')}</span></div>`;
  page(`<div class="head"><h1>${t('storage_title')}</h1></div>${meter}
    <div class="sec">${t('builds')}</div>
    <div class="rows" id="list">${S.installs.length ? S.installs.map(i => {
      const sz = S.sizes[i.path];
      const def = cfg.default ? cfg.default === i.path : i.path === S.installs[0].path;
      return `<div class="r pickable ${i.path === S.sizeSel ? 'sel' : ''}" data-path="${esc(i.path)}"><span class="pick"></span>
        <div class="grow"><div class="t"><i class="dot" style="background:${TRACK_COLOUR[i.track]}"></i>${t('track_' + i.track)} · ${esc(short(i.release))} ${def ? `<small>${t('default')}</small>` : ''}${i.ready ? '' : ` <small style="color:var(--amber)">${t('unfinished')}</small>`}</div><div class="p mono">${esc(i.shown)}</div></div>
        <span class="size">${sz ? gb(sz.total) : sz === null ? '?' : '<span class="spin" style="display:inline-block"></span>'}</span>
        <button class="iconbtn" data-open="${esc(i.path)}" aria-label="${t('open_folder')}">${use('folder')}</button>
        <button class="iconbtn" data-more="${esc(i.path)}" aria-label="${t('more')}">${use('more')}</button></div>`;
    }).join('') : `<div class="empty-note">${t('no_builds')}</div>`}</div>`);
  bar(`<span class="hint">${use('folder')}${t('builds_go', {path: esc(S.info.builds_dir_shown || S.info.builds_dir)})}</span><span class="grow"></span>
    <button class="btn" id="chg">${t('change')}</button><button class="btn" id="new">${t('build_another')}</button>`);
  $$('#list .r.pickable').forEach(r => r.onclick = e => { if (e.target.closest('button')) return; S.sizeSel = r.dataset.path; storage(); });
  $$('[data-open]').forEach(b => b.onclick = () => invoke('open_folder', {path: b.dataset.open}));
  $$('[data-more]').forEach(b => b.onclick = e => menu(e.currentTarget, [{label: t('make_default'), value: 'default'}, {label: t('remove_build'), value: 'remove'}], v => buildAction(v, b.dataset.more)));
  $('#chg').onclick = async () => {
    const p = await invoke('pick_folder');
    if (p) { cfg.builds_dir = p; await invoke('set_config', {config: cfg}); S.info.builds_dir = p; S.info.builds_dir_shown = await invoke('shown', {path: p}); storage(); }
  };
  $('#new').onclick = () => { S.wiz.dest = ''; show('files'); };
}
async function buildAction(v, path) {
  const cfg = S.info.config;
  if (v === 'default') {
    cfg.default = path;
    await invoke('set_config', {config: cfg});
    S.cur = path;
    return storage();
  }
  const i = S.installs.find(x => x.path === path);
  if (!await confirmDialog({title: t('remove_title'), text: t('remove_text', {path: i.shown}), ok: t('remove'), danger: true})) return;
  try {
    const saved = await invoke('backup_now', {path}).catch(() => null);
    await invoke('remove_install', {path});
    delete S.sizes[path];
    await loadInstalls();
    toast(saved ? t('removed_saved', {path: saved}) : t('removed'));
  } catch (e) {
    toast(errorText(e));
  }
  S.installs.length ? storage() : show('welcome');
}

// ---- saves ------------------------------------------------------------------------------------------------------

// Play statistics of a profile (Saves page): from playtime.txt's total and playtime-sessions.txt's lines, which the
// game writes from 1.0.0-rc1 on (runtime/playtime.c). Days are the PC's local days.
function statsBlock(s) {
  const ses = s.sessions || [];
  const total = s.playtime || 0;
  if (!ses.length) return total ? `<div class="sec">${t('stats')}</div><div class="empty-note">${t('stats_none')}</div>` : '';
  const dur = d => d >= 3600 ? t('dur_h', {h: Math.floor(d / 3600), m: String(Math.floor(d / 60) % 60).padStart(2, '0')}) : t('dur_m', {m: Math.max(1, Math.round(d / 60))});
  const secs = ses.map(x => x[1]);
  const longest = ses.reduce((a, b) => b[1] > a[1] ? b : a);
  const last = ses[ses.length - 1];
  const day = d => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x.getTime(); };
  const today = day(Date.now());
  const days = [...Array(14)].map((_, n) => ({at: today - (13 - n) * 864e5, s: 0}));
  for (const [st, d] of ses) {
    const k = days.find(x => x.at === day(st * 1000));
    if (k) k.s += d;
  }
  const most = Math.max(...days.map(x => x.s), 1);
  const fmt = new Intl.DateTimeFormat(document.documentElement.lang || undefined, {weekday: 'narrow'});
  const tip = new Intl.DateTimeFormat(document.documentElement.lang || undefined, {weekday: 'long', day: 'numeric', month: 'long'});
  const week = days.slice(7).reduce((a, x) => a + x.s, 0);
  const tiles = [[t('stats_total'), total >= 60 ? dur(total) : '—'], [t('stats_week'), week ? dur(week) : '—'],
    [t('stats_sessions'), String(ses.length)], [t('stats_average'), dur(secs.reduce((a, b) => a + b, 0) / ses.length)],
    [t('stats_longest'), dur(longest[1])]];
  return `<div class="sec">${t('stats')} <span class="aside">${t('stats_last', {when: when(last[0]), dur: dur(last[1])})}</span></div>
    <div class="stats"><div class="tiles">${tiles.map(([k, v]) => `<div class="tile"><div class="v">${esc(v)}</div><div class="k">${esc(k)}</div></div>`).join('')}</div>
    <div class="days" role="img" aria-label="${esc(t('stats_days'))}">${days.map(x => `<div class="day ${x.at === today ? 'now' : ''}" title="${esc(tip.format(x.at) + (x.s ? ' · ' + dur(x.s) : ''))}">
      <div class="col"><i style="height:${x.s ? Math.max(4, Math.round(x.s / most * 100)) : 0}%"></i></div><span>${esc(fmt.format(x.at))}</span></div>`).join('')}</div>
    <div class="days-note">${t('stats_days')}</div></div>`;
}

async function savesPage() {
  const i = current();
  if (!i) return welcome();
  loadProfiles(i);
  const prof = chosen();
  const key = i.path + '|' + (prof?.id || '');
  if (prof && S.savesFor !== key) {
    S.saves = null;
    S.savesFor = key;
    invoke('saves', {path: i.path, profile: prof.id}).then(s => { if (S.savesFor === key) { S.saves = s; if (S.page === 'saves') savesPage(); } })
      .catch(e => toast(errorText(e)));
  }
  const s = prof && S.savesFor === key ? S.saves : null;
  page(`<div class="head"><h1>${t('saves_title')}</h1><span class="grow"></span><button class="sel-box" id="whose">${esc(profName(prof))}${use('chev')}</button><button class="sel-box" id="which"><i class="dot" style="background:${TRACK_COLOUR[i.track]}"></i>${t('track_' + i.track)} · ${esc(short(i.release))}${use('chev')}</button></div>
    <div class="sec">${t('slots')} <span class="aside">${s?.playtime ? hours(s.playtime) : ''}</span></div>
    <div class="slots">${s ? s.slots.map(sl => `<div class="slot"><div class="thumb ${sl.saved ? '' : 'empty'}" ${sl.picture ? `style="background-image:url('${sl.picture}')"` : ''}>${sl.saved ? '' : t('empty')}</div>
      <div class="n" ${sl.saved ? '' : 'style="color:var(--ink3)"'}>${t('slot_n', {n: sl.index + 1})}</div><div class="w">${sl.saved ? esc(when(sl.saved)) : ''}</div></div>`).join('')
      : `<div class="empty-note" style="grid-column:1/-1"><span class="spin" style="display:inline-block;vertical-align:-1px;margin-right:8px"></span>${t('reading')}</div>`}</div>
    ${s ? statsBlock(s) : ''}
    <div class="sec">${t('auto_backups')} <span class="aside">${t('auto_backups_note')}</span></div>
    <div class="rows" id="backups">${s ? (s.backups.length ? s.backups.map(bk => `<div class="r"><div class="grow"><div class="t">${esc(bk.time ? when(bk.time, true) : bk.name)}</div></div><button class="btn quiet" data-restore="${esc(bk.name)}">${t('restore')}</button></div>`).join('')
      : `<div class="empty-note">${t('no_backups')}</div>`) : ''}</div>
    <div class="sec">${t('profiles')} <span class="aside">${t('profiles_note')}</span></div>
    <div class="rows">${(S.profiles || []).map(p => `<div class="r ${p.selected ? 'sel' : ''}">
        <div class="grow"><div class="t"><span class="name">${esc(profName(p))}</span>${p.main && p.name ? `<small>${t('profile_main_tag')}</small>` : ''}${p.selected ? `<small class="gold">${t('profile_in_use')}</small>` : ''}</div>
        <div class="p">${[p.saved ? t('last_save', {when: when(p.saved)}) : t('no_save_yet'), p.playtime ? hours(p.playtime) : ''].filter(Boolean).join(' · ')}</div></div>
        ${p.selected ? '' : `<button class="btn quiet" data-use="${esc(p.id)}">${t('profile_use')}</button>`}
        <button class="btn quiet" data-ren="${esc(p.id)}">${t('rename')}</button>
        ${p.main ? '' : `<button class="btn quiet warn" data-del="${esc(p.id)}">${t('remove')}</button>`}</div>`).join('')}
      <div class="r"><button class="btn" id="newprof">${t('profile_new')}</button></div></div>`);
  bar(`<span class="hint">${t('close_game_first')}</span><span class="grow"></span>
    <button class="btn" id="open" ${s?.folder ? '' : 'disabled'}>${use('folder')}${t('open_folder')}</button><button class="btn main" id="backup" ${s?.folder ? '' : 'disabled'}>${t('back_up_now')}</button>`);
  $('#which').onclick = e => menu(e.currentTarget, S.installs.map(x => ({label: `${t('track_' + x.track)} · ${short(x.release)}`, small: x.shown, value: x.path, on: x.path === i.path})), p => { S.cur = p; savesPage(); });
  $('#whose').onclick = e => S.profiles && profileMenu(e.currentTarget, i, savesPage);
  const again = () => { S.savesFor = null; loadProfiles(i, true); };
  const nameTaken = e => String(e) === 'profile_exists' ? t('profile_exists') : errorText(e);
  $('#newprof').onclick = async () => {
    const name = await promptDialog({title: t('profile_new'), text: t('profile_new_text'), ok: t('create')});
    if (!name) return;
    try {
      const id = await invoke('profile_create', {path: i.path, name});
      await invoke('profile_select', {path: i.path, id});
      toast(t('profile_created', {name}));
    } catch (e) {
      toast(nameTaken(e));
    }
    again();
  };
  $$('[data-use]').forEach(b => b.onclick = async () => {
    try { await invoke('profile_select', {path: i.path, id: b.dataset.use}); } catch (e) { toast(errorText(e)); }
    again();
  });
  $$('[data-ren]').forEach(b => b.onclick = async () => {
    const p = S.profiles.find(x => x.id === b.dataset.ren);
    const name = await promptDialog({title: t('profile_rename'), value: profName(p), ok: t('rename')});
    if (!name) return;
    try { await invoke('profile_rename', {path: i.path, id: p.id, name}); } catch (e) { toast(nameTaken(e)); }
    again();
  });
  $$('[data-del]').forEach(b => b.onclick = async () => {
    const p = S.profiles.find(x => x.id === b.dataset.del);
    if (!await confirmDialog({title: t('profile_rm_title', {name: profName(p)}), text: t('profile_rm_text'), ok: t('remove'), danger: true})) return;
    try {
      await invoke('profile_remove', {path: i.path, id: p.id});
      toast(t('profile_removed', {name: profName(p)}));
    } catch (e) {
      toast(errorText(e));
    }
    again();
  });
  $$('[data-restore]').forEach(b => b.onclick = async () => {
    const name = b.dataset.restore, bk = s.backups.find(x => x.name === name);
    if (!await confirmDialog({title: t('restore_title'), text: t('restore_text', {when: bk.time ? when(bk.time, true) : name}), ok: t('restore')})) return;
    try {
      const safety = await invoke('restore_backup', {path: i.path, profile: prof.id, name});
      toast(t('restored', {path: safety}));
      S.savesFor = null;
      savesPage();
    } catch (e) {
      toast(errorText(e));
    }
  });
  $('#open').onclick = () => invoke('open_folder', {path: s.folder});
  $('#backup').onclick = async () => {
    try { toast(t('backed_up', {path: await invoke('backup_now', {path: i.path, profile: prof.id, name: prof.name})})); } catch (e) { toast(errorText(e)); }
  };
}

// ---- mods -----------------------------------------------------------------------------------------------------
// The mods folder of the current build (src/mods.rs): drop a mod's folder or .zip to add it, switch it on or off,
// remove it to the Recycle Bin. The load order stays the in-game Mods tab's.

const size = n => n < 1e5 ? '< ' + t('mb', {n: (0.1).toLocaleString(S.lang)}) : n < 1e9 ? t('mb', {n: Math.max(0.1, n / 1e6).toLocaleString(S.lang, {maximumFractionDigits: n < 1e7 ? 1 : 0})}) : gb(n);
async function modsPage() {
  const i = current();
  if (!i) return welcome();
  if (S.modsFor !== i.path) {
    S.mods = null;
    S.modsFor = i.path;
    invoke('mods_list', {path: i.path}).then(m => { if (S.modsFor === i.path) { S.mods = m; if (S.page === 'mods') modsPage(); } })
      .catch(e => toast(errorText(e)));
  }
  const m = S.mods;
  const kinds = mod => mod.parts.length ? mod.parts.map(p => t('part_' + p)).join(' · ') : t('part_none');
  page(`<div class="head"><h1>${t('mods_title')}</h1><span class="grow"></span><button class="sel-box" id="which"><i class="dot" style="background:${TRACK_COLOUR[i.track]}"></i>${t('track_' + i.track)} · ${esc(short(i.release))}${use('chev')}</button></div>
    <div class="dropzone" id="modsdrop">${use('dl')}<div><div class="t">${t('mods_drop')}</div><div class="p">${t('mods_drop_desc')}</div></div><span class="grow"></span><button class="btn quiet" id="pickmod">${t('mods_pick')}</button></div>
    <div class="sec">${t('mods_installed')} <span class="aside">${m ? t('mods_count', {n: m.mods.length, on: m.mods.filter(x => x.enabled).length}) : ''}</span></div>
    <div class="rows">${m ? (m.mods.length ? m.mods.map(x => `<div class="r ${x.enabled ? '' : 'dim'}">
        <div class="grow"><div class="t"><span class="name">${esc(x.name)}</span><small>${size(x.size)}</small></div><div class="p ${x.parts.length ? '' : 'warn'}">${kinds(x)}</div></div>
        <button class="toggle ${x.enabled ? 'on' : ''}" data-on="${esc(x.name)}" aria-label="${t('mods_switch', {name: esc(x.name)})}"></button>
        <button class="btn quiet warn" data-rm="${esc(x.name)}">${t('remove')}</button></div>`).join('')
      : `<div class="empty-note">${t('mods_none')}</div>`)
      : `<div class="empty-note"><span class="spin" style="display:inline-block;vertical-align:-1px;margin-right:8px"></span>${t('reading')}</div>`}</div>`);
  bar(`<span class="hint">${t('mods_hint')}</span><span class="grow"></span>
    <button class="btn" id="open" ${m ? '' : 'disabled'}>${use('folder')}${t('open_folder')}</button>`);
  $('#which').onclick = e => menu(e.currentTarget, S.installs.map(x => ({label: `${t('track_' + x.track)} · ${short(x.release)}`, small: x.shown, value: x.path, on: x.path === i.path})), p => { S.cur = p; modsPage(); });
  $('#pickmod').onclick = async () => {
    const p = await invoke('pick_folder').catch(() => null);
    if (p) addMods([p]);
  };
  $('#open').onclick = () => invoke('open_folder', {path: m.folder}).catch(() => invoke('open_folder', {path: i.path}));
  const refresh = () => { S.modsFor = null; modsPage(); };
  $$('[data-on]').forEach(b => b.onclick = async () => {
    const name = b.dataset.on, on = !b.classList.contains('on');
    try {
      await invoke('mods_enable', {path: i.path, name, on});
      b.classList.toggle('on', on);
      b.closest('.r').classList.toggle('dim', !on);
      m.mods.find(x => x.name === name).enabled = on;
    } catch (e) {
      toast(errorText(e));
    }
  });
  $$('[data-rm]').forEach(b => b.onclick = async () => {
    const name = b.dataset.rm;
    if (!await confirmDialog({title: t('mods_rm_title', {name}), text: t('mods_rm_text'), ok: t('remove'), danger: true})) return;
    try {
      await invoke('mods_remove', {path: i.path, name});
      toast(t('mods_removed', {name}));
    } catch (e) {
      toast(errorText(e));
    }
    refresh();
  });
}

async function addMods(paths) {
  const i = current();
  $('#modsdrop')?.classList.remove('over');
  if (!i || !paths.length) return;
  $('#modsdrop')?.classList.add('busy');
  try {
    const r = await invoke('mods_add', {path: i.path, paths});
    const why = ([name, e]) => {
      const [id, arg] = String(e).split(/:(.*)/s);
      const key = {not_mod: 'mods_not_mod', archive_unsupported: 'mods_archive', exists: 'mods_exists', already_there: 'mods_there', bad_archive: 'mods_bad_zip', bad_name: 'mods_bad_name'}[id];
      return key ? t(key, {name, other: arg || name}) : `${name}: ${errorText(e)}`;
    };
    const lines = [r.added.length ? t('mods_added', {n: r.added.length, names: r.added.join(', ')}) : '', ...r.refused.map(why)].filter(Boolean);
    toast(lines.join(' · '));
  } catch (e) {
    toast(errorText(e));
  }
  S.modsFor = null;
  if (S.page === 'mods') modsPage();
}

// ---- cheats ---------------------------------------------------------------------------------------------------
// The cheats of the current build's enabled mods (src/cheats.rs), grouped by mod in the game's order, with the same
// switches as the in-game Cheats tab. A dropped .txt becomes a mod of its own.

async function cheatsPage() {
  const i = current();
  if (!i) return welcome();
  if (S.cheatsFor !== i.path) {
    S.cheats = null;
    S.cheatsFor = i.path;
    invoke('cheats_list', {path: i.path}).then(c => { if (S.cheatsFor === i.path) { S.cheats = c; if (S.page === 'cheats') cheatsPage(); } })
      .catch(e => toast(errorText(e)));
  }
  const c = S.cheats;
  const count = c ? c.mods.reduce((n, m) => n + m.cheats.filter(x => !['heading', 'master'].includes(x.kind)).length, 0) : 0;
  const on = c ? c.mods.reduce((n, m) => n + m.cheats.filter(x => x.on && x.kind !== 'master').length, 0) : 0;
  const row = x => {
    if (x.kind === 'heading') return `<div class="cheat-head">${esc(x.name)}</div>`;
    const off = x.kind === 'unsupported' || x.kind === 'restore';
    const note = x.kind === 'master' ? t('cheat_master') : x.kind === 'restore' ? t('cheat_restore') : x.kind === 'new' ? t('cheat_new')
      : x.kind === 'key' ? t('cheat_key') : x.note;
    return `<div class="r ${off ? 'dim' : ''}"><div class="grow"><div class="t"><span class="name">${esc(x.name)}</span></div>
      ${note ? `<div class="p ${x.kind === 'unsupported' ? 'warn' : ''}">${esc(note)}</div>` : ''}</div>
      ${x.kind === 'master' || off ? '' : `<button class="toggle ${x.on ? 'on' : ''}" data-key="${x.key}" aria-label="${esc(x.name)}"></button>`}</div>`;
  };
  page(`<div class="head"><h1>${t('cheats_title')}</h1><span class="grow"></span><button class="sel-box" id="which"><i class="dot" style="background:${TRACK_COLOUR[i.track]}"></i>${t('track_' + i.track)} · ${esc(short(i.release))}${use('chev')}</button></div>
    <div class="dropzone" id="modsdrop">${use('dl')}<div><div class="t">${t('cheats_drop')}</div><div class="p">${c?.file ? t('cheats_drop_desc', {file: c.file}) : ''}</div></div></div>
    ${!c ? `<div class="empty-note"><span class="spin" style="display:inline-block;vertical-align:-1px;margin-right:8px"></span>${t('reading')}</div>`
      : !c.file ? `<div class="empty-note">${t('cheats_unknown_version')}</div>`
      : !c.mods.length ? `<div class="sec">${t('cheats_title')}</div><div class="empty-note">${t('cheats_none')}</div>`
      : c.mods.map((m, k) => `<div class="sec">${esc(m.mod)} ${k === 0 ? `<span class="aside">${t('cheats_count', {n: count, on})}</span>` : ''}</div>
        <div class="rows">${m.cheats.map(row).join('')}</div>`).join('')}`);
  bar(`<span class="hint">${t('cheats_hint')}</span>`);
  $('#which').onclick = e => menu(e.currentTarget, S.installs.map(x => ({label: `${t('track_' + x.track)} · ${short(x.release)}`, small: x.shown, value: x.path, on: x.path === i.path})), p => { S.cur = p; cheatsPage(); });
  $$('[data-key]').forEach(b => b.onclick = async () => {
    const want = !b.classList.contains('on');
    try {
      await invoke('cheats_set', {path: i.path, key: b.dataset.key, on: want});
      b.classList.toggle('on', want);
      c.mods.forEach(m => m.cheats.forEach(x => { if (x.key === b.dataset.key) x.on = want; }));
    } catch (e) {
      toast(errorText(e));
    }
  });
}

async function addCheats(paths) {
  const i = current();
  $('#modsdrop')?.classList.remove('over');
  if (!i || !paths.length) return;
  try {
    const added = await invoke('cheats_import', {path: i.path, paths});
    toast(t('cheats_added', {names: added.join(', ')}));
  } catch (e) {
    toast(errorText(e));
  }
  S.cheatsFor = null;
  S.modsFor = null;
  if (S.page === 'cheats') cheatsPage();
}

// ---- amiibos --------------------------------------------------------------------------------------------------
// The current build's amiibo folder (src/amiibos.rs), named from AmiiboAPI's database. No pictures: a badge with the
// name's initials, coloured by the amiibo's game series.

const initials = n => (n || '?').replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('') || '?';
const hue = s => [...(s || '')].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 47);
async function amiibosPage() {
  const i = current();
  if (!i) return welcome();
  if (S.amiibosFor !== i.path) {
    S.amiibos = null;
    S.amiibosFor = i.path;
    invoke('amiibos_list', {path: i.path}).then(a => { if (S.amiibosFor === i.path) { S.amiibos = a; if (S.page === 'amiibos') amiibosPage(); } })
      .catch(e => toast(errorText(e)));
  }
  const a = S.amiibos;
  const all = a ? a.amiibos : [];
  const groups = [...new Set(all.map(x => x.series || (x.problem ? t('amiibo_bad') : t('amiibo_unknown'))))];
  const filter = S.amiiboFilter && groups.includes(S.amiiboFilter) ? S.amiiboFilter : null;
  const shown = all.filter(x => !filter || (x.series || (x.problem ? t('amiibo_bad') : t('amiibo_unknown'))) === filter);
  const card = x => `<div class="amiibo ${x.problem ? 'bad' : ''}">
      <div class="badge" style="--h:${hue(x.game || x.series || x.file)}">${esc(initials(x.name || x.file.replace(/\.[^.]*$/, '')))}</div>
      <div class="grow"><div class="t">${esc(x.name || x.file.split('/').pop())}</div>
        <div class="p">${esc(x.problem ? t(x.problem) : [x.series, x.name ? x.file : null].filter(Boolean).join(' · '))}</div></div>
      <button class="btn quiet warn small" data-rm="${esc(x.file)}" aria-label="${t('remove')}">${use('x')}</button></div>`;
  page(`<div class="head"><h1>${t('amiibos_title')}</h1><span class="grow"></span>${groups.length > 1 ? `<button class="sel-box" id="afilter">${esc(filter || t('amiibo_all'))}${use('chev')}</button>` : ''}<button class="sel-box" id="which"><i class="dot" style="background:${TRACK_COLOUR[i.track]}"></i>${t('track_' + i.track)} · ${esc(short(i.release))}${use('chev')}</button></div>
    <div class="dropzone" id="modsdrop">${use('dl')}<div><div class="t">${t('amiibos_drop')}</div><div class="p">${t('amiibos_drop_desc')}</div></div></div>
    <div class="sec">${t('amiibos_mine')} <span class="aside">${a ? t('amiibos_count', {n: all.filter(x => !x.problem).length}) : ''}</span></div>
    ${!a ? `<div class="empty-note"><span class="spin" style="display:inline-block;vertical-align:-1px;margin-right:8px"></span>${t('reading')}</div>`
      : !all.length ? `<div class="empty-note">${t('amiibos_none')}</div>` : `<div class="amiibos">${shown.map(card).join('')}</div>`}
    <p class="credit">${t('amiibos_credit')}</p>`);
  bar(`<span class="hint">${t('amiibos_hint')}</span><span class="grow"></span>
    <button class="btn" id="arename" ${all.some(x => x.name) ? '' : 'disabled'}>${t('amiibos_rename')}</button>
    <button class="btn" id="open" ${a ? '' : 'disabled'}>${use('folder')}${t('open_folder')}</button>`);
  $('#which').onclick = e => menu(e.currentTarget, S.installs.map(x => ({label: `${t('track_' + x.track)} · ${short(x.release)}`, small: x.shown, value: x.path, on: x.path === i.path})), p => { S.cur = p; amiibosPage(); });
  if ($('#afilter')) $('#afilter').onclick = e => menu(e.currentTarget, [{label: t('amiibo_all'), value: null, on: !filter}, ...groups.map(g => ({label: g, value: g, on: g === filter}))], v => { S.amiiboFilter = v; amiibosPage(); });
  const again = () => { S.amiibosFor = null; amiibosPage(); };
  $('#open').onclick = () => invoke('open_folder', {path: a.folder}).catch(() => toast(t('amiibos_no_folder')));
  $('#arename').onclick = async () => {
    try { toast(t('amiibos_renamed', {n: await invoke('amiibos_rename', {path: i.path})})); } catch (e) { toast(errorText(e)); }
    again();
  };
  $$('[data-rm]').forEach(b => b.onclick = async () => {
    const x = all.find(y => y.file === b.dataset.rm);
    if (!await confirmDialog({title: t('amiibo_rm_title', {name: x.name || x.file}), text: t('amiibo_rm_text'), ok: t('remove'), danger: true})) return;
    try { await invoke('amiibos_remove', {path: i.path, file: x.file}); } catch (e) { toast(errorText(e)); }
    again();
  });
}

async function addAmiibos(paths) {
  const i = current();
  $('#modsdrop')?.classList.remove('over');
  if (!i || !paths.length) return;
  try {
    const r = await invoke('amiibos_add', {path: i.path, paths});
    const why = ([name, id]) => `${name} : ${TEXT[S.lang]?.[id] || TEXT.en[id] ? t(id) : id}`;
    toast([r.added.length ? t('amiibos_added', {n: r.added.length}) : '', ...r.refused.map(why)].filter(Boolean).join(' · '));
  } catch (e) {
    toast(errorText(e));
  }
  S.amiibosFor = null;
  if (S.page === 'amiibos') amiibosPage();
}

// ---- launcher settings ------------------------------------------------------------------------------------------

function applyLook() {
  const m = S.info.config.motion;
  document.body.classList.toggle('motion-system', m === 'system');
  document.body.classList.toggle('no-motion', m === 'off');
  document.body.classList.toggle('no-glass', m === 'off');
}
function prefs() {
  const cfg = S.info.config;
  const langs = Object.keys(TEXT);
  const onPlay = {close: t('on_play_close'), minimize: t('on_play_minimize'), stay: t('on_play_stay')};
  const motion = {system: t('motion_system'), on: t('motion_on'), off: t('motion_off')};
  const i = current();
  page(`<h1>${t('prefs_title')}</h1>
    <p class="sub">${t('prefs_sub')}</p>
    <div class="sec">${t('launcher')}</div>
    <div class="rows">
      <div class="r"><div class="grow"><div class="t">${t('ui_language')}</div></div><button class="sel-box" id="uil">${esc(cfg.ui_lang ? TEXT[cfg.ui_lang]._name : t('follow_windows', {lang: (TEXT[S.info.system_lang] || TEXT.en)._name}))}${use('chev')}</button></div>
      <div class="r"><div class="grow"><div class="t">${t('on_play')}</div></div><button class="sel-box" id="onplay">${esc(onPlay[cfg.on_play] || onPlay.close)}${use('chev')}</button></div>
      <div class="r"><div class="grow"><div class="t">${t('loading_window')}</div><div class="p">${t('loading_window_desc')}</div></div><button class="toggle ${cfg.loading_window ? 'on' : ''}" id="lwin" aria-label="${esc(t('loading_window'))}"></button></div>
      <div class="r"><div class="grow"><div class="t">${t('check_updates')}</div><div class="p">${t('check_updates_desc')}</div></div><button class="toggle ${cfg.check_updates !== false ? 'on' : ''}" id="updchk" aria-label="${esc(t('check_updates'))}"></button></div>
    </div>
    <div class="sec">${t('look')}</div>
    <div class="rows">
      <div class="r"><div class="grow"><div class="t">${t('motion')}</div></div><button class="sel-box" id="motion">${esc(motion[cfg.motion] || motion.system)}${use('chev')}</button></div>
    </div>
    ${i ? `<div class="sec">${t('graphics')} <span class="aside">${t('track_' + i.track)} · ${esc(short(i.release))}</span></div>
    <div id="graphics"><div class="empty-note">${t('reading')}</div></div>` : ''}
    ${i ? `<div class="sec">${t('game_memory')} <span class="aside">${t('track_' + i.track)} · ${esc(short(i.release))}</span></div>
    <div class="rows" id="memory"><div class="empty-note">${t('reading')}</div></div>` : ''}
    <div class="sec">${t('about')} <span class="aside">Horimist v${esc(S.info.version)} · ${t('builds_version', {v: esc(short(S.info.release))})}</span></div>
    <p class="fan-notice about">${t('fan_notice')}</p>
    <div class="rows">
      <div class="r"><div class="grow"><div class="t">${t('licences')}</div><div class="p">${t('licences_desc')}</div></div><button class="btn quiet" id="lic">${t('open')}</button></div>
      <div class="r"><div class="grow"><div class="t">${t('report')}</div><div class="p">${t('report_desc')}</div></div><button class="btn quiet" id="logs" ${i ? '' : 'disabled'}>${t('open_logs')}</button></div>
    </div>`);
  bar('');
  if (i) drawMemory(i), drawGraphics(i);
  const save = async () => { await invoke('set_config', {config: cfg}); };
  $('#uil').onclick = e => menu(e.currentTarget, [{label: t('follow_windows', {lang: (TEXT[S.info.system_lang] || TEXT.en)._name}), value: null, on: !cfg.ui_lang}, ...langs.map(l => ({label: TEXT[l]._name, value: l, on: cfg.ui_lang === l}))], async v => {
    cfg.ui_lang = v;
    await save();
    await setLang();
    prefs();
    frame();
  });
  $('#onplay').onclick = e => menu(e.currentTarget, Object.entries(onPlay).map(([v, l]) => ({label: l, value: v, on: cfg.on_play === v})), async v => { cfg.on_play = v; await save(); prefs(); });
  $('#lwin').onclick = async () => { cfg.loading_window = !cfg.loading_window; await save(); $('#lwin').classList.toggle('on', cfg.loading_window); };
  $('#updchk').onclick = async () => { cfg.check_updates = cfg.check_updates === false; await save(); $('#updchk').classList.toggle('on', cfg.check_updates); if (cfg.check_updates) checkUpdates(); else S.update = null; };
  $('#motion').onclick = e => menu(e.currentTarget, Object.entries(motion).map(([v, l]) => ({label: l, value: v, on: cfg.motion === v})), async v => { cfg.motion = v; await save(); applyLook(); prefs(); });
  // A release keeps the licence texts in licenses/ (tools/make_release.py collect_licenses); a checkout has the list.
  $('#lic').onclick = () => {
    const root = S.info.root, sep = root?.includes('\\') ? '\\' : '/';
    if (root) invoke('open_folder', {path: root + sep + 'licenses'}).catch(() => invoke('open_folder', {path: root + sep + 'THIRD_PARTY_NOTICES.md'})).catch(e => toast(errorText(e)));
  };
  $('#logs').onclick = () => i && invoke('open_folder', {path: i.path + (i.path.includes('\\') ? '\\' : '/') + 'logs'}).catch(e => toast(errorText(e)));
}

// Recommended settings for this PC (src/autoconf.rs): shown once per build on the home page, and from Settings.
async function recommendDialog(i) {
  let r;
  try {
    r = await invoke('autoconf_recommend', {path: i.path});
  } catch (e) {
    toast(errorText(e));
    return false;
  }
  if (!r.supported) return false;
  const up = r.upscaler === 'off' ? t('rec_up_off') : `${r.upscaler === 'dlss' ? 'NVIDIA DLSS' : 'AMD FSR 3'} · ${t('rec_mode_' + r.mode)}`;
  const rows = [[t('rec_gpu'), r.gpu ? `${r.gpu.name}${r.gpu.vram_mib ? ' · ' + gib(r.gpu.vram_mib) : ''}` : t('rec_unknown')],
    [t('rec_ram'), gib(r.ram_mib)], [t('rec_screen'), `${r.screen[0]} × ${r.screen[1]}`],
    [t('rec_preset'), t('preset_' + r.preset)], [t('rec_upscaler'), up]];
  const ok = await new Promise(done => {
    const s = document.createElement('div');
    s.className = 'shade';
    s.innerHTML = `<div class="glass dialog wide" role="dialog"><h2>${esc(t('rec_title'))}</h2><p>${esc(t('rec_text'))}</p>
      <div class="kv">${rows.map(([k, v], n) => `<div class="k ${n === 3 ? 'gap' : ''}">${esc(k)}</div><div class="v ${n >= 3 ? 'gold' : ''} ${n === 3 ? 'gap' : ''}">${esc(v)}</div>`).join('')}</div>
      <p class="fine">${esc(t('rec_fine'))}</p>
      <div class="acts"><button class="btn" data-r="0">${esc(t('rec_keep'))}</button><button class="btn main" data-r="1">${esc(t('rec_apply'))}</button></div></div>`;
    document.body.appendChild(s);
    s.querySelectorAll('[data-r]').forEach(b => b.onclick = () => { s.remove(); done(b.dataset.r === '1'); });
    s.querySelector('.btn.main').focus();
  });
  if (!ok) return false;
  try {
    await invoke('autoconf_apply', {path: i.path});
    toast(t('rec_done'));
    return true;
  } catch (e) {
    toast(errorText(e));
    return false;
  }
}
async function offerSettings(i) {
  S.offering = true;
  try {
    await recommendDialog(i);
  } finally {
    const cfg = S.info.config;
    cfg.offered = [...new Set([...(cfg.offered || []), i.path])];
    await invoke('set_config', {config: cfg}).catch(() => {});
    S.offering = false;
  }
}

// The quality preset of the current build: the in-game menu's presets (src/graphics.rs), shown as four cards.
const PRESETS = ['game', 'high', 'ultra', 'max'];
async function drawGraphics(i) {
  let g;
  try {
    g = await invoke('graphics_get', {path: i.path});
  } catch (e) {
    g = null;
  }
  const box = $('#graphics');
  if (S.page !== 'prefs' || !box) return;
  if (!g || !g.supported) {
    box.innerHTML = `<div class="rows"><div class="r dim"><div class="grow"><div class="p" style="white-space:normal">${t('graphics_unsupported')}</div></div></div></div>`;
    return;
  }
  box.innerHTML = `<div class="presets">${PRESETS.map(p => `<button class="preset ${g.preset === p ? 'on' : ''}" data-preset="${p}">
      <span class="pn">${t('preset_' + p)}</span><span class="pd">${t('preset_' + p + '_desc')}</span></button>`).join('')}</div>
    <div class="note-line">${g.preset === 'custom' ? t('preset_custom') : t('preset_note')} <button class="link" id="recommend">${t('recommend_link')}</button></div>`;
  $('#recommend').onclick = async () => {
    if (await recommendDialog(i)) { drawGraphics(i); drawMemory(i); }
  };
  $$('[data-preset]').forEach(b => b.onclick = async () => {
    try {
      await invoke('graphics_set', {path: i.path, preset: b.dataset.preset});
      toast(t('preset_saved', {name: t('preset_' + b.dataset.preset)}));
    } catch (e) {
      toast(errorText(e));
    }
    drawGraphics(i);
    drawMemory(i);
  });
}

// The game memory of the current build: automatic (it follows draw_distance) or a total on the slider, written into
// the build's totk.ini as the heap room the game asks for at start (src/memory.rs).
const gib = mib => t('gb', {n: (mib / 1024).toLocaleString(S.lang, {minimumFractionDigits: 1, maximumFractionDigits: 1})});
async function drawMemory(i) {
  const box = $('#memory');
  let m;
  try {
    m = await invoke('game_memory', {path: i.path});
  } catch (e) {
    box.innerHTML = `<div class="empty-note">${esc(errorText(e))}</div>`;
    return;
  }
  if (S.page !== 'prefs' || !$('#memory')) return;
  if (!m.supported) {
    box.innerHTML = `<div class="r dim"><div class="grow"><div class="t">${t('mem_total')}</div><div class="p" style="white-space:normal">${t('mem_unsupported')}</div></div></div>`;
    return;
  }
  const auto = m.chosen_mib == null;
  let value = Math.min(m.max_mib, Math.max(m.min_mib, m.chosen_mib ?? m.auto_mib));
  const at = v => 100 * (v - m.min_mib) / (m.max_mib - m.min_mib || 1);
  const autoIn = m.auto_mib >= m.min_mib && m.auto_mib <= m.max_mib;
  box.innerHTML = `
    <div class="r"><div class="grow"><div class="t">${t('mem_auto')}</div><div class="p">${t('mem_auto_desc', {pct: m.draw_distance, size: gib(m.auto_mib)})}</div></div>
      <button class="toggle ${auto ? 'on' : ''}" id="memauto" aria-label="${t('mem_auto')}"></button></div>
    <div class="mem ${auto ? 'off' : ''}">
      <div class="mhead"><div class="t">${t('mem_total')}</div><span class="val" id="memval"></span></div>
      <div class="slide"><input type="range" id="memrange" min="${m.min_mib}" max="${m.max_mib}" step="${m.step_mib}" value="${value}" ${auto ? 'disabled' : ''} aria-label="${t('mem_total')}">
        ${autoIn ? `<span class="tick" style="left:calc(8px + (100% - 16px) * ${at(m.auto_mib) / 100})" data-label="${t('mem_auto_mark')}"></span>` : ''}</div>
      <div class="ends"><span>${gib(m.min_mib)}</span><span>${t('mem_max', {size: gib(m.max_mib), ram: gib(m.ram_mib)})}</span></div>
      <div class="note" id="memnote"></div>
    </div>`;
  const range = $('#memrange');
  const show = () => {
    value = +range.value;
    range.style.setProperty('--fill', at(value) + '%');
    $('#memval').textContent = gib(auto ? m.auto_mib : value);
    const note = $('#memnote');
    const low = !auto && value < m.auto_mib;
    note.classList.toggle('warn', low);
    note.textContent = low ? t('mem_low', {size: gib(m.auto_mib), pct: m.draw_distance})
      : m.by_hand && auto ? t('mem_by_hand') : t('mem_note');
  };
  show();
  const write = async total => {
    try {
      await invoke('set_game_memory', {path: i.path, total});
      toast(t('mem_saved'));
    } catch (e) {
      toast(errorText(e));
    }
    drawMemory(i);
  };
  range.oninput = show;
  range.onchange = () => write(+range.value);
  $('#memauto').onclick = () => write(auto ? Math.min(m.max_mib, Math.max(m.min_mib, Math.ceil(m.auto_mib / m.step_mib) * m.step_mib)) : null);
}

// ---- start ------------------------------------------------------------------------------------------------------

async function setLang() {
  const want = S.info.config.ui_lang || S.info.system_lang;
  S.lang = TEXT[want] ? want : 'en';
  document.documentElement.lang = S.lang;
  S.cat = (await invoke('catalog', {lang: S.lang})) || {};
}

async function main() {
  drawTopo();
  S.info = await invoke('app_info');
  S.info.builds_dir_shown = await invoke('shown', {path: S.info.builds_dir});
  S.wiz.lang = GAME_LANGUAGE_FOR_UI[S.info.system_lang] || 'en-US';
  S.wiz.fsr = S.info.gpus.some(g => /AMD|RADEON/i.test(g));
  await setLang();
  applyLook();
  await loadInstalls();
  setInterval(() => { if (S.b?.running) { S.b.elapsed = (Date.now() - S.b.started) / 1000; if (S.page === 'build') $('#bar .hint').textContent = t('elapsed', {time: clock(S.b.elapsed)}); } }, 1000);
  await listen('setup-event', e => onEvent(e.payload));
  await listen('setup-line', e => { if (S.b) { S.b.lines.push(String(e.payload)); if (S.page === 'build' && S.b.showLog) drawBuild(); } });
  await listen('setup-exit', async e => {
    if (!S.b) return;
    S.b.running = false;
    if (!S.b.result) {
      S.b.result = e.payload === 0 ? 'ok' : e.payload === 3 ? 'cancelled' : 'failed';
      if (e.payload !== 0 && e.payload !== 3 && !S.b.errors.length) S.b.errors.push(cat('ui.process_died'));
    }
    await loadInstalls();
    if (S.page === 'build') drawBuild();
  });
  await listen('tauri://drag-enter', () => $('#modsdrop')?.classList.add('over'));
  await listen('tauri://drag-leave', () => $('#modsdrop')?.classList.remove('over'));
  await listen('tauri://drag-drop', async e => {
    if (S.page === 'mods') return addMods(e.payload?.paths || []);
    if (S.page === 'cheats') return addCheats(e.payload?.paths || []);
    if (S.page === 'amiibos') return addAmiibos(e.payload?.paths || []);
    for (const p of e.payload?.paths || []) await takeDump(p);
    if (S.page === 'files') show(S.page);
    else if (!S.b?.running) show('files');
  });
  $('#wmin').onclick = () => appWindow.minimize();
  $('#wclose').onclick = async () => {
    if (S.b?.running) {
      if (!await confirmDialog({title: t('cancel_title'), text: t('close_stops'), ok: t('stop_and_close'), cancel: t('keep_building'), danger: true})) return;
      await invoke('cancel_build').catch(() => {});
      const wait = setInterval(() => { if (!S.b.running) { clearInterval(wait); appWindow.close(); } }, 300);
      return;
    }
    appWindow.close();
  };
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenu(); });
  // Debug builds: HORIMIST_PAGE=build:<folder> runs the installer on that folder at once with only --dest (a resume);
  // full:<folder> with the dump the scan picks, as the wizard would; cancel<n>:full:<folder> also cancels after n s.
  const debug = /^(?:cancel(\d+):)?(build|full):(.+)$/.exec(S.info.start_page || '');
  if (debug) {
    const [, cancelAfter, kind, dest] = debug, W = S.wiz;
    if (kind === 'full') await scanOnce();
    if (cancelAfter) setTimeout(() => invoke('cancel_build').catch(e => toast(errorText(e))), cancelAfter * 1000);
    return startBuild(kind === 'full' ? {dest, exefs: W.exefs?.path, romfs: W.romfs?.path, lang: W.lang, dlss: false, fsr: false}
      : {dest, dlss: false, fsr: false});
  }
  show(S.info.start_page || (S.installs.length ? 'home' : 'welcome'));
  checkUpdates();
}

// ---- update check -----------------------------------------------------------------------------------------------
// Once per start, unless turned off in Settings: GitHub's release list of the repository (no account, no data sent
// beyond the request itself), and src/updates.rs picks a newer release on this one's channel. A failure stays silent.

async function checkUpdates() {
  if (S.info.config.check_updates === false || !S.info.repo) return;
  try {
    const r = await fetch(`https://api.github.com/repos/${S.info.repo}/releases?per_page=20`, {headers: {Accept: 'application/vnd.github+json'}});
    if (!r.ok) return;
    S.update = await invoke('update_from', {releases: await r.json()});
  } catch (e) {
    return;
  }
  if (S.update && (S.page === 'home' || S.page === 'welcome')) show(S.page);
}
function updateNote() {
  const u = S.update;
  return u ? `<button class="update-note" id="update">${use('dl')}<span>${t('update_available', {v: esc(u.version)})}</span><b>${t('update_get')}</b></button>` : '';
}
function bindUpdate() {
  if ($('#update')) $('#update').onclick = () => invoke('open_release', {url: S.update.url}).catch(e => toast(errorText(e)));
}

main().catch(e => {
  document.body.insertAdjacentHTML('beforeend', `<div class="shade"><div class="glass dialog"><h2>Horimist</h2><p>${esc(e)}</p></div></div>`);
});
