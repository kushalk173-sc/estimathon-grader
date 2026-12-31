'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const app = $('#app');
const dialog = $('#edit-dialog');
const isProjector = location.pathname.replace(/\/$/, '') === '/scoreboard';
const isTeamResults = location.pathname.replace(/\/$/, '') === '/team-results';
const isPublic = isProjector || isTeamResults;
const icons = {
  grade: '<path d="M4 7h16M4 12h8M4 17h6m5-3 2 2 4-5"/>',
  log: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h3"/>',
  board: '<path d="M4 20h16M6 16v-5h3v5m3 0V5h3v11m3 0V9h3v7"/>',
  audit: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 3v18M15 9v12M9 15h12"/>',
  setup: '<path d="m9 3-1 3-3 1 1 4-2 2 2 3 3-1 3 2 3-2 3 1 2-3-2-2 1-4-3-1-1-3z"/><circle cx="12" cy="10" r="3"/>',
  arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
  external: '<path d="M14 3h7v7M21 3 10 14m0-10H4v16h16v-6"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  undo: '<path d="m8 4-5 5 5 5M3 9h11a6 6 0 0 1 0 12"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
  upload: '<path d="M12 16V4m-5 5 5-5 5 5M4 16v5h16v-5"/>',
  edit: '<path d="m15 4 5 5M4 20l5-1L21 7l-5-5L4 14z"/>',
  trash: '<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  play: '<path d="m7 4 13 8-13 8z"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v1"/>',
  print: '<path d="M7 8V3h10v5M7 17H3V8h18v9h-4M7 14h10v7H7zM17 11h1"/>',
};
const icon = name => `<svg aria-hidden="true" viewBox="0 0 24 24">${icons[name] || icons.info}</svg>`;
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const num = value => {
  const s = String(value ?? '0');
  if (/^-?\d+(?:\.\d+)?$/.test(s)) {
    const [whole, fraction] = s.split('.');
    return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction === undefined ? '' : `.${fraction}`);
  }
  return s;
};
const time = value => {
  if (!value) return 'Just now';
  const d = new Date(value);
  return Number.isNaN(d.valueOf()) ? String(value) : d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
};
const interval = slip => slip.invalid_reason||slip.low===''||slip.high===''?'No valid interval recorded':`${num(slip.low)} – ${num(slip.high)}`;
let session = null;
let storageAvailable = true;
try { session = JSON.parse(localStorage.getItem('estimathon.session') || 'null'); } catch {
  try { localStorage.removeItem('estimathon.session'); } catch { storageAvailable = false; }
}
if (!session?.token || !session?.name) session = null;
let state = null;
function currentView() {
  if (location.hash.startsWith('#setup-')) return 'setup';
  return location.hash.slice(1) || 'grade';
}
let view = currentView();
let busy = false;
let polling = false;
let lastReadback = null;
let teamNameDraft = '';
let teamDraftContestId = null;
let lastTeamAdded = null;
let registrationStatus = null;
let registrationRequest = 0;
let projectorRegistrationLoading = false;
let projectorRegistrationAvailable = false;
let projectorRegistrationRequested = false;
let answerDraft = null;
let answerRequest = 0;
let answerReloading = 0;
let toastTimer, toastHandler;
let paperDownloads = null;
let paperDownloadGeneration = 0;
let logFilter='all';
let logSearch = '';
let rulesDraft = null;
let auditQuestion='';
let auditSearch = '';
let connection = null;
let lastBoard = null;
let boardPage = 0;
let boardQuestionPage = 0;
let boardOrder = 'team';
let boardRotating = false;
let boardNextPageAt = Date.now() + 12000;
let boardOnline = true;
let boardLastConnected = null;
let boardLastLayout = null;
let stateRequest = 0;
let appliedStateRequest = 0;
let stateEpoch = 0;
let boardRequest = 0;
let projectorFrame = null;
let presentationRequest = 0;
let presentationReceivedAt = 0;
let presentationHeldAt = null;
let presentationOnline = true;
let presentationDurationDraft = null;
let roundPage = 0;
let roundQuestionPage = 0;
let roundLayout = null;
let rankPage = 0;
let rankLayout = null;
let auditRequest = 0;
let entryDraft = '';
let draftContestId = null;
const ENTRY_KEYS = ['team','slip','question','low','high'];
let entryFieldDraft = null;
let entryDraftNumbered = null;
let entryDraftVersion = 0;
let entryPreferences = {mode:'line',focus:{}};
try {
  const saved=JSON.parse(localStorage.getItem('estimathon.entry-preferences')||'null');
  if(saved)entryPreferences={mode:saved.mode==='fields'?'fields':'line',focus:saved.focus&&typeof saved.focus==='object'?saved.focus:{}};
} catch {}
let entryMode=entryPreferences.mode;
let pending = null;
let connected = true;
try {
  pending = JSON.parse(localStorage.getItem('estimathon.pending') || 'null');
  if(pending?.kind==='team_add'&&pending.session_token===session?.token){teamNameDraft=pending.body.name;teamDraftContestId=pending.contest_id;}
  const draft = JSON.parse(sessionStorage.getItem('estimathon.draft') || 'null');
  if (draft?.session_token === session?.token) {
    entryDraft = draft.line || '';
    draftContestId = draft.contest_id;
    if(draft.fields&&ENTRY_KEYS.every(key=>typeof draft.fields[key]==='string'))entryFieldDraft={...draft.fields};
    entryDraftNumbered=typeof draft.numbered==='boolean'?draft.numbered:null;
    entryDraftVersion=Number.isSafeInteger(draft.version)?draft.version:0;
    if(['line','fields'].includes(draft.mode))entryMode=draft.mode;
  }
  if (pending?.kind === 'create' && pending.session_token === session?.token && !entryDraft) {
    entryDraft = pending.line;
    draftContestId = pending.contest_id;
    entryFieldDraft=pending.entry_fields||null;
    entryDraftNumbered=typeof pending.entry_numbered==='boolean'?pending.entry_numbered:null;
    entryDraftVersion=pending.entry_version||0;
  }
} catch { /* A malformed local draft never changes contest data. */ }
if(!isPublic){
  restoreWorkflow();
  if(pending&&session&&pending.session_token===session.token){
    gradeSelection=gradeSelection||pending.selection||null;
    queueNoteDraft=queueNoteDraft||pending.workflow_note||null;
  }
}

function requestKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(20)), n => n.toString(16).padStart(2, '0')).join('');
}

function emptyEntryFields() {
  return Object.fromEntries(ENTRY_KEYS.map(key=>[key,'']));
}

function persistEntryDraft() {
  try {sessionStorage.setItem('estimathon.draft',JSON.stringify({line:entryDraft,fields:entryFieldDraft,numbered:entryDraftNumbered,version:entryDraftVersion,mode:entryMode,contest_id:draftContestId,session_token:session?.token,selection:gradeSelection}));} catch {}
}

function saveDraft(value, contestId = draftContestId || state?.contest_id, {fields=null,numbered=entryDraftNumbered??state?.settings.numbered_slips} = {}) {
  const nextContest=value?contestId:null;
  if(value!==entryDraft||JSON.stringify(fields)!==JSON.stringify(entryFieldDraft)||nextContest!==draftContestId)entryDraftVersion++;
  entryDraft=value;
  entryFieldDraft=fields;
  draftContestId=nextContest;
  entryDraftNumbered=value?numbered:null;
  persistEntryDraft();
}

function lineToEntryFields(line, numbered=entryDraftNumbered??state?.settings.numbered_slips) {
  const parts=line.trim()?line.trim().split(/\s+/):[];
  if(parts.length>5)throw new Error('This line has more than five values. Keep it in One line and remove the extra values before switching.');
  const keys=numbered||parts.length===5?ENTRY_KEYS:ENTRY_KEYS.filter(key=>key!=='slip');
  const fields=emptyEntryFields();
  parts.forEach((value,index)=>fields[keys[index]]=value==='?'?'':value);
  return fields;
}

function currentEntryFields() {
  if(entryFieldDraft)return {...entryFieldDraft};
  return lineToEntryFields(entryDraft);
}

function entryParts() {
  const fields=currentEntryFields();
  return ENTRY_KEYS.map(key=>fields[key]);
}

function entryHasAnswers() {
  try{return entryParts().slice(2).some(value=>value.trim());}catch{return !!entryDraft.trim();}
}

function numberFieldValue(value) {
  // Compact only a valid number's unit separator, never separate numeric tokens.
  return String(value??'').trim().replace(/^(\+?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s+([kmbt])$/i,'$1$2');
}

function entryFieldValue(fields,key) {
  return ['low','high'].includes(key)?numberFieldValue(fields[key]):fields[key].trim();
}

function fieldsToEntryLine(fields) {
  if(!ENTRY_KEYS.some(key=>fields[key].trim()))return '';
  const keys=(entryDraftNumbered??state.settings.numbered_slips)||fields.slip.trim()?ENTRY_KEYS:ENTRY_KEYS.filter(key=>key!=='slip');
  return keys.map(key=>entryFieldValue(fields,key)||'?').join(' ');
}

function captureEntryFields() {
  const fields=Object.fromEntries(ENTRY_KEYS.map(key=>[key,$(`#field-${key}`)?.value??entryFieldDraft?.[key]??'']));
  const line=fieldsToEntryLine(fields);
  if(!entryFieldDraft||line!==entryDraft||ENTRY_KEYS.some(key=>fields[key]!==entryFieldDraft[key]))saveDraft(line,draftContestId||state.contest_id,{fields});
  if($('#slip-line'))$('#slip-line').value=entryDraft;
}

function syncEntryInputs() {
  if($('#slip-line'))$('#slip-line').value=entryDraft;
  if(entryMode==='fields'){
    let fields;
    try{fields=currentEntryFields();}catch{return;}
    for(const key of ENTRY_KEYS)if($(`#field-${key}`))$(`#field-${key}`).value=fields[key];
  }
}

function focusEntry() {
  if(entryMode==='fields'){
    const keys=gradeSelection?['question','low','high']:ENTRY_KEYS.filter(key=>key!=='slip'||state?.settings.numbered_slips);
    const field=keys.map(key=>$(`#field-${key}`)).find(input=>input&&!input.value.trim())||$('#field-team');
    field?.focus();
  }else $('#slip-line')?.focus();
}

function saveEntryPreferences() {
  entryPreferences.mode=entryMode;
  try{localStorage.setItem('estimathon.entry-preferences',JSON.stringify(entryPreferences));}catch{}
}

function entryOnlyActive() {
  const role=isAdmin()?'admin':'grader';
  return view==='grade'&&(typeof entryPreferences.focus[role]==='boolean'?entryPreferences.focus[role]:role==='grader');
}

function updateEntryShell() {
  const focused=entryOnlyActive();
  $('.shell')?.classList.toggle('entry-only',focused);
  const button=$('[data-action="entry-focus"]');
  if(button){button.textContent=focused?'Workspace':'Entry only';button.setAttribute('aria-pressed',String(focused));}
}

function changeEntryMode(mode) {
  if(!['line','fields'].includes(mode)||mode===entryMode)return;
  if(entryMode==='fields'){
    captureEntryFields();
    if(ENTRY_KEYS.some(key=>/\s/.test(entryFieldValue(entryFieldDraft,key)))){showEntryError('Use one number per box. Minimum and Maximum allow a space before k, m, b or t, such as 3.5 B. Your fields have been kept.');return;}
  }
  if(mode==='fields'){
    try{entryFieldDraft=lineToEntryFields(entryDraft);}catch(error){showEntryError(error.message);return;}
  }
  entryMode=mode;
  saveEntryPreferences();persistEntryDraft();renderGrade();
}

function entryFormMarkup(ready,numbered) {
  const example=numbered?'12 9 7 300 5k':'12 7 300 5k';
  const labels={team:'Team number',slip:numbered?'Slip number':'Slip number (optional)',question:'Question',low:'Minimum',high:'Maximum'};
  return `<div class="entry-mode-switch" role="group" aria-label="Entry format">
      <button id="entry-mode-line" type="button" data-action="entry-mode" data-mode="line" aria-pressed="${entryMode==='line'}">One line</button>
      <button id="entry-mode-fields" type="button" data-action="entry-mode" data-mode="fields" aria-pressed="${entryMode==='fields'}">Separate fields</button></div>
      <form id="entry-form" novalidate>
      <div class="entry-line-mode" ${entryMode==='fields'?'hidden':''}>
      <label for="slip-line">${numbered?'Team number · Slip number · Question · Minimum · Maximum':'Team number · Question · Minimum · Maximum'}</label>
      <input class="entry-input" id="slip-line" name="line" autocomplete="off" autocorrect="off" spellcheck="false" aria-describedby="entry-example entry-help entry-placeholder-help entry-error" ${!ready?'disabled':''}>
      <p class="field-help" id="entry-example">Example <code>${example}</code></p></div>
      <div class="entry-fields" ${entryMode==='line'?'hidden':''}>${ENTRY_KEYS.map(key=>`<div class="entry-field entry-field-${key}">
      <label for="field-${key}">${labels[key]}</label>
      <input id="field-${key}" data-entry-field="${key}" type="text" ${['team','slip','question'].includes(key)?'inputmode="numeric"':''} autocomplete="off" autocorrect="off" spellcheck="false" aria-describedby="entry-help entry-error" ${!ready?'disabled':''}></div>`).join('')}</div>
      <p id="entry-placeholder-help" class="field-help" ${entryMode==='fields'||!entryDraft.includes('?')?'hidden':''}>A ? marks an empty field. Fill each missing value before saving, or switch back to Separate fields.</p>
      <div class="entry-submit-row">
      <div class="entry-legend" id="entry-help"><span><b>k</b> thousand</span><span><b>m</b> million</span><span><b>b</b> billion</span><span><b>t</b> trillion</span><span><b>3e9</b> scientific notation</span></div>
      <button class="btn btn-primary" type="submit" ${!ready||busy?'disabled':''}>Save slip <kbd aria-hidden="true">Enter</kbd></button></div></form>`;
}

function persistPending(record) {
  try {
    if (record) localStorage.setItem('estimathon.pending', JSON.stringify(record));
    else localStorage.removeItem('estimathon.pending');
  } catch {
    throw new Error('This browser cannot store a recovery record. Enable browser storage before saving slips.');
  }
  pending = record;
  renderPending();
}

function renderPending() {
  updateSetupTeams();
  updateSetupExtras();
  const target = $('#pending-notice');
  if (!target) return;
  target.hidden = !pending;
  if (!pending) { target.innerHTML = ''; return; }
  const sameSession = pending.session_token === session?.token;
  const clockChange=pending.kind==='presentation';
  const teamChange=pending.kind==='team_add';
  const setupChange=['answer_key','registration_settings'].includes(pending.kind);
  const explanation=setupChange?(busy?'Saving the contest setup…':'This change may already be saved. Retry safely to confirm it before editing again.'):clockChange?(busy?'Keep this page open until the projector change is confirmed.':'The server may already have applied this clock or display change. Retry safely to confirm the original action.'):teamChange?(busy?'Assigning this team a number…':'The team may already be registered. Retry safely to confirm its assigned number.'):(busy?'Keep this paper slip at your desk until the saved readback appears.':'The host may already have saved it. Retry the same request safely, or review the log before clearing this notice.');
  target.innerHTML = `<div><strong>${busy ? 'Saving your change…' : 'A change needs confirmation.'}</strong><p>${explanation}</p><code>${esc(pending.line || pending.label || pending.kind)}</code>${!sameSession?'<p>This request belongs to a previous sign-in. Ask the organizer to check the saved change before clearing it.</p>':''}</div><div class="actions"><button class="btn btn-small" data-action="retry-pending" ${busy||!sameSession?'disabled':''}>Retry safely</button>${clockChange?'':setupChange?'<a class="btn btn-small" href="#setup" data-view="setup">Review setup</a>':teamChange?'<a class="btn btn-small" href="#setup" data-view="setup">Review teams</a>':'<a class="btn btn-small" href="#log" data-view="log">Review log</a>'}<button class="btn btn-small" data-action="discard-pending" ${busy?'disabled':''}>Clear notice</button></div>`;
}

function noPending() {
  // Another open desk tab may have written a record before its storage event arrives.
  try {const stored=JSON.parse(localStorage.getItem('estimathon.pending')||'null');if(stored)pending=stored;} catch {}
  if (busy || pending) throw new Error('Resolve the pending change before making another change to this contest.');
}

function showEntryError(message) {
  const target = $('#entry-error');
  if (target) target.innerHTML = `<div class="error-box entry-failure">${esc(message)}</div>`;
  else notify(message, true);
}

function showTeamError(message) {
  const target=$('#team-add-error');
  if(target)target.textContent=message;else notify(message,true);
}

function signedOut(message = '') {
  clearPaperDownloads();
  session = null;
  state = null;
  toggleStampSound(false);
  rulesDraft = null;
  logFilter='all';logSearch='';auditSearch='';auditQuestion='';
  lastReadback = null;
  teamNameDraft='';teamDraftContestId=null;lastTeamAdded=null;registrationStatus=null;answerDraft=null;answerRequest++;registrationRequest++;
  stateEpoch++;
  try {localStorage.removeItem('estimathon.session');} catch {storageAvailable=false;}
  if (dialog.open) dialog.close();
  clearWorkflowSession();
  if (!isPublic) {
    renderLogin();
    if (message && storageAvailable) $('#login-error').innerHTML = `<div class="error-box">${esc(message)}</div>`;
  }
}

function notify(message, error = false) {
  const toast = $('#toast');
  toastHandler?.abort();
  toastHandler=new AbortController();
  toast.setAttribute('role', error ? 'alert' : 'status');
  toast.setAttribute('aria-live', error ? 'assertive' : 'polite');
  toast.textContent = message;
  toast.className = `toast${error ? ' error' : ''}`;
  toast.hidden = false;
  const avoidFocus=()=>{
    toast.classList.remove('above');
    const focused=document.activeElement;
    if (focused && focused!==document.body && focused.getBoundingClientRect().bottom>toast.getBoundingClientRect().top) {
      toast.classList.add('above');
    }
  };
  avoidFocus();
  document.addEventListener('focusin',avoidFocus,{signal:toastHandler.signal});
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.classList.add('leaving');
    toastTimer = setTimeout(() => { toast.hidden = true; toastHandler.abort(); }, 120);
  }, error ? 8000 : 4000);
}

function connectivity(online) {
  connected = online;
  document.querySelectorAll('[data-connection]').forEach(el => {
    el.classList.toggle('offline', !online);
    if(el.dataset.online===String(online))return;
    el.dataset.online=String(online);
    el.innerHTML = `<span class="dot"></span>${online ? 'Connected' : 'Connection lost · retrying'}`;
  });
}

async function api(path, options = {}) {
  const controller = new AbortController();
  const {timeoutMs = 15000, ...fetchOptions} = options;
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  const requestToken = isPublic ? undefined : session?.token;
  const method = options.method || 'GET';
  const headers = {...(requestToken ? {Authorization:`Bearer ${requestToken}`} : {}),
    ...(method !== 'GET' && state?.contest_id ? {'X-Contest-ID':state.contest_id} : {}), ...options.headers};
  const request = {...fetchOptions, headers, signal:controller.signal};
  if (request.body && !(request.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    request.body = JSON.stringify(request.body);
  }
  try {
    const response = await fetch(path, request);
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const message = typeof data.detail === 'string' ? data.detail : Array.isArray(data.detail) ? data.detail.map(x => x.msg).join('; ') : `Request failed (${response.status}).`;
      const error = new Error(message);
      error.status = response.status;
      error.uncertain = response.status >= 500;
      connectivity(response.status < 500);
      if (response.status === 401 && !path.endsWith('/login') && session?.token === requestToken) {
        signedOut('Your sign-in expired. Sign in again. Any unconfirmed change is kept for review.');
      }
      throw error;
    }
    const result = await (response.headers.get('content-type')?.includes('application/json') ? response.json() : response.blob());
    connectivity(true);
    return result;
  } catch (error) {
    if (!error.status) {
      connectivity(false);
      const failure = new Error('Could not reach the grading server. Check your connection and try again.');
      failure.uncertain = true;
      throw failure;
    }
    throw error;
  } finally { clearTimeout(timeout); }
}

function empty(title, description, action = '') {
  return `<div class="empty"><h3>${esc(title)}</h3><p>${esc(description)}</p>${action}</div>`;
}

function heading(title, description = '', actions = '') {
  return `<div class="page-heading"><div><h1>${esc(title)}</h1>${description ? `<p>${esc(description)}</p>` : ''}</div>
    ${actions ? `<div class="actions">${actions}</div>` : ''}</div>`;
}

const isAdmin = () => session?.role === 'admin';
const canEdit = slip => isAdmin() || slip.can_edit === true;
const sections = {
  grade: ['Grading desk', 'Enter a slip and check the saved interval against the paper.'],
  queue: ['Paper queue', 'Check in paper slips, take the next slip or resolve unclear entries.'],
  log: ['Submission log', 'Find, review and correct submitted slips.'],
  board: ['Scoreboard', 'Check the public standings and projector display.'],
  audit: ['Audit grid', 'Review the counting slip for each team and question.'],
  setup: ['Contest setup', 'Manage teams, answers, rules and grading access.']
};

function pageMeta(title, description) {
  document.title = title + ' · Estimathon';
  $('meta[name="description"]').content = description;
}

function renderLogin() {
  pageMeta('Staff sign-in', 'Sign in to grade Estimathon paper slips or try a practice interval.');
  app.innerHTML = `<div class="public-page">
    ${publicHeader()}
    <main id="main" tabindex="-1" class="login-layout">
      <div class="sign-in">
        <h1>Grading desk</h1>
        <p>Your organizer supplies the access code.</p>
        <form id="login-form">
          <div>
      <label for="grader-name">Your name</label>
            <input id="grader-name" name="name" autocomplete="name" maxlength="60" required aria-describedby="login-error"></div>
          <div>
      <label for="access-code">Access code</label>
            <input id="access-code" name="code" type="password" autocomplete="current-password" required aria-describedby="login-error"></div>
          <div id="login-error" role="alert"></div>
          <button class="btn btn-primary" type="submit">Open grading desk ${icon('arrow')}</button>
        </form>
        <p class="field-help">Use one browser tab per grading desk.</p>
        <a class="practice-jump" href="#practice">Try a practice slip ↓</a>
      </div>
      <section id="practice" tabindex="-1" class="practice" aria-labelledby="practice-title">
        <div class="practice-inner">
          <h2 id="practice-title">How many minutes <br>are in a week?</h2>
          <p id="practice-help">Drag the ends of the interval or type your estimates.</p>
          <div class="practice-axis" data-limit="16000">
            <div class="ruler-ticks" aria-hidden="true"></div>
            <div class="ruler-interval" aria-hidden="true"></div>
            <div class="ruler-answer"><span>Answer <b>10,080</b></span></div>
            <input type="range" id="drag-low" aria-label="Adjust minimum" min="1" max="16000" value="5000">
            <input type="range" id="drag-high" aria-label="Adjust maximum" min="1" max="16000" value="12000">
          </div>
          <div class="practice-bounds">
            <div><label for="practice-low">Minimum</label>
              <input id="practice-low" inputmode="numeric" type="number" min="1" max="999999" value="5000"></div>
            <div><label for="practice-high">Maximum</label>
              <input id="practice-high" inputmode="numeric" type="number" min="1" max="999999" value="12000"></div>
            <div class="practice-result">
              <output for="practice-low practice-high" id="practice-verdict"></output>
              <span id="practice-math"></span>
            </div>
          </div>
          <p class="practice-note">Practice slip 09 · Team 12 · Q7 <span>Practice grades aren’t saved.</span></p>
        </div>
      </section>
    </main>
    ${siteFooter()}
  </div>`;
  $('.practice-bounds').addEventListener('input', () => gradeExample());
  $('.practice-axis').addEventListener('input', event => {
    const {id,value}=event.target;
    const side=id==='drag-low'?'low':'high';
    const other=$('#practice-'+(side==='low'?'high':'low')).valueAsNumber;
    const limit=side==='low'?Math.min:Math.max;
    $('#practice-'+side).value=Number.isFinite(other)?limit(Number(value),other):value;
    gradeExample(true);
  });
  gradeExample();
  if(!storageAvailable)$('#login-error').innerHTML='<div class="error-box">Browser storage is unavailable. Allow this site to store data, then try signing in again. A recovery record is required to protect every saved slip.</div>';
}

// Keep the scale still during dragging. Typed bounds can expand the scale.
function gradeExample(dragging=false) {
  const low = $('#practice-low').valueAsNumber, high = $('#practice-high').valueAsNumber;
  const answer = 7 * 24 * 60;
  const verdict = $('#practice-verdict'), axis = $('.practice-axis');
  const valid = [low, high].every(n => Number.isInteger(n) && n > 0 && n <= 999999);
  const good = valid && low <= answer && answer <= high;
  const invalid = !valid || low > high;
  verdict.className = good ? 'good' : 'miss';
  verdict.textContent = !valid ? 'Use integers from 1 to 999,999' : low > high ? 'Minimum exceeds maximum'
    : good ? `Good · ratio ${Math.floor(high / low)}` : 'Miss';
  $('#practice-math').textContent=invalid ? '' : good ? `⌊${num(high)} ÷ ${num(low)}⌋ = ${Math.floor(high/low)}`
    : answer < low ? 'The answer falls below your minimum.' : 'The answer exceeds your maximum.';
  for (const field of document.querySelectorAll('.practice-bounds input')) {
    field.setAttribute('aria-invalid',String(!field.value || !field.validity.valid || low > high));
  }
  axis.classList.toggle('invalid',invalid);
  for (const range of axis.querySelectorAll('input')) range.disabled=invalid;
  if (invalid) return;
  const span=dragging ? Number(axis.dataset.limit) : Math.max(16000,Math.ceil(high/4000)*4000);
  const ticks=$('.ruler-ticks');
  if (!ticks.childElementCount || Number(axis.dataset.limit)!==span) {
    axis.dataset.limit=String(span);
    ticks.innerHTML=Array.from({length:41},(_,i)=>
      `<i>${i%10===0?`<span>${num(i*span/40)}</span>`:''}</i>`).join('');
  }
  for (const [side,value] of [['low',low],['high',high]]) {
    const slider=$('#drag-'+side);
    slider.max=String(Math.min(999999,span));
    slider.value=String(value);
    slider.setAttribute('aria-valuetext',`${num(value)} minutes`);
  }
  axis.style.setProperty('--start', (100 * low / span) + '%');
  axis.style.setProperty('--range', (100 * (high - low) / span) + '%');
  axis.style.setProperty('--truth', (100 * answer / span) + '%');
  axis.classList.toggle('close-bounds',(high-low)/span<.12);
  axis.classList.toggle('wide-scale',answer/span<.25);
}

function renderShell() {
  if (!Object.hasOwn(sections, view) || (view === 'setup' && !isAdmin())) view = 'grade';
  const nav = Object.keys(sections).filter(id => id !== 'setup' || isAdmin());
  app.innerHTML = `<div class="shell">
    <aside class="sidebar">
      <a class="wordmark" href="#grade" aria-label="Estimathon grading desk"><img src="/static/favicon.svg" alt="">Estimathon</a>
      <button type="button" class="btn btn-small" id="menu-toggle" aria-controls="workspace-menu" aria-expanded="false">Menu</button>
      <nav id="workspace-menu" class="nav" aria-label="Workspace">
        ${nav.map(id => `<a href="#${id}" class="nav-link" data-view="${id}">${sections[id][0]}</a>`).join('')}
        <a class="nav-link projector-link" href="/scoreboard" target="_blank" rel="noopener">Open projector ${icon('external')}</a>
      </nav>
    </aside>
    <div class="main-wrap">
      <header class="topbar">
        <strong id="contest-label">${esc(state.settings.contest_name)}</strong>
        <div class="topbar-right">
          <span class="status" data-connection></span>
          <span class="staff-name">${esc(session.name)}</span>
          <button class="btn btn-small" data-action="entry-focus">Entry only</button>
          <button class="btn btn-ghost btn-small" data-action="logout">Sign out</button>
        </div>
      </header>
      <div id="pending-notice" class="pending-strip" role="status" aria-live="polite" hidden></div>
      <main class="main" id="main" tabindex="-1"></main>
      ${siteFooter()}
    </div>
  </div>`;
  $('#menu-toggle').addEventListener('click', event => {
    const toggle = event.currentTarget;
    toggle.setAttribute('aria-expanded', String(toggle.getAttribute('aria-expanded') !== 'true'));
  });
  renderView();
  renderPending();
  connectivity(connected);
}

function renderView() {
  if (!session || !state || !$('#main')) return;
  updateEntryShell();
  $('#menu-toggle').setAttribute('aria-expanded','false');
  pageMeta(view==='board'?'Scoreboard preview':sections[view][0],sections[view][1]);
  document.querySelectorAll('[data-view]').forEach(el => {
    el.classList.toggle('active', el.dataset.view === view);
    if (el.dataset.view === view) el.setAttribute('aria-current','page'); else el.removeAttribute('aria-current');
  });
  if (view === 'grade') renderGrade();
  else if (view === 'queue') renderQueue();
  else if (view === 'log') renderLog();
  else if (view === 'board') renderBoardView();
  else if (view === 'audit') renderAudit();
  else if (view === 'setup' && isAdmin()) renderSetup();
}

function stats() {
  const slips = state.slips || [];
  const good = slips.filter(s => s.good && s.counting).length;
  const mine=slips.filter(s=>s.is_own).length;
  return `<dl class="desk-tally">
    <div><dt>Your slips this session</dt><dd>${num(mine)}</dd></div>
    <div><dt>All slips</dt><dd>${num(slips.length)} / ${num(state.teams.length * state.settings.slip_limit)}</dd></div>
    <div><dt>Good answers</dt><dd>${num(good)}</dd></div>
    <div><dt>Teams</dt><dd>${state.teams.length}</dd></div>
  </dl>`;
}

let stampAudio=null;

async function toggleStampSound(enabled) {
  try {
    if (!enabled) {
      const previous=stampAudio;
      stampAudio=null;
      await previous?.close();
      return;
    }
    stampAudio=new AudioContext();
    await stampAudio.resume();
  } catch {
    stampAudio=null;
    const control=$('#stamp-sound');
    if (control) control.checked=false;
    notify('Save sound is unavailable on this device.',true);
  }
}

function markSaved() {
  $('#readback .readback')?.classList.add('just-saved');
  const ctx=stampAudio;
  if (ctx?.state!=='running') return;
  // A short impact and the softer return of a rubber stamp on a pad.
  const buffer=ctx.createBuffer(1,Math.round(ctx.sampleRate*.12),ctx.sampleRate);
  const sample=buffer.getChannelData(0);
  let pressure=0;
  for (let i=0;i<sample.length;i++) {
    const t=i/ctx.sampleRate;
    pressure=.82*pressure+.18*(Math.random()*2-1);
    sample[i]=pressure*(.68*Math.exp(-90*t)+(t > .043 ? .22*Math.exp(-100*(t-.043)) : 0));
  }
  const source=ctx.createBufferSource();
  source.buffer=buffer;
  source.connect(ctx.destination);
  source.start();
}

function updateReadback() {
  const target=$('#readback');
  if (!target) return;
  const next=readbackMarkup();
  if (target.savedMarkup!==next) {
    target.innerHTML=next;
    target.savedMarkup=next;
  }
}

function renderGrade() {
  const ready = state.teams.length > 0 && state.questions.length > 0;
  const numbered = state.settings.numbered_slips;
  const setupNotice = ready ? '' : `<div class="notice">
    <div><strong>${!state.questions.length?'The answer key has not been saved.':'No teams are registered yet.'}</strong>
    <p>${isAdmin()?'<a href="#setup" data-view="setup">Open Contest setup</a> to enter answers and register teams.':'Ask the organizer to enter answers and register teams.'}</p></div>
  </div>`;
  $('#main').innerHTML = heading('Grading desk', '',
    `<button class="btn" data-action="undo" title="Undo your last unedited submission (F2)">${icon('undo')} Undo last <kbd>F2</kbd></button>`) +
    `${setupNotice}<div class="desk-grid">
      <div>
        <section class="entry-panel">
          ${entryFormMarkup(ready,numbered)}
          <div id="entry-error" role="alert"></div>
        </section>
        <div id="readback" role="status" aria-live="polite" aria-atomic="true">${readbackMarkup()}</div>
        ${workflowEntryTools()}
        <section class="panel section-gap recent-panel">
          <div class="panel-head">
      <h2>Recent slips</h2>
      <a href="#log" data-view="log">Submission log</a></div>
          <div id="recent-slips">${recentMarkup()}</div>
        </section>
      </div>
      <aside class="desk-side">
        <div id="desk-stats">${stats()}</div>
        <div class="team-picker">
          <label for="team-search">Find a team by name or number</label>
          <div class="inline-form">
      <input id="team-search" list="team-options" autocomplete="off">
            <button class="btn" data-action="choose-team">Use team</button></div>
          <datalist id="team-options">${state.teams.map(t=>`<option value="${esc(t.id+' · '+t.name)}"></option>`).join('')}</datalist>
        </div>
        <section class="panel">
          <div class="panel-head">
      <h2>Top teams</h2><small>Lowest score wins</small></div>
          <div id="mini-board">${miniBoard()}</div>
        </section>
        <details class="desk-instructions"><summary>How to enter a slip</summary>
          <p>Separate numbers with spaces. Commas and shorthand are fine. Press Enter and compare the saved bounds with the paper.</p>
          <p>${numbered?'For the same team and question, the highest slip number counts.':'The last entry counts for each team and question.'}</p>
        </details>
        <label class="check-label save-sound"><input type="checkbox" id="stamp-sound" ${stampAudio?'checked':''}>Sound on save</label>
      </aside>
    </div>`;
  $('#stamp-sound').addEventListener('change',event=>toggleStampSound(event.target.checked));
  if(entryMode==='fields'){try{entryFieldDraft=currentEntryFields();}catch(error){entryMode='line';saveEntryPreferences();renderGrade();showEntryError(error.message);return;}}
  syncEntryInputs();
  $('#entry-form button[type=submit]').disabled = !ready || busy;
  if (entryDraft && draftContestId && draftContestId !== state.contest_id) showEntryError('The contest changed while this line was being written. Clear the line and enter the slip again for the new contest.');
  if(entryDraft&&entryDraftNumbered!==null&&entryDraftNumbered!==numbered)showEntryError('The numbered-slip setting changed. Clear this entry and re-enter it using the current format.');
  if (ready) focusEntry();
  renderPending();
  refreshQueue().catch(()=>{});
}

function readbackMarkup() {
  if (!lastReadback) return '';
  const {slip,standing} = lastReadback;
  return `<section class="readback${slip.good?'':' miss'}" >
      <div class="readback-head"><span class="saved-label">${icon("check")} Saved · Slip ${esc(slip.slip_number)}</span><span class="badge ${slip.good?'badge-green':'badge-red'}">${slip.good?'✓ Good interval':slip.invalid_reason?'× Counted as miss':'× Missed answer'}</span></div>
      <h3>${esc(slip.team_name)} <span class="muted">· Team ${esc(slip.team_id)}</span></h3>
      <div class="readback-interval">${esc(interval(slip))}</div>${slip.invalid_reason?`<p class="field-help">Reason: ${esc(slip.invalid_reason)}</p>`:''}<div class="readback-meta"><span>Question <strong>${esc(slip.question)}</strong></span><span>Ratio <strong>${esc(num(slip.ratio))}</strong></span><span>Slips used <strong>${esc(standing?.slips_used??'—')}/${state.settings.slip_limit}</strong></span><span>Score <strong>${esc(num(standing?.score))}</strong></span></div>
      <p class="field-help">${slip.counting===false?'A later slip counts for this question.':'Counting toward the score.'}</p></section>`;
}

function recentMarkup() {
  const slips = [...state.slips].sort((a,b)=>b.id-a.id).slice(0,5);
  if (!slips.length) return empty('No submissions yet','The last five submissions will appear here as slips arrive.');
  return `<div class="table-wrap"><table><caption class="offscreen">Five latest slips</caption><thead><tr><th>Team / Slip</th><th>Question</th><th>Interval</th><th>Result</th></tr></thead><tbody>${slips.map(s=>`<tr><td data-label="Team / Slip"><strong>${esc(s.team_name)}</strong><small>#${esc(s.team_id)} · Slip ${esc(s.slip_number)} · ${esc(s.grader)}</small></td><td data-label="Question">Q${esc(s.question)}</td><td data-label="Interval" class="table-interval">${esc(interval(s))}</td><td data-label="Result"><span class="badge ${s.good?'badge-green':'badge-red'}">${s.good?'Good':'Miss'}</span>${s.counting===false?'<small>Superseded</small>':''}</td></tr>`).join('')}</tbody></table></div>`;
}

function miniBoard() {
  if (!state.standings.length) return empty('No teams yet','Standings appear once teams are added.');
  return state.standings.slice(0,5).map(s=>`<div class="mini-board-row"><span class="mini-rank">${esc(s.rank)}</span><span class="mini-name">${esc(s.team_name)}<small>${s.good_count}/${state.settings.question_count} good answers</small></span><span class="mini-score">${esc(num(s.score))}</span></div>`).join('');
}

// A number on its own is a team ID. Qualifiers match the labels printed on a slip.
function matchesSlipSearch(query, item, fallbackText='') {
  const text = query.trim().toLowerCase();
  if (!text) return true;
  const match = /^(team|slip|question|q)?\s*#?\s*(\d+)$/.exec(text);
  if (!match) return fallbackText.toLowerCase().includes(text);
  const field = match[1] === 'slip' ? item.slip_number ?? item.slip_no
    : ['q','question'].includes(match[1]) ? item.question ?? item.question_no : item.team_id;
  return Number(field) === Number(match[2]);
}

function renderLog() {
  const choices=[['all','All submissions'],['current','Counting'],['replaced','Superseded'],['miss','Misses'],['edited','Corrections'],['mine','My slips']];
  $('#main').innerHTML = heading('Submission log','', isAdmin()?`<button class="btn" data-action="export">${icon('download')} Export workbook</button>`:'') + `
    <section class="log-book">
      <div class="log-tools">
        <div class="search-box">
          <label for="log-search">Team, grader, slip or question</label>
          <input id="log-search" type="search" value="${esc(logSearch)}">
        </div>
        <div><label for="log-filter">Show</label>
          <select id="log-filter">${choices.map(([value,label])=>`<option value="${value}" ${value===logFilter?'selected':''}>${label}</option>`).join('')}</select>
        </div>
        <span class="table-count" id="log-count" role="status"></span>
      </div>
      <details class="log-guidance">
        <summary>Which submissions can I change?</summary>
        <p>${isAdmin()?'Organizers can correct any entry.':'You can correct entries from this sign-in session.'} Superseded slips still use a place. Deleting a direct entry frees its place. Checked-in paper goes back for clarification.</p>
      </details>
      <div id="log-table"></div>
    </section>`;
  $('#log-filter').addEventListener('change',event=>{
    logFilter=event.target.value;
    updateLogTable();
  });
  updateLogTable();
}

function inLogFilter(slip) {
  switch (logFilter) {
    case 'current': return slip.counting;
    case 'replaced': return !slip.counting;
    case 'edited': return slip.version>1;
    case 'mine': return slip.is_own;
    case 'miss': return !slip.good;
    default: return true;
  }
}

function updateLogTable() {
  const focused = document.activeElement.closest('#log-table button[data-id]');
  const query = logSearch.trim().toLowerCase();
  const slips = [...state.slips].sort((a,b)=>b.id-a.id).filter(s=>inLogFilter(s) && matchesSlipSearch(query,s,`Team ${s.team_id} ${s.team_name} ${s.grader} Q${s.question} slip ${s.slip_number}`));
  $('#log-count').textContent = `${num(slips.length)} of ${num(state.slips.length)} ${state.slips.length===1?'submission':'submissions'}`;
  $('#log-table').innerHTML = slips.length ? `<div class="table-wrap"><table><caption class="offscreen">Submitted slips</caption><thead><tr><th>Team</th><th>Slip</th><th>Question</th><th>Interval</th><th>Result</th><th class="numeric">Ratio</th><th>Grader / time</th><th>Actions</th></tr></thead><tbody>${slips.map(s=>`<tr${s.counting===false?' class="table-faded"':''}><td data-label="Team" class="table-team"><strong>${esc(s.team_name)}</strong><small>Team ${esc(s.team_id)}</small></td><td data-label="Slip" class="mono">${esc(s.slip_number)}</td><td data-label="Question">Q${esc(s.question)}</td><td data-label="Interval" class="table-interval">${esc(interval(s))}</td><td data-label="Result"><span class="badge ${s.good?'badge-green':'badge-red'}">${s.good?'Good':'Miss'}</span><small>${s.counting?'Counting':'Superseded'}</small></td><td data-label="Ratio" class="numeric mono">${esc(num(s.ratio))}</td><td data-label="Grader / Time">${esc(s.grader)}<small>${esc(time(s.created_at))}${s.version>1?' · Edited':''}</small></td><td data-label="Actions">${canEdit(s)?`<div class="table-actions"><button class="btn btn-ghost" title="Edit slip" data-action="edit" data-id="${s.id}" aria-label="Edit ${esc(s.team_name)} slip ${s.slip_number}">Edit</button><button class="btn btn-ghost" title="Delete slip" data-action="delete" data-id="${s.id}" aria-label="Delete ${esc(s.team_name)} slip ${s.slip_number}">Delete</button></div>`:'<span class="muted">Read only</span>'}</td></tr>`).join('')}</tbody></table></div>` : empty(state.slips.length?'No matching slips.':'No slips yet.',state.slips.length?'Change the filter or search for a different slip.':'Enter the first slip from the grading desk.');
  if (focused) {
    const replacement = document.querySelector(`#log-table [data-action="${focused.dataset.action}"][data-id="${focused.dataset.id}"]`);
    (replacement || $('#log-search')).focus({preventScroll:true});
  }
}

let boardNumberMeasure;
function compactBoardNumber(value,{width=90,font=20,group=true}={}) {
  const raw=String(value??'0');
  const direct=group?num(raw):raw;
  // Measure the rendered typeface: commas are narrower than digits, and normal totals must stay exact.
  if(!boardNumberMeasure)boardNumberMeasure=document.createElement('canvas').getContext('2d');
  if(boardNumberMeasure)boardNumberMeasure.font=`700 ${font}px Arial, Helvetica, sans-serif`;
  const measured=boardNumberMeasure?boardNumberMeasure.measureText(direct).width:direct.replace(/,/g,'').length*font*.6+(direct.match(/,/g)||[]).length*font*.25;
  if (!/^\d+$/.test(raw) || measured<=width-2) return esc(direct);
  const digits=raw.replace(/^0+(?=\d)/,'');
  const mantissa=digits[0]+(digits.length>1?'.'+digits[1]:'');
  const scale=Math.min(.70,width/(4.2*font*.62));
  return `<span class="compressed-number" style="font-size:${scale}em" title="Exact value: ${esc(raw)}"><span>≈${mantissa}</span><small>×10<sup>${digits.length-1}</sup></small></span>`;
}

// Total scores stay as exact digit strings. Only question penalties use compact notation.
function projectorNumberWidth(value,font) {
  if(!boardNumberMeasure)boardNumberMeasure=document.createElement('canvas').getContext('2d');
  if(boardNumberMeasure)boardNumberMeasure.font=`700 ${font}px Arial, Helvetica, sans-serif`;
  return boardNumberMeasure?boardNumberMeasure.measureText(value).width:value.length*font*.62;
}

function exactProjectorNumber(value,width,font) {
  const raw=String(value??'0'),text=num(raw),lines=[];
  if(!boardNumberMeasure)boardNumberMeasure=document.createElement('canvas').getContext('2d');
  if(boardNumberMeasure)boardNumberMeasure.font=`700 ${font}px Arial, Helvetica, sans-serif`;
  const measure=value=>boardNumberMeasure?boardNumberMeasure.measureText(value).width:value.length*font*.62;
  let line='';
  for(const group of text.match(/[^,]+,?/g)||[text]){
    if(line&&measure(line+group)>width-2){lines.push(line);line='';}
    for(const char of group){
      if(line&&measure(line+char)>width-2){lines.push(line);line='';}
      line+=char;
    }
  }
  if(line)lines.push(line);
  return {lines:lines.length,html:`<span class="exact-board-number" aria-label="Exact total: ${esc(raw)}">${lines.map(part=>`<span>${esc(part)}</span>`).join('')}</span>`};
}

function projectorTotalWidth(teams,width,maximum,font,height,padding) {
  const longest=teams.reduce((a,b)=>String(a.score).length>=String(b.score).length?a:b);
  // A single valid extreme score must fit vertically before row pagination can help.
  while(width<maximum&&exactProjectorNumber(longest.score,width-padding,font).lines*font*1.18+12>height){
    width=Math.min(maximum,width+font*.75);
  }
  return width;
}

function projectorRowPages(entries,columns,height,font) {
  const pages=[];
  let start=0;
  while(start<entries.length){
    let end=start,used=0,column=0;
    while(end<entries.length){
      const needed=entries[end].minimum;
      if(used&&used+needed>height){column++;used=0;}
      if(column>=columns)break;
      used+=needed;end++;
    }
    const page=entries.slice(start,Math.max(start+1,end));
    const partition=limit=>{
      const groups=[];let group=[],used=0;
      for(const entry of page){
        if(group.length&&used+entry.minimum>limit){groups.push(group);group=[];used=0;}
        group.push(entry);used+=entry.minimum;
      }
      if(group.length)groups.push(group);
      return groups;
    };
    let low=Math.max(...page.map(entry=>entry.minimum)),high=Math.max(height,low);
    // Balance the visible columns without reordering the authoritative ranking.
    for(let step=0;step<24;step++){
      const middle=(low+high)/2;
      if(partition(middle).length<=columns)high=middle;else low=middle;
    }
    const groups=partition(high+.01).map(group=>{
      const extra=Math.max(0,Math.min(font*1.2,(height-group.reduce((sum,entry)=>sum+entry.minimum,0))/group.length));
      return group.map(entry=>({...entry,height:entry.minimum+extra}));
    });
    pages.push({start,end:start+page.length,groups});
    start+=page.length;
  }
  return pages;
}

function projectorPageControls(page,index,count,{questionPages=1,firstQuestion=1,lastQuestion=13}={}) {
  return `<div class="round-pagination">${count>1?`<div><button data-action="round-prev" aria-label="Previous teams">‹</button><span id="round-page-label">Rows ${page.start+1}–${page.end} · ${index+1}/${count}</span><button data-action="round-next" aria-label="Next teams">›</button></div>`:''}${questionPages>1?`<div><button data-action="round-question-prev" aria-label="Previous questions">‹</button><span id="round-question-label">Q${firstQuestion}–${lastQuestion} of ${lastBoard.settings.question_count}</span><button data-action="round-question-next" aria-label="Next questions">›</button></div>`:''}</div>`;
}

// Preserve keyboard focus when a live score update changes the page count.
function updateProjectorFooter(footer,html) {
  if(footer.innerHTML===html)return;
  const action=footer.contains(document.activeElement)?document.activeElement.dataset.action:null;
  footer.innerHTML=html;
  const range=['#round-page-label','#round-question-label'].map(id=>$(id)?.textContent).filter(Boolean).join(', ');
  boardText($('#board-range'),range);
  $('#skip-scores').hidden=!footer.querySelector('button');
  if(action)(footer.querySelector(`[data-action="${action}"]`) || $('#main')).focus({preventScroll:true});
}

function boardText(node,text) {
  if(node&&node.textContent!==text)node.textContent=text;
}

function boardTeamLink(team,kind) {
  const id=esc(team.team_id),name=esc(team.team_name);
  const numberClass=kind==='score'?'score-team-id':kind+'-team-number';
  return `<a class="board-team-link" href="/team-results?team_id=${id}" target="_blank" rel="noopener"
    aria-label="${id} ${name} results (opens in a new tab)">
    <span class="${numberClass}">${id}</span> <span class="${kind}-team-name">${name}</span></a>`;
}

function scoreRegion(message) {
  return `<button id="skip-scores" class="skip-link" type="button" ${isProjector?'hidden':''}>Skip to scoreboard controls</button>
    <div id="board-content" role="region" aria-label="Team standings" tabindex="-1">
      <div class="score-empty">${message}</div>
    </div>`;
}

function bindScoreSkip() {
  $('#skip-scores').addEventListener('click',()=>{
    const target=isProjector?$('#projector-round-footer button'):$('#board-order');
    target?.focus();
  });
}

// Leave an unchanged grid intact so selection, scroll position and keyboard focus survive polling.
const boardMarkup=new WeakMap();
function showScoreRows(content,html) {
  if(boardMarkup.get(content)===html)return;
  const active=document.activeElement.closest?.('#board-content tr[data-team-id]');
  const scrollTop=content.scrollTop;
  content.innerHTML=html;
  boardMarkup.set(content,html);
  content.scrollTop=scrollTop;
  if(isProjector)content.tabIndex=content.scrollHeight>content.clientHeight+1?0:-1;
  if(active){
    const link=content.querySelector(`tr[data-team-id="${active.dataset.teamId}"] a`);
    (link||content).focus({preventScroll:true});
  }
}

function scoreboardLegend() {
  return `<div class="score-legend"><div class="score-key"><span><b class="key-good">3</b> Penalty</span><span><b class="key-miss">X</b> Miss</span><span><b class="key-blank">—</b> Not graded</span></div><strong class="score-rule">Lower score wins</strong></div>`;
}

function scoreboardControls() {
  return `<footer class="score-controls"><div class="score-order"><label for="board-order">Order</label><select id="board-order"><option value="team">Team number</option><option value="rank">Rank</option></select></div><div class="score-pagination"><button class="btn btn-icon" data-action="board-prev" aria-label="Previous team page" title="Previous team page (←)">‹</button><div><strong id="board-page-label" role="status">Page 1 / 1</strong><span id="board-team-range"></span></div><button class="btn btn-icon" data-action="board-next" aria-label="Next team page" title="Next team page (→)">›</button></div><div class="question-pagination" id="question-pagination" hidden><button class="btn btn-icon" data-action="question-prev" aria-label="Previous questions">‹</button><span id="board-question-label" role="status"></span><button class="btn btn-icon" data-action="question-next" aria-label="Next questions">›</button></div><div class="score-rotation"><button class="btn btn-small" data-action="board-rotate" aria-pressed="false">Pause pages</button><span id="board-cycle-label"></span></div></footer>`;
}

function scoreboardLayout(board) {
  const content=$('#board-content');
  const width=content?.clientWidth||innerWidth;
  const height=content?.clientHeight||500;
  const large=width>=1500&&innerHeight>=900;
  const phone=width<600;
  const font=large?22:phone?14:18;
  const row=large?44:phone?36:38;
  const head=large?42:36;
  const rank=large?56:phone?36:48;
  const score=large?160:phone?Math.min(96,Math.max(76,Math.floor(width*.25))):128;
  const left=large?96:phone?40:72;
  const questionWidth=large?56:phone?32:40;
  const team=phone?Math.min(144,Math.max(88,width*.3),width-rank-score-left-questionWidth):large?312:width>=1100?232:width>=850?184:160;
  const questionCapacity=Math.max(1,Math.min(24,Math.floor((width-team-rank-score-left)/questionWidth)));
  const questionCount=board.settings.question_count;
  const rows=Math.max(1,Math.floor((height-head-2)/row));
  const pages=Math.max(1,Math.ceil(board.standings.length/rows));
  const questionPages=Math.max(1,Math.ceil(questionCount/questionCapacity));
  return {width,height,font,row,head,team,rank,score,left,rows,pages,questionCapacity,questionPages};
}

function orderedStandings(board) {
  return boardOrder==='team'?[...board.standings].sort((a,b)=>a.team_id-b.team_id):board.standings;
}

function boardContent(board,layout) {
  if(!board.standings.length)return `<div class="score-empty"><strong>Waiting for teams</strong><p>The host is setting up the contest. Graded results will appear here.</p></div>`;
  const rows=orderedStandings(board).slice(boardPage*layout.rows,(boardPage+1)*layout.rows);
  const firstQuestion=boardQuestionPage*layout.questionCapacity+1;
  const questions=Array.from({length:Math.min(layout.questionCapacity,board.settings.question_count-firstQuestion+1)},(_,i)=>firstQuestion+i);
  return `<div class="score-table-area${layout.width<480?' stacked-names':''}"><table class="score-grid" style="--score-row:${layout.row}px;--score-head:${layout.head}px;--score-font:${layout.font}px;--team-id-width:${Math.max(28,String(Math.max(...board.standings.map(s=>s.team_id))).length*layout.font*.6+6)}px"><caption class="offscreen">Contest score grid. Teams are ordered by ${boardOrder==='team'?'team number':'rank'}. Numbers under questions are good-interval penalties, X is a miss, and a dash is unanswered.</caption><colgroup><col style="width:${layout.rank}px"><col style="width:${layout.team}px"><col style="width:${layout.score}px">${questions.map(()=>'<col>').join('')}<col style="width:${layout.left}px"></colgroup><thead><tr><th class="score-rank-heading" scope="col">Rank</th><th scope="col">Team</th><th class="score-total-heading" scope="col">Score</th>${questions.map(q=>`<th scope="col" data-question="${q}">Q${q}</th>`).join('')}<th class="score-left-heading" scope="col">Slips<br>left*</th></tr></thead><tbody>${rows.map(s=>`<tr data-team-id="${s.team_id}"><td class="score-rank"><span class="${s.rank===1?'first-rank':''}">${esc(s.rank)}</span></td><td class="score-team" title="Team ${esc(s.team_id)}: ${esc(s.team_name)}">${boardTeamLink(s,'score')}</td><td class="score-total" title="Exact score: ${esc(s.score)}">${compactBoardNumber(s.score,{width:layout.score-12,font:layout.font*1.15})}</td>${questions.map(q=>{
    const cell=s.question_results?.find(r=>r.question===q);
    const kind=cell?.status==='good'?'good':cell?.status==='miss'?'miss':cell?.status==='blank'?'blank':'unknown';
    return `<td data-question="${q}" class="score-question score-${kind}" title="${kind==='good'?`Q${q}: good interval, exact penalty ${esc(cell.ratio)}`:kind==='miss'?`Q${q}: missed answer`:kind==='blank'?`Q${q}: no graded slip`:`Q${q}: detail unavailable`}">${kind==='good'?compactBoardNumber(cell.ratio,{width:(layout.width-layout.rank-layout.team-layout.score-layout.left)/questions.length-12,font:layout.font,group:false}):kind==='miss'?'X':kind==='blank'?'—':'?'}</td>`;
  }).join('')}<td class="score-left" title="${s.slips_used} of ${board.settings.slip_limit} slips graded"><strong>${Math.max(0,board.settings.slip_limit-s.slips_used)}</strong></td></tr>`).join('')}</tbody></table></div>`;
}

function boardStatus() {
  const status=$('#projector-status');
  if(status){
    status.className=`projector-status ${!boardOnline?'is-offline':lastBoard?.frozen?'is-frozen':'is-live'}`;
    const held=isProjector&&projectorFrame?.display.mode==='round'?' · clock held':'';
    const message=!boardOnline?(lastBoard?`Offline · ${lastBoard.frozen?'frozen':'saved'} scores${held}`:'Offline · retrying'):lastBoard?.frozen?'Scores frozen':'Live scores';
    if(status.textContent!==message)status.textContent=message;
  }
  const sync=$('#projector-sync');
  boardText(sync,boardLastConnected?`${boardOnline?'Updated':'Last update'} ${time(boardLastConnected)}`:boardOnline?'Connecting to the host…':'');
  updateBoardControls();
  updatePresentationClock();
}

function presentationTime() {
  const display=projectorFrame?.display;
  if(!display)return {seconds:0,phase:'ready'};
  let seconds=display.remaining_seconds;
  if(display.phase==='running'){
    const end=Date.parse(display.ends_at), server=Date.parse(display.server_now);
    const remaining=Number.isFinite(end)&&Number.isFinite(server)?Math.max(0,(end-server)/1000):seconds;
    seconds=Math.max(0,Math.ceil(remaining-((presentationHeldAt??performance.now())-presentationReceivedAt)/1000));
  }
  return {seconds,phase:display.phase==='running'&&seconds===0?'finalising':display.phase};
}

function clockText(seconds) {
  return `${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`;
}

function phaseText(phase) {
  return {ready:'Ready to begin',running:'Round in progress',paused:'Clock paused',finalising:'Time called · grading continues',final:'Final results'}[phase]||'Ready to begin';
}

function updatePresentationClock() {
  const connectionNote=$('#presentation-connection');
  if(!projectorFrame){
    if(!presentationOnline){
      boardText(connectionNote,'Clock unavailable. Retrying automatically.');
      boardText($('#presentation-phase'),'Offline');
      boardText($('#projector-phase'),'Waiting for clock');
    }
    return;
  }
  const {seconds,phase}=presentationTime();
  for(const selector of ['#projector-clock','#presentation-clock']){
    const target=$(selector);
    if(target&&target.textContent!==clockText(seconds)){
      target.textContent=clockText(seconds);
      target.setAttribute('datetime',`PT${seconds}S`);
    }
  }
  for(const selector of ['#projector-phase','#presentation-phase']){
    const target=$(selector);
    if(target&&target.dataset.phase!==phase){target.textContent=phaseText(phase);target.dataset.phase=phase;}
  }
  const clock=$('#projector-clock');
  if(clock)clock.classList.toggle('clock-urgent',phase==='running'&&seconds<=60);
  boardText(connectionNote,presentationOnline?'Clock synced':'Connection lost. The clock will update when reconnected.');
  // Deadline expiry is display-only. The organizer can still grade the final papers.
  if($('#presentation-controls'))updatePresentationButtons(phase);
}

function acceptPresentation(frame) {
  projectorFrame=frame;
  presentationReceivedAt=performance.now();
  presentationHeldAt=null;
  presentationOnline=true;
  updatePresentationControls();
  updatePresentationClock();
}

function presentationControls() {
  if(!isAdmin())return '';
  const board=view==='board';
  const title=board?'<h2 class="sr-only">Round clock</h2>':
    '<div class="panel-head"><h2>Round clock</h2><a class="btn btn-small" href="/scoreboard" target="_blank" rel="noopener">Open projector</a></div>';
  return `<section id="presentation-controls" class="presentation-panel ${board?'board-clock':'panel'}">
    ${title}
    <div class="clock-tools">
      <div class="presentation-summary">
        <time id="presentation-clock"></time>
        <div><strong id="presentation-phase">Connecting…</strong><p id="presentation-connection" role="status" class="field-help">Loading the shared clock…</p></div>
        ${board?'<button id="clock-toggle" type="button" class="btn" aria-expanded="false" aria-controls="clock-actions presentation-duration-form reveal-effect" aria-label="Round controls">Controls</button>':''}
      </div>
      <div class="presentation-actions" id="clock-actions">
        <button class="btn btn-primary" data-action="presentation" data-presentation="start" disabled>Start contest</button>
        <button class="btn" data-action="presentation" data-presentation="pause" hidden>Pause clock</button>
        <button class="btn btn-primary" data-action="presentation" data-presentation="resume" hidden>Resume clock</button>
        <button class="btn" data-action="presentation" data-presentation="end" hidden>End round</button>
        <button class="btn" data-action="presentation" data-presentation="reveal" disabled aria-describedby="reveal-effect">Show final rankings</button>
        <button class="btn" data-action="presentation" data-presentation="round" hidden>Back to question grid</button>
      </div>
      <form id="presentation-duration-form" class="presentation-duration">
        <label for="round-duration">Minutes</label>
        <input id="round-duration" type="number" min="1" max="240" step="1" value="30" required disabled>
        <button class="btn btn-small" type="submit" disabled>Set clock</button>
      </form>
    </div>
    <p id="reveal-effect" class="field-help">Showing final rankings ends the round and unfreezes scores. Grading stays open.</p>
    <p id="presentation-pending" class="presentation-warning" hidden></p>
  </section>`;
}

function updatePresentationButtons(phase=presentationTime().phase) {
  const display=projectorFrame?.display;
  if(!display)return;
  const visibility={start:phase==='ready',pause:phase==='running',resume:phase==='paused',end:['ready','running','paused'].includes(phase),reveal:display.mode!=='final',round:display.mode==='final'};
  document.querySelectorAll('[data-action="presentation"]').forEach(button=>{
    button.hidden=!visibility[button.dataset.presentation];
    button.disabled=!presentationOnline||busy||Boolean(pending);
  });
  const effect=$('#reveal-effect');
  if(effect)effect.hidden=!visibility.reveal;
  const duration=$('#round-duration');
  if(duration)duration.disabled=phase==='running'||busy||Boolean(pending)||!presentationOnline;
  const save=$('#presentation-duration-form button');
  if(save)save.disabled=duration?.disabled??true;
}

function updatePresentationControls() {
  if(!$('#presentation-controls')||!projectorFrame)return;
  const input=$('#round-duration');
  if(input&&document.activeElement!==input&&presentationDurationDraft===null)input.value=String(projectorFrame.display.duration_seconds/60);
  const warning=$('#presentation-pending');
  const pendingCount=(projectorFrame.pending||[]).reduce((sum,item)=>sum+item.count,0);
  if(warning){
    warning.hidden=pendingCount===0&&projectorFrame.pending!==null;
    warning.textContent=projectorFrame.pending===null?'Public scores are frozen. Check the paper queue before revealing final rankings.':`${pendingCount} recorded paper${pendingCount===1?' is':'s are'} still waiting for grading or clarification. Check them before revealing final rankings.`;
  }
  updatePresentationButtons();
}

async function refreshPresentation() {
  if(!isAdmin()||!['board','setup'].includes(view))return;
  const request=++presentationRequest;
  const token=session?.token;
  try {
    const frame=await api('/api/projector');
    if(request!==presentationRequest||token!==session?.token||!['board','setup'].includes(view))return;
    acceptPresentation(frame);
  } catch(error) {
    if(request!==presentationRequest)return;
    presentationHeldAt??=performance.now();
    presentationOnline=false;
    updatePresentationClock();
  }
}

async function changePresentation(action,durationSeconds) {
  noPending();
  if(!isAdmin()||!projectorFrame||!presentationOnline)throw new Error('Wait for the projector controls to reconnect.');
  presentationRequest++; // An older read must not overwrite a clock action's response.
  const body={action,version:projectorFrame.display.version};
  if(durationSeconds!==undefined)body.duration_seconds=durationSeconds;
  await beginChange('presentation','POST','/api/presentation',body,{label:`Projector: ${action.replace('_',' ')}`});
  await refreshPresentation();
  updatePresentationButtons();
}

function roundBoardLayout(teams) {
  const content=$('#board-content'),width=content.clientWidth,height=content.clientHeight;
  // A small field can use larger type while leaving room for all 13 standard questions.
  const denseFont=width>=3000?34:width>=1500?18:14;
  const font=teams.length<=12&&width>=720?
    Math.max(denseFont,Math.floor(Math.min(48,width/48,height/(teams.length*1.5+3)))):denseFont;
  const gap=width>=3000?32:16;
  const columns=width>=1100&&teams.length>24&&lastBoard.settings.question_count<=16?2:1;
  const panel=(width-gap*(columns-1))/columns;
  // Reserve a readable question and both totals before paging the remaining questions.
  const compact=panel<480;
  const rank=Math.max(compact?36:font*2.4,projectorNumberWidth(String(teams.length),font)+8);
  const team=compact?Math.min(132,Math.floor(panel*.32)):Math.min(font*11,Math.max(font*7,panel*.21));
  const graded=compact?52:font*4.2;
  const stacked=team<font*9||teams.some(t=>String(t.team_id).length>4&&team<font*11);
  const head=Math.ceil(font*2.2),usable=Math.max(1,height-head-2);
  // Leave ordinary ten-digit totals and two-digit penalties on a single line.
  const minimumQuestion=Math.max(projectorNumberWidth('Q'+lastBoard.settings.question_count,Math.max(12,font*.75))+3,font*1.55,...Array.from({length:10},(_,digit)=>projectorNumberWidth(String(digit).repeat(2),font)+8));
  const maximumTotal=panel-team-rank-graded-minimumQuestion;
  const minimumTotal=Math.min(maximumTotal,compact?84:Math.max(font*7.8,projectorNumberWidth('9,999,999,999',font)+16));
  const total=projectorTotalWidth(teams,minimumTotal,maximumTotal,font,usable,14);
  const questionCapacity=Math.max(1,Math.min(lastBoard.settings.question_count,Math.floor((panel-team-total-rank-graded)/minimumQuestion)));
  const questionWidth=(panel-team-total-rank-graded)/questionCapacity;
  const entries=teams.map(team=>{
    const score=exactProjectorNumber(team.score,total-14,font);
    return {team,score:score.html,minimum:Math.max(stacked?font*2.5+4:font*1.45+1,score.lines*font*1.18+6)};
  });
  const pagination=projectorRowPages(entries,columns,usable,font);
  return {width,height,font,gap,columns,panel,team,total,rank,graded,stacked,questionWidth,questionCapacity,head,pagination,
    questionPages:Math.max(1,Math.ceil(lastBoard.settings.question_count/questionCapacity)),pages:pagination.length};
}

function paintRoundBoard() {
  const content=$('#board-content'),footer=$('#projector-round-footer');
  if(!content||!lastBoard)return;
  const teams=[...lastBoard.standings].sort((a,b)=>a.rank-b.rank||a.team_id-b.team_id);
  footer.hidden=false;
  if(!teams.length){roundPage=roundQuestionPage=0;roundLayout=null;showScoreRows(content,'<div class="score-empty"><strong>Waiting for teams</strong><p>Question results will appear once the roster is ready.</p></div>');updateProjectorFooter(footer,roundLegend());return;}
  const layout=roundBoardLayout(teams);
  roundLayout=layout;
  roundPage=Math.min(roundPage,layout.pages-1);roundQuestionPage=Math.min(roundQuestionPage,layout.questionPages-1);
  const firstQuestion=roundQuestionPage*layout.questionCapacity+1;
  const questions=Array.from({length:Math.min(layout.questionCapacity,lastBoard.settings.question_count-firstQuestion+1)},(_,index)=>firstQuestion+index);
  const page=layout.pagination[roundPage];
  const teamIdWidth=Math.max(layout.font*1.6, String(Math.max(...teams.map(t=>t.team_id))).length*layout.font*.56+6);
  showScoreRows(content,`<div class="round-columns${layout.stacked?' stacked-names':''}" style="--team-id-width:${teamIdWidth}px;--round-columns:${layout.columns};--round-gap:${layout.gap}px;--round-header:${layout.head}px;--round-font:${layout.font}px">${page.groups.map(rows=>{
    return `<section class="round-list" aria-label="Ranked teams"><table class="round-table"><caption class="offscreen">Latest graded results, in rank order with first place first. Read down each column, then across. Numbers are correct interval penalties, X is a miss, and a dash means no graded result. Totals show every digit.</caption><colgroup><col style="width:${layout.rank}px"><col style="width:${layout.team}px">${questions.map(()=>`<col style="width:${layout.questionWidth}px">`).join('')}<col style="width:${layout.total}px"><col style="width:${layout.graded}px"></colgroup><thead><tr><th scope="col" class="round-rank-heading">Rank</th><th scope="col">Team # / Name</th>${questions.map(q=>`<th scope="col">Q${q}</th>`).join('')}<th scope="col" class="round-total-heading">Total</th><th scope="col">Slips graded</th></tr></thead><tbody>${rows.map(({team,score,height})=>`<tr data-team-id="${team.team_id}" class="${height>96?'tall-score':''}" style="--projector-row:${height}px"><td class="round-rank"><span class="${team.rank===1?'first-rank':''}">${esc(team.rank)}</span></td><th scope="row" class="round-team" title="Team ${esc(team.team_id)}: ${esc(team.team_name)}">${boardTeamLink(team,'round')}</th>${questions.map(question=>{
      const cell=team.question_results?.find(item=>item.question===question);
      const kind=cell?.status==='good'?'good':cell?.status==='miss'?'miss':'blank';
      const label=kind==='good'?`Q${question}: good interval, penalty ${cell.ratio}`:kind==='miss'?`Q${question}: missed answer`:`Q${question}: no graded result yet`;
      return `<td data-question="${question}" class="round-question round-${kind}" aria-label="${esc(label)}" title="${esc(label)}">${kind==='good'?compactBoardNumber(cell.ratio,{width:layout.questionWidth-6,font:layout.font,group:false}):kind==='miss'?'X':'—'}</td>`;
    }).join('')}<td class="round-total" title="Exact total: ${esc(team.score)}">${score}</td><td class="round-graded" title="${team.slips_used} slips graded out of the ${lastBoard.settings.slip_limit}-slip allowance">${team.slips_used}/${lastBoard.settings.slip_limit}</td></tr>`).join('')}</tbody></table></section>`;
  }).join('')}</div>`);
  updateProjectorFooter(footer,`${roundLegend()}${layout.pages>1||layout.questionPages>1?projectorPageControls(page,roundPage,layout.pages,{questionPages:layout.questionPages,firstQuestion,lastQuestion:questions.at(-1)}):''}`);
  requestAnimationFrame(()=>{
    if(isProjector&&projectorFrame?.display.mode!=='final'&&
      (Math.abs(content.clientHeight-layout.height)>1||content.clientWidth!==layout.width))paintRoundBoard();
  });
}

function roundLegend() {
  return `<div class="round-legend"><span><b class="key-good">3</b> Penalty</span><span><b class="key-miss">X</b> Miss</span><span><b class="key-blank">—</b> Not graded</span><strong>Lower total wins</strong></div>`;
}

function turnRoundPage(direction,questions=false) {
  const content=$('#board-content');
  if(content)content.scrollTop=0;
  if(projectorFrame?.display.mode==='final'){
    if(rankLayout&&!questions){rankPage=(rankPage+direction+rankLayout.pages)%rankLayout.pages;paintRankBoard();}
    return;
  }
  if(!roundLayout)return;
  if(questions)roundQuestionPage=(roundQuestionPage+direction+roundLayout.questionPages)%roundLayout.questionPages;
  else roundPage=(roundPage+direction+roundLayout.pages)%roundLayout.pages;
  paintRoundBoard();
}

function updateBoardControls() {
  if(!lastBoard||!boardLastLayout)return;
  const layout=boardLastLayout;
  const label=$('#board-page-label');
  const skip=$('#skip-scores');
  if(skip)skip.hidden=!lastBoard.standings.length;
  boardText(label,`Page ${boardPage+1} / ${layout.pages}`);
  const rows=orderedStandings(lastBoard).slice(boardPage*layout.rows,(boardPage+1)*layout.rows);
  const range=$('#board-team-range');
  boardText(range,rows.length?(boardOrder==='team'?`Teams ${rows[0].team_id}–${rows[rows.length-1].team_id}`:`Positions ${boardPage*layout.rows+1}–${boardPage*layout.rows+rows.length}`):'No teams yet');
  for(const action of ['board-prev','board-next']){const button=$(`[data-action="${action}"]`);if(button)button.disabled=layout.pages<=1;}
  const pages=$('.score-pagination');
  if(pages)pages.hidden=layout.pages<=1;
  const rotationControls=$('.score-rotation');
  if(rotationControls)rotationControls.hidden=!lastBoard.standings.length||layout.pages*layout.questionPages<=1;
  const questions=$('#question-pagination');
  if(questions)questions.hidden=!lastBoard.standings.length||layout.questionPages<=1;
  boardText($('#board-question-label'),`Q${boardQuestionPage*layout.questionCapacity+1}–${Math.min(lastBoard.settings.question_count,(boardQuestionPage+1)*layout.questionCapacity)} of ${lastBoard.settings.question_count}`);
  const rotation=$('[data-action="board-rotate"]');
  if(rotation){boardText(rotation,boardRotating?'Pause pages':'Rotate pages');rotation.setAttribute('aria-pressed',String(boardRotating));rotation.disabled=layout.pages*layout.questionPages<=1;}
  const cycle=$('#board-cycle-label');
  boardText(cycle,layout.pages*layout.questionPages<=1?'All teams shown':!boardOnline?'Rotation held offline':!boardRotating?'Rotation paused':`Next in ${Math.max(1,Math.ceil((boardNextPageAt-Date.now())/1000))}s`);
  if($('#board-order'))$('#board-order').value=boardOrder;
}

function paintRankBoard() {
  const content=$('#board-content'),footer=$('#projector-round-footer');
  if(!lastBoard||!content)return;
  const teams=[...lastBoard.standings].sort((a,b)=>a.rank-b.rank||a.team_id-b.team_id);
  if(!teams.length){rankPage=0;rankLayout=null;showScoreRows(content,'<div class="score-empty"><strong>Waiting for teams</strong><p>Standings will appear when the host loads the roster.</p></div>');footer.hidden=true;updateProjectorFooter(footer,'');return;}
  const width=content.clientWidth,height=content.clientHeight;
  const gap=width>=2400?32:width>=1000?16:8;
  const minimumColumn=width>=2400?640:width>=1500?420:width>=900?350:260;
  const columns=Math.min(Math.ceil(teams.length/20),Math.max(1,Math.floor((width+gap)/(minimumColumn+gap))));
  const columnWidth=(width-gap*(columns-1))/columns;
  const denseFont=width>=3000?40:width>=1500?26:18;
  const font=teams.length<=12?Math.max(denseFont,Math.floor(Math.min(52,width/36,height/(teams.length*1.5+2)))):denseFont;
  const scoreFont=font*1.05,headerHeight=Math.ceil(font*1.7),usable=Math.max(1,height-headerHeight-2);
  const rankWidth=Math.max(30,font*2.6),padding=width>=2400?32:20;
  const minimumScore=Math.max(font*7.8,projectorNumberWidth('9,999,999,999',scoreFont)+padding+2);
  const maximumScore=columnWidth-rankWidth-font*5.5;
  const scoreWidth=projectorTotalWidth(teams,Math.min(minimumScore,columnWidth*.4,maximumScore),maximumScore,scoreFont,usable,padding);
  const numberWidth=Math.max(24,String(Math.max(...teams.map(t=>t.team_id))).length*font*.56+8);
  const stacked=columnWidth-rankWidth-scoreWidth<numberWidth+font*6;
  const entries=teams.map(team=>{
    const score=exactProjectorNumber(team.score,scoreWidth-padding,scoreFont);
    return {team,score:score.html,minimum:Math.max(stacked?font*2.5+4:font*1.45+1,score.lines*scoreFont*1.18+6)};
  });
  const pagination=projectorRowPages(entries,columns,usable,font);
  rankLayout={pages:pagination.length};rankPage=Math.min(rankPage,pagination.length-1);
  const page=pagination[rankPage];
  showScoreRows(content,`<div class="rank-columns${stacked?' stacked-names':''}" style="--rank-columns:${columns};--rank-gap:${gap}px;--rank-header:${headerHeight}px;--rank-font:${font}px;--rank-id-width:${numberWidth}px">${page.groups.map(rows=>{
    return `<section class="rank-list" aria-label="Ranked teams"><table class="rank-table"><colgroup><col style="width:${rankWidth}px"><col><col style="width:${scoreWidth}px"></colgroup><thead><tr><th scope="col">Rank</th><th scope="col">Team # / Name</th><th scope="col">Total</th></tr></thead><tbody>${rows.map(({team,score,height})=>`<tr data-team-id="${team.team_id}" class="${height>96?'tall-score':''}" style="--projector-row:${height}px"><td class="rank-position"><span class="${team.rank===1?'first-rank':''}">${esc(team.rank)}</span></td><td class="rank-team" title="Team ${esc(team.team_id)}: ${esc(team.team_name)}">${boardTeamLink(team,'rank')}</td><td class="rank-score" title="Exact total: ${esc(team.score)}">${score}</td></tr>`).join('')}</tbody></table></section>`;
  }).join('')}</div>`);
  footer.hidden=pagination.length===1;
  updateProjectorFooter(footer,pagination.length>1?projectorPageControls(page,rankPage,pagination.length):'');
  requestAnimationFrame(()=>{
    if(isProjector&&projectorFrame?.display.mode==='final'&&
      (Math.abs(content.clientHeight-height)>1||content.clientWidth!==width))paintRankBoard();
  });
}

function paintBoard() {
  if(!lastBoard||!$('#board-content'))return;
  const teams=lastBoard.standings;
  $('#board-content').classList.toggle('has-leaders',teams.length===1||teams.some(team=>team.rank!==1));
  if(isProjector){
    const final=projectorFrame?.display.mode==='final';
    $('.projector-shell').classList.toggle('rank-projector',final);
    $('.projector-shell').classList.toggle('round-projector',!final);
    $('.projector-timer').hidden=final;
    if(final)paintRankBoard();else paintRoundBoard();
    return;
  }
  const layout=scoreboardLayout(lastBoard);
  boardPage=Math.min(boardPage,layout.pages-1);
  boardQuestionPage=Math.min(boardQuestionPage,layout.questionPages-1);
  boardLastLayout=layout;
  const content=$('#board-content');
  showScoreRows(content,boardContent(lastBoard,layout));
  updateBoardControls();
  // Question navigation may add a footer line on small screens; measure after it settles.
  requestAnimationFrame(()=>{
    if(!$('#board-content')||!lastBoard)return;
    const measured=scoreboardLayout(lastBoard);
    if(measured.rows!==layout.rows||measured.questionCapacity!==layout.questionCapacity)paintBoard();
  });
}

function changeBoardPage(direction,questions=false) {
  if(!boardLastLayout)return;
  boardRotating=false;
  if(questions)boardQuestionPage=(boardQuestionPage+direction+boardLastLayout.questionPages)%boardLastLayout.questionPages;
  else boardPage=(boardPage+direction+boardLastLayout.pages)%boardLastLayout.pages;
  boardNextPageAt=Date.now()+12000;
  paintBoard();
}

async function renderBoardView() {
  const freeze=isAdmin()?`<button class="btn" data-action="freeze">${state.settings.frozen?'Unfreeze board':'Freeze board'}</button>`:'';
  $('#main').innerHTML=heading('Scoreboard','',`${freeze}<a class="btn btn-primary board-open-projector" href="/scoreboard" target="_blank" rel="noopener">Open projector ${icon('external')}</a>`)+`
    <section class="staff-scoreboard" aria-label="Public scores">
      <div class="board-info">
        <div class="staff-board-status">
          <span id="projector-status" role="status" class="projector-status">Connecting…</span><span id="projector-sync"></span>
        </div>
        ${scoreboardLegend()}
      </div>
      ${scoreRegion('Connecting to the host…')}
      ${scoreboardControls()}
      <p class="score-footnote">* Only graded slips count. Tied teams share a rank. ≈ marks a shortened number.</p>
    </section>`;
  bindScoreSkip();
  if(isAdmin()){
    $('.page-heading',$('#main')).insertAdjacentHTML('afterend',presentationControls());
    const toggle=$('#clock-toggle');
    toggle.addEventListener('click',()=>{
      toggle.setAttribute('aria-expanded',String(toggle.getAttribute('aria-expanded')!=='true'));
    });
  }
  if(lastBoard){paintBoard();boardStatus();}
  await Promise.all([refreshBoard(),refreshPresentation()]);
}

function renderProjector() {
  document.body.classList.add('projector-mode');
  app.innerHTML=`<main id="main" tabindex="-1" class="projector-shell round-projector">
    <header class="projector-header">
      <div class="projector-title">
        <a class="projector-brand" href="/" aria-label="Apex Fund home"><img src="/static/favicon.svg" width="48" height="48" alt=""></a>
        <div><h1 id="projector-title">Estimathon</h1><p id="projector-subtitle">Question results</p></div>
      </div>
      <div class="projector-timer"><time id="projector-clock"></time><span id="projector-phase">Connecting…</span></div>
      <div class="projector-live"><span id="projector-status" role="status" class="projector-status">Connecting…</span><span id="projector-sync"></span></div>
      <div class="projector-actions">
        <button class="projector-fullscreen" data-action="fullscreen" title="Full screen (F)" aria-label="Full screen" aria-pressed="false">
          <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6"/></svg>
        </button>
        <details class="projector-menu">
          <summary>Menu</summary>
          <nav aria-label="Scoreboard">
            <a href="/team-results">Team results</a>
            <a id="projector-signup-link" href="/register" hidden>Register a team</a>
            <a href="/privacy">Privacy</a>
            <a href="/terms">Terms</a>
            <small>© ${new Date().getFullYear()} Apex Fund</small>
          </nav>
        </details>
      </div>
    </header>
    <div id="board-range" role="status" class="offscreen"></div>
    ${scoreRegion('Connecting to the grading server…')}
    <footer id="projector-round-footer" class="round-footer"></footer>
  </main>`;
  bindScoreSkip();
  const fullscreen=$('.projector-fullscreen');
  fullscreen.hidden=!document.fullscreenEnabled;
  document.addEventListener('fullscreenchange',()=>{
    const active=Boolean(document.fullscreenElement);
    fullscreen.setAttribute('aria-pressed',String(active));
    fullscreen.title=active?'Exit full screen (F)':'Full screen (F)';
  });
  const menu=$('.projector-menu');
  document.addEventListener('click',event=>{if(!menu.contains(event.target))menu.open=false;});
  menu.addEventListener('focusout',event=>{if(!menu.contains(event.relatedTarget))menu.open=false;});
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&menu.open){menu.open=false;$('summary',menu).focus();}
  });
  const signup=document.createElement('aside');
  signup.id='projector-registration';
  signup.className='projector-registration';
  signup.hidden=true;
  signup.setAttribute('aria-label','Team registration');
  signup.innerHTML=`<a id="projector-registration-link" target="_blank" rel="noopener"><img id="projector-registration-qr" width="160" height="160" alt="Scan to open team sign-up"><span><strong>Team sign-up</strong><span>Scan to register your team</span><small>One person per team</small></span></a>`;
  $('.projector-title').after(signup);
  const toggle=document.createElement('button');
  toggle.id='projector-registration-toggle';
  toggle.className='projector-registration-toggle';
  toggle.type='button';
  toggle.textContent='Add teams';
  toggle.disabled=true;
  toggle.hidden=true;
  toggle.setAttribute('aria-controls','projector-registration');
  toggle.setAttribute('aria-expanded','false');
  toggle.addEventListener('click',()=>{
    projectorRegistrationRequested=!projectorRegistrationRequested;
    updateProjectorRegistration();
  });
  signup.after(toggle);
  toggle.insertAdjacentHTML('afterend','<p id="projector-local-signup" hidden>Sign-up is available <a href="/register" target="_blank" rel="noopener">on this computer</a> only.</p>');
  const qr=$('#projector-registration-qr');
  let failed=false;
  qr.addEventListener('load',()=>{
    failed=false;
    updateProjectorRegistration();
  });
  qr.addEventListener('error',()=>{
    showProjectorRegistration(false);
    qr.removeAttribute('src');
    if(projectorRegistrationRequested&&!failed)notify('The sign-up QR could not load. Retrying automatically.',true);
    failed=true;
  });
  refreshBoard();
  refreshProjectorRegistration();
}

function showProjectorRegistration(visible) {
  const signup=$('#projector-registration');
  $('#projector-registration-toggle')?.setAttribute('aria-expanded',String(visible));
  if(!signup||signup.hidden===!visible)return;
  signup.hidden=!visible;
  paintBoard();
}

function updateProjectorRegistration() {
  const toggle=$('#projector-registration-toggle'),qr=$('#projector-registration-qr');
  if(!toggle||!qr)return;
  const url=registrationURL();
  const local=$('#projector-local-signup');
  const localWasHidden=local.hidden,wasHidden=toggle.hidden;
  local.hidden=!projectorRegistrationAvailable||Boolean(url);
  $('#projector-signup-link').hidden=!projectorRegistrationAvailable;
  if(!url)projectorRegistrationRequested=false;
  boardText(toggle,projectorRegistrationRequested?'Hide QR':'Add teams');
  toggle.disabled=!url||(!projectorRegistrationRequested&&!projectorRegistrationAvailable);
  toggle.hidden=toggle.disabled;
  toggle.title=projectorRegistrationRequested?'Hide the team sign-up QR':'Show the team sign-up QR';
  const requested=projectorRegistrationRequested&&projectorRegistrationAvailable;
  if(requested){
    const source='/api/qr?url='+encodeURIComponent(url);
    if(qr.getAttribute('src')!==source){
      showProjectorRegistration(false);
      $('#projector-registration-link').href=url;
      qr.src=source;
    }
  }
  showProjectorRegistration(requested&&qr.complete&&qr.naturalWidth>0);
  if(wasHidden!==toggle.hidden||localWasHidden!==local.hidden)paintBoard();
}

async function refreshProjectorRegistration() {
  if(!isProjector||projectorRegistrationLoading)return;
  projectorRegistrationLoading=true;
  try {
    const status=await api('/api/registration',{timeoutMs:5000});
    projectorRegistrationAvailable=status.open===true&&status.remaining>0;
    updateProjectorRegistration();
  } catch {
    projectorRegistrationAvailable=false;
    updateProjectorRegistration();
  } finally {
    projectorRegistrationLoading=false;
  }
}

async function refreshBoard() {
  const request=++boardRequest;
  try {
    const payload=await api(isProjector?'/api/projector':'/api/scoreboard');
    if(request!==boardRequest||(!isProjector&&view!=='board'))return;
    const board=isProjector?payload.board:payload;
    if(isProjector)acceptPresentation(payload);
    const reconnecting=!boardOnline;
    lastBoard=board;
    boardOnline=true;
    boardLastConnected=new Date().toISOString();
    if(reconnecting)boardNextPageAt=Date.now()+12000;
    if(isProjector){
      boardText($('#projector-title'),board.settings.contest_name||'Estimathon');
      const mode=payload.display.mode==='final'?'Final rankings':'Rank order';
      boardText($('#projector-subtitle'),`${mode} · ${board.standings.length} ${board.standings.length===1?'team':'teams'}`);
    }
    paintBoard();
    boardStatus();
  } catch(error) {
    if(request!==boardRequest||(!isProjector&&view!=='board'))return;
    if(isProjector){presentationHeldAt??=performance.now();presentationOnline=false;}
    boardOnline=false;
    boardStatus();
    if(!lastBoard&&$('#board-content'))$('#board-content').innerHTML=`<div class="score-empty"><strong>Waiting for the host</strong><p>${esc(error.message)} Retrying automatically.</p></div>`;
  }
}

async function renderAudit() {
  const rule = state.settings.numbered_slips ? 'highest numbered' : 'last entered';
  $('#main').innerHTML = heading('Audit grid', `The ${rule} active slip counts for each question.`) +
    `<section class="audit-index">
    <div class="audit-tools">
      <div class="search-box"><label for="audit-search">Team name or number</label>
        <input id="audit-search" type="search" value="${esc(auditSearch)}"></div>
      <div><label for="audit-question">Question</label>
        <select id="audit-question" disabled><option value="">All questions</option></select></div>
      <div id="audit-count" class="table-count" role="status"></div>
    </div><div id="audit-content"><p class="empty">Checking counted submissions…</p></div></section>`;
  await updateAudit();
}

async function updateAudit() {
  const request=++auditRequest;
  const token=session?.token;
  try {
    const data = await api('/api/audit');
    if (!$('#audit-content')||view!=='audit'||request!==auditRequest||token!==session?.token) return;
    const question=$('#audit-question');
    const keys=data.questions.map(String);
    if (!keys.includes(auditQuestion)) auditQuestion='';
    if (question.dataset.keys!==keys.join(',')) {
      question.replaceChildren(new Option('All questions',''), ...keys.map(key=>new Option('Q'+key,key)));
      question.dataset.keys=keys.join(',');
    }
    question.value=auditQuestion;
    question.disabled=!keys.length;
    const renderMatches=()=>{
      const search=auditSearch;
      const teams=data.teams.filter(team=>matchesSlipSearch(search,{team_id:team.id},`Team ${team.id} ${team.name}`));
      const index=keys.indexOf(auditQuestion);
      const answered=index<0 ? 0 : teams.filter(t=>t.cells[index]?.slip_id!=null).length;
      $('#audit-count').textContent=index<0 ? `${teams.length} of ${data.teams.length} teams`
        : `${answered} of ${teams.length} teams answered Q${auditQuestion}`;
      $('#audit-content').innerHTML = teams.length ? teams.map(team => {
        const unanswered=[], answers=[];
        team.cells.forEach((cell,i)=>{
          if (index>=0 && index!==i) return;
          const q=esc(data.questions[i]);
          if (cell.slip_id==null) {
            unanswered.push(`<span class="audit-none">Q${q}</span>`);
            return;
          }
          answers.push(`<li class="audit-cell${cell.good?'':' miss'}">
            <b>Q${q}</b><strong>${cell.good?'Good':'Miss'}</strong>
            <span class="mono">${esc(interval(cell))}</span>
            <span>Slip ${esc(cell.slip_number)}</span><span>Ratio ${esc(num(cell.ratio))}</span>
          </li>`);
        });
        return `<section class="audit-team">
          <h2>${esc(team.name)} <small>Team ${team.id} · ${team.cells.filter(cell=>cell.slip_id!=null).length} / ${team.cells.length} answered</small></h2>
          <div>${answers.length?`<ul>${answers.join('')}</ul>`:''}
          ${unanswered.length?`<p class="unanswered"><strong>No slip</strong> ${unanswered.join(' ')}</p>`:''}</div>
        </section>`;
      }).join('') : empty('No teams to show.',search?'Try a different team name or number.':'Register a team to start the audit.');
    };
    question.onchange=()=>{ auditQuestion=question.value; renderMatches(); };
    $('#audit-search').oninput = event => { auditSearch=event.target.value; renderMatches(); };
    renderMatches();
  } catch (error) {
    if (request === auditRequest && $('#audit-content')) {
      $('#audit-search').oninput=null;
      $('#audit-question').disabled=true;
      $('#audit-content').innerHTML = `<div class="error-box" role="alert">${esc(error.message)}</div><button type="button" class="btn" data-action="retry-audit">Retry audit</button>`;
    }
  }
}

function teamRegistrationMarkup() {
  if(teamDraftContestId!==state.contest_id){teamNameDraft='';teamDraftContestId=state.contest_id;lastTeamAdded=null;}
  return `<section class="panel"><div class="panel-head"><h2>Add a team</h2><span id="team-count" class="badge badge-muted"></span></div><div class="panel-body"><p class="setup-intro">Team numbers are assigned in registration order.</p><form id="add-team-form" data-contest-id="${esc(state.contest_id)}"><label for="new-team-name">Team name</label><div class="team-register-row"><input id="new-team-name" name="name" value="${esc(teamNameDraft)}" maxlength="100" autocomplete="off" required aria-describedby="team-add-help team-add-error"><button class="btn btn-primary" type="submit">Add team</button></div><p id="team-add-help" class="field-help"></p><div id="team-add-error" class="error-box" role="alert"></div></form><div id="team-add-result" class="team-add-result" role="status" aria-live="polite" hidden></div><div id="team-roster-list" class="team-roster-list" role="region" aria-label="Registered teams" tabindex="0"></div></div></section>`;
}

function updateSetupTeams() {
  const form=$('#add-team-form');
  if(!form||!state||!isAdmin())return;
  const count=state.teams.length;
  $('#team-count').textContent=count>56?`${count} teams`:`${count} / 56 teams`;
  $('#team-add-help').textContent=count>56?'This roster exceeds the 56-team limit for new sign-ups.':count===56?'The 56-team limit has been reached.':'Use the assigned number to hand out the team’s slips. Up to 56 teams.';
  $('#new-team-name').disabled=busy||!!pending||count>=56;
  $('button[type="submit"]',form).disabled=busy||!!pending||count>=56;
  const result=$('#team-add-result');
  result.hidden=!lastTeamAdded||lastTeamAdded.contest_id!==state.contest_id;
  if(!result.hidden)result.innerHTML=`<strong>Team ${lastTeamAdded.id}</strong><span>${esc(lastTeamAdded.name)}</span>`;
  $('#team-roster-list').innerHTML=count?`<table class="team-roster-table"><thead><tr><th scope="col">Number</th><th scope="col">Team name</th></tr></thead><tbody>${state.teams.map(team=>`<tr data-team-id="${team.id}"><td>${team.id}</td><td>${esc(team.name)}</td></tr>`).join('')}</tbody></table>`:'<p class="field-help">No teams registered yet.</p>';
  const summary=$('#setup-workbook-count');if(summary)summary.textContent=`${count} teams · ${state.questions.length} answers`;
  const select=$('#print-team');
  if(select){
    const selected=select.value;
    const options=[{value:'all',text:`All teams (${count})`},...state.teams.map(team=>({value:String(team.id),text:team.id+' · '+team.name}))];
    if(select.options.length!==options.length||options.some((option,index)=>select.options[index].value!==option.value||select.options[index].textContent!==option.text)){
      select.innerHTML=options.map(option=>`<option value="${esc(option.value)}">${esc(option.text)}</option>`).join('');
      select.value=selected==='all'||state.teams.some(team=>String(team.id)===selected)?selected:'all';
    }
  }
  const practice=$('[data-action="demo"]');if(practice)practice.disabled=!!(count||state.questions.length||state.slips.length);
  const pdf=$('[data-action="paper-pdf"]');if(pdf&&!pdf.hasAttribute('aria-busy'))pdf.disabled=!count;
}

async function addTeam(form) {
  if(!isAdmin()||busy)return;
  const input=$('#new-team-name',form);
  teamNameDraft=input.value;
  const name=teamNameDraft.trim();
  if(!name){showTeamError('Enter a team name.');input.focus();return;}
  if(form.dataset.contestId!==state?.contest_id){showTeamError('The contest changed. Refresh before adding this team.');return;}
  teamDraftContestId=form.dataset.contestId;
  $('#team-add-error').textContent='';
  try{await beginChange('team_add','POST','/api/teams',{name},{label:`Register team: ${name}`,contestId:form.dataset.contestId});}
  catch(error){showTeamError(error.message);}
}

function registrationURL() {
  const configured = document.querySelector('meta[name="registration-origin"]')?.content;
  const origin = configured || location.origin;
  const {hostname} = new URL(origin);
  return /^(?:127\.|localhost$|\[::1\]$|0\.0\.0\.0$)/i.test(hostname) ? '' : origin + '/register';
}

function selfRegistrationMarkup() {
  const link=registrationURL();
  const share=link ? `<div class="registration-share">
      <img id="registration-qr" src="/api/qr?url=${encodeURIComponent(link)}" alt="QR code for team registration">
      <div><label for="self-registration-link">Team sign-up link</label>
        <input id="self-registration-link" readonly value="${esc(link)}">
        <div class="actions section-gap">
          <button class="btn btn-small" data-action="copy-registration-link">Copy sign-up link</button>
          <a class="btn btn-small" href="${esc(link)}" target="_blank" rel="noopener">Open registration page</a>
        </div>
      </div>
    </div>` : `<p id="local-registration">This address only works on this device. To share a QR code, open the grading desk at its network address. <a href="/register" target="_blank" rel="noopener">Preview registration</a></p>`;
  return `<section class="panel"><div class="panel-head"><h2>Team registration</h2>
    <span id="self-registration-status" role="status" class="badge badge-muted">Loading…</span></div>
    <div class="panel-body">
      <p class="setup-intro" id="registration-instructions">Checking available places…</p>
      <button class="btn btn-primary" data-action="registration-toggle" disabled>Loading registration…</button>
      <div id="registration-sharing" class="section-gap">${share}</div>
      <p class="field-help">Resetting or importing a contest closes registration.</p>
    </div></section>`;
}

async function refreshRegistration() {
  if(!isAdmin()||view!=='setup')return;
  const request=++registrationRequest,token=session.token,contest=state.contest_id;
  try{
    const next=await api('/api/registration');
    if(request!==registrationRequest||session?.token!==token||state?.contest_id!==contest||next.contest_id!==contest)return;
    registrationStatus=next;updateSetupExtras();
  }catch(error){
    if(request!==registrationRequest)return;
    registrationStatus=null;updateSetupExtras();
    if($('#self-registration-status'))$('#self-registration-status').textContent='Unable to connect';
  }
}

function updateSetupExtras() {
  if(!isAdmin()||view!=='setup')return;
  const registration=registrationStatus?.contest_id===state?.contest_id?registrationStatus:null;
  const toggle=$('[data-action="registration-toggle"]');
  const full=registration && (registration.remaining<=0 || state.teams.length>=56);
  if (toggle) {
    toggle.disabled=busy || !!pending || !registration || (full && !registration.open);
    toggle.textContent=!registration?'Connecting…':registration.open?'Close registration':full?'No places left':'Open registration';
  }
  const badge=$('#self-registration-status');
  if (badge) {
    const status=!registration?'Unavailable':full?'Full':registration.open?'Open':'Closed';
    if (badge.textContent!==status) badge.textContent=status;
    badge.className='badge '+(status==='Open'?'badge-green':'badge-muted');
    $('#registration-sharing').hidden=!!full || !registration;
    $('#registration-instructions').textContent=!registration?'Checking available places…'
      :full?'All 56 sign-up places are taken. Existing team numbers still work.'
      :registration.open?`${registration.remaining} places left. One person per team enters a name to get a team number.`
      :'Open sign-up when you are ready to give out team numbers.';
  }
  const fields=$('#answer-key-fields');if(fields)fields.disabled=busy||!!pending||!!answerReloading||!answerDraft||answerDraft.contest_id!==state?.contest_id;
  const save=$('#answer-key-form button[type="submit"]');if(save)save.disabled=fields?.disabled??true;
  const reload=$('[data-action="reload-answer-key"]');if(reload)reload.disabled=busy||!!pending||!!answerReloading;
}

async function toggleRegistration() {
  noPending();
  if(!registrationStatus||registrationStatus.contest_id!==state.contest_id)throw new Error('Wait for registration status to load.');
  if (!registrationStatus.open && (registrationStatus.remaining<=0 || state.teams.length>=56)) throw new Error('All sign-up places are taken.');
  await beginChange('registration_settings','POST','/api/registration/settings',{open:!registrationStatus.open,version:registrationStatus.version},{label:'Change team registration availability'});
  await refreshRegistration();
}

function answerKeyMarkup() {
  return `<section class="panel" id="answer-key-panel">
      <div class="panel-head">
      <h2>Answer key</h2><span id="answer-key-count" class="badge badge-muted">${state.questions.length} / ${state.settings.question_count} answers</span></div>
      <div class="panel-body">
      <p class="setup-intro">Enter one positive number per question.</p>
      <form id="answer-key-form" data-contest-id="${esc(state.contest_id)}">
      <fieldset id="answer-key-fields" class="answer-key-fields" disabled><legend class="offscreen">Correct answers</legend>
      <div id="answer-key-inputs" class="answer-key-grid">
      <p class="field-help">Loading the answer key…</p></div></fieldset>
      <p class="field-help">You can use 5k, 1.2m, 3.5 T or 3e9. Set the question count in Contest rules before saving the first key.</p>
      <p id="answer-key-change-note" class="field-help">Changes recalculate live scores. A frozen projector keeps its frozen results until you unfreeze it.</p>
      <p id="answer-key-stale" class="field-help" role="status"></p>
      <div id="answer-key-error" class="error-box" role="alert"></div>
      <div class="form-footer">
      <button class="btn btn-small" type="button" data-action="reload-answer-key">Reload saved answers</button>
      <button class="btn btn-primary" type="submit" disabled>Save answer key</button></div></form>
      <p class="field-help">A backup and change history are saved before an existing key is changed. Export the contest to keep a copy for next year.</p></div></section>`;
}

function paintAnswerKey() {
  if(!$('#answer-key-inputs')||!answerDraft||answerDraft.contest_id!==state?.contest_id)return;
  const count=answerDraft.question_count;
  if($('#answer-key-inputs').dataset.count!==String(count)){
    $('#answer-key-inputs').innerHTML=Array.from({length:count},(_,i)=>`<div><label for="answer-${i+1}">Question ${i+1}</label><input id="answer-${i+1}" data-answer-number="${i+1}" autocomplete="off" spellcheck="false" maxlength="200" required></div>`).join('');
    $('#answer-key-inputs').dataset.count=String(count);
  }
  document.querySelectorAll('[data-answer-number]').forEach(input=>{const value=answerDraft.values[input.dataset.answerNumber]||'';if(input.value!==value)input.value=value;});
  $('#answer-key-count').textContent=`${state.questions.length} / ${state.settings.question_count} answers`;
  updateSetupExtras();
}

async function loadAnswerKey(force=false) {
  if(!isAdmin()||view!=='setup')return;
  const request=++answerRequest,token=session.token,contest=state.contest_id;
  if(force){answerReloading=request;updateSetupExtras();}
  try{
    const next=await api('/api/answers');
    if(request!==answerRequest||session?.token!==token||state?.contest_id!==contest||next.contest_id!==contest||view!=='setup')return;
    if(!answerDraft&&pending?.kind==='answer_key'&&pending.contest_id===contest&&pending.session_token===token){
      answerDraft={...next,version:pending.body.version,question_count:pending.body.answers.length,values:Object.fromEntries(pending.body.answers.map(q=>[q.number,q.answer])),dirty:true};
    }
    if(force||!answerDraft||answerDraft.contest_id!==contest||!answerDraft.dirty){answerDraft={...next,values:Object.fromEntries(next.questions.map(q=>[q.number,q.answer])),dirty:false};}
    $('#answer-key-stale').textContent=answerDraft.version!==next.version?'The saved key or question count changed. Your draft is kept. Reload saved answers before editing again.':'';
    if(force)$('#answer-key-error').textContent='';
    paintAnswerKey();
  }catch(error){if(request===answerRequest)showAnswerError(error.message);}
  finally{if(answerReloading===request){answerReloading=0;updateSetupExtras();}}
}

function showAnswerError(message) {
  const target=$('#answer-key-error');if(target)target.textContent=message;else notify(message,true);
}

async function saveAnswerKey(form) {
  if(busy||!isAdmin())return;
  try{
    noPending();
    if(!answerDraft||answerDraft.contest_id!==state.contest_id||form.dataset.contestId!==state.contest_id)throw new Error('The contest changed. Reload the answer key before saving.');
    const answers=Array.from({length:answerDraft.question_count},(_,i)=>({number:i+1,answer:numberFieldValue(answerDraft.values[i+1])}));
    const missing=answers.find(item=>!item.answer);
    if(missing){showAnswerError(`Enter the correct answer for question ${missing.number}.`);$(`#answer-${missing.number}`).focus();return;}
    if(state.slips.length&&!confirm('Save this answer key and recalculate all live scores? Existing team numbers and submitted slips will be kept.'))return;
    await beginChange('answer_key','PUT','/api/answers',{answers,version:answerDraft.version},{label:'Save the complete answer key',contestId:form.dataset.contestId});
  }catch(error){showAnswerError(error.message);}
}

// Unfinished rules stay on this desk until the user saves, signs out or changes contest.
function ruleValues(form) {
  const values=Object.fromEntries(new FormData(form));
  values.numbered_slips=form.elements.numbered_slips.checked;
  return values;
}

function savedRules() {
  const {contest_name, question_count, slip_limit, base_score, miss_multiplier, ratio_rule, numbered_slips} = state.settings;
  return JSON.stringify({contest_name, question_count, slip_limit, base_score, miss_multiplier, ratio_rule, numbered_slips});
}

function prepareRules() {
  const form=$('#settings-form');
  const revert=$('#rules-revert');
  function showStatus() {
    $('#rules-status').textContent=rulesDraft.original!==savedRules()
      ? 'Rules changed at another desk. Review the saved rules before replacing them.'
      : 'Unsaved changes on this desk.';
    revert.hidden=false;
  }
  if (rulesDraft?.contest===state.contest_id) {
    for (const [name,value] of Object.entries(rulesDraft.values)) {
      const input=form.elements.namedItem(name);
      if (input.type==='checkbox') input.checked=value;
      else input.value=value;
    }
    showStatus();
  }
  form.addEventListener('input',()=>{
    rulesDraft={contest:state.contest_id, values:ruleValues(form), original:rulesDraft?.original ?? savedRules()};
    showStatus();
  });
  revert.addEventListener('click',()=>{
    if(!confirm('Discard your unfinished rules and reload saved rules?'))return;
    rulesDraft=null;
    renderSetup();
    $('#contest-name').focus();
  });
}

function setupNavigation() {
  const list=$('#setup-jump');
  const targets=document.querySelectorAll('.setup-grid > .stack > .panel h2');
  const index=$('#setup-index');
  function jumpTo(title) {
    title.focus({preventScroll:true});
    title.scrollIntoView({block:'start'});
  }
  targets.forEach((title,i)=>{
    title.tabIndex=-1;
    title.classList.add('setup-target');
    list.add(new Option(title.textContent,String(i)));
    title.id='setup-'+title.textContent.toLowerCase().replaceAll(' ','-');
    const link=document.createElement('a');
    link.href='#'+title.id;
    link.textContent=title.textContent;
    index.append(link);
  });
  const anchor=Array.from(targets).find(title=>location.hash==='#'+title.id);
  if (anchor) jumpTo(anchor);
  $('#setup-jump-form').addEventListener('submit', event=>{
    event.preventDefault();
    jumpTo(targets[Number(list.value)]);
  });
}

function renderSetup() {
  clearPaperDownloads();
  const s=state.settings;
  const hasHistory = state.slips.length || queueData?.items.length;
  const hasData = state.teams.length || state.questions.length || state.slips.length;
  $('#main').innerHTML = heading('Contest setup','',`<button class="btn" data-action="backup">${icon('download')} Back up database</button>
      <button class="btn" data-action="export">${icon('download')} Export contest</button>
      <button class="btn btn-danger" data-action="reset">${icon('undo')} Reset contest</button>`) + `<form id="setup-jump-form">
      <label for="setup-jump">Jump to</label>
      <select id="setup-jump" required><option value="">Choose a section</option></select>
      <button class="btn" type="submit">Go to section</button>
    </form><nav id="setup-index" aria-label="Setup sections"></nav>
    <div class="setup-grid">
      <div class="stack">${teamRegistrationMarkup()}${answerKeyMarkup()}<section class="panel">
      <div class="panel-head">
      <h2>Import workbook</h2><span id="setup-workbook-count" class="badge ${hasData?'badge-green':'badge-muted'}">${state.teams.length} teams · ${state.questions.length} answers</span></div>
      <div class="panel-body">
      <p class="setup-intro">Importing replaces the team list and answer key.</p>
      <a class="btn" href="/api/template" download="estimathon-template.xlsx">${icon('download')} Download Excel template</a>
      <form id="import-form" data-contest-id="${esc(state.contest_id)}">
      <div class="upload-area">
      <label for="workbook-file">Import a contest workbook</label>
      <p>Excel .xlsx files. Imports replace the setup and are available before any slips have been entered.</p>
      <input type="file" id="workbook-file" name="file" accept=".xlsx" required ${hasHistory?'disabled':''}></div>
      <button class="btn btn-primary" type="submit" ${hasHistory?'disabled':''}>${icon('upload')} Import workbook</button></form>
      <p id="setup-import-note" class="field-help">${hasHistory?'Export and reset before importing a different workbook. Existing grades or paper queue history must be preserved.':''}</p>
      <div class="section-gap notice">${icon('info')}<div><strong>Practice contest</strong>
      <p>Load 60 fictional teams, 13 practice questions, and a few graded slips.</p>
      <button class="btn btn-small section-gap" data-action="demo" ${hasData?'disabled':''}>Load practice contest</button>${hasData?'<p class="field-help">Practice data can only be loaded into an empty contest.</p>':''}</div></div></div></section>
      <section class="panel">
      <div class="panel-head">
      <h2>Contest rules</h2></div>
      <form id="settings-form" data-contest-id="${esc(state.contest_id)}" class="panel-body">
      <div class="form-grid">
      <div class="full">
      <label for="contest-name">Contest name</label>
      <input id="contest-name" name="contest_name" value="${esc(s.contest_name)}" maxlength="100" required></div>
      <div>
      <label for="question-count">Questions</label>
      <input id="question-count" name="question_count" type="number" min="1" max="100" value="${s.question_count}" required></div>
      <div>
      <label for="slip-limit">Slips per team</label>
      <input id="slip-limit" name="slip_limit" type="number" min="1" max="500" value="${s.slip_limit}" required></div>
      <div>
      <label for="base-score">Base score</label>
      <input id="base-score" name="base_score" type="number" min="1" max="1000000" value="${esc(s.base_score)}" required></div>
      <div>
      <label for="miss-multiplier">Miss multiplier</label>
      <input id="miss-multiplier" name="miss_multiplier" type="number" min="1" max="10" value="${esc(s.miss_multiplier)}" required></div>
      <div class="full">
      <label for="ratio-rule">Interval ratio rule</label>
      <select id="ratio-rule" name="ratio_rule"><option value="floor" ${(s.ratio_rule||'floor')==='floor'?'selected':''}>Floor(max / min) (standard)</option><option value="ceil_minus_one" ${s.ratio_rule==='ceil_minus_one'?'selected':''}>Ceiling(max / min) − 1 (legacy)</option></select>
      <p class="field-help">Use the rule in your event’s workbook. The legacy rule differs at exact whole-number ratios.</p></div>
      <div class="full">
      <label class="check-label">
      <input name="numbered_slips" type="checkbox" ${s.numbered_slips?'checked':''}><span><b>Require numbered paper slips</b><small>Recommended for multiple graders. Teams must hand in slips in ascending number order. Graders may enter them out of order; the highest number counts.</small></span></label></div></div>
      <div class="notice section-gap">
      <p><strong>Lower score wins.</strong><br>(Base + sum of ${s.ratio_rule==='ceil_minus_one'?'ceiling(max / min) − 1':'floor(max / min)'} for good intervals) × multiplier<sup>missed questions</sup><br>
      <a href="https://estimathon.com/how-to-play" target="_blank" rel="noopener">Official Estimathon rules ↗</a></p></div>
      <p id="rules-status" class="field-help" role="status"></p>
      <div class="form-footer"><small>Changes recalculate all standings.</small>
      <button id="rules-revert" class="btn" type="button" hidden>Discard rule edits</button>
      <button class="btn btn-primary" type="submit">Save rules</button></div></form></section></div>
      <aside class="stack">${presentationControls()}${selfRegistrationMarkup()}<section class="panel">
      <div class="panel-head">
      <h2>Invite graders</h2></div>
      <div class="panel-body">
      <p id="connection-intro" class="setup-intro">Open the grading link and sign in with your name and the grader code.</p>
      <div id="connection-info">
      <p class="muted">Finding your grading link…</p></div>
      <p id="connection-help" class="field-help">Use one tab per grader desk, with a separate device or browser profile for each grader.</p></div></section>
      <section class="panel">
      <div class="panel-head">
      <h2>Paper slips</h2></div>
      <div class="panel-body">
      <p class="setup-intro">Each A4 sheet fits eight teams. Print the trial page before the full set.</p>
      <a class="paper-branding" href="/" aria-label="Estimathon home"><img src="/static/branding/estimathon.webp" alt="Estimathon"><img src="/static/branding/apex-fund.webp" alt="Apex Fund"></a>
      <label for="print-team">Teams to include</label>
      <select id="print-team"><option value="all">All teams (${state.teams.length})</option>${state.teams.map(t=>`<option value="${t.id}">${esc(t.id+' · '+t.name)}</option>`).join('')}</select>
      <label class="check-label section-gap">
      <input id="print-codes" type="checkbox"><span>Include optional scanner QR codes<small>Not needed for manual grading. Requires a QR-capable scanner.</small></span></label>
      <button class="btn section-gap" data-action="paper-pdf" ${!state.teams.length?'disabled':''}>${icon('download')} Save PDFs</button>
      <p class="field-help">8 slips per A4 page · no outer margins or gaps</p>
      <p class="field-help">Print single-sided at 100% with scaling off. Discard the trial. Stack each set of ${s.slip_limit} pages in order and cut along the lines to separate teams.</p>
      <p class="field-help">Use borderless A4 if your printer clips the edges.</p>
      <div id="paper-downloads" class="section-gap" hidden aria-live="polite"></div></div></section>
      <section class="panel">
      <div class="panel-head">
      <h2>Public standings</h2></div>
      <div class="panel-body">
      <p class="setup-intro">Freeze the public board for the last few minutes. Grading and the audit grid stay live.</p>
      <button class="btn" data-action="freeze">${icon(s.frozen?'play':'pause')} ${s.frozen?'Unfreeze scoreboard':'Freeze scoreboard'}</button>
      <p class="field-help">${s.frozen?'The public is seeing the frozen standings.':'The public scoreboard is live.'}</p></div></section></aside></div>`;
  setupNavigation();
  prepareRules();
  updateSetupTeams();
  updateSetupExtras();
  if(presentationDurationDraft!==null)$('#round-duration').value=presentationDurationDraft;
  loadAnswerKey();
  refreshRegistration();
  refreshPresentation();
  loadConnection();
  refreshQueue().then(()=>{if(view==='setup'&&queueData?.items.length){const file=$('#workbook-file');if(file)file.disabled=true;const button=$('#import-form button');if(button)button.disabled=true;if($('#setup-import-note'))$('#setup-import-note').textContent='Export and reset before importing a different workbook. Existing paper queue history must be preserved.';}}).catch(()=>{});
}

async function loadConnection() {
  const token=session?.token;
  try {
    connection = await api('/api/connection');
    if (!$('#connection-info')||token!==session?.token||view!=='setup') return;
    const url = registrationURL().replace(/\/register$/, '');
    if (!url) {
      $('#connection-info').innerHTML=`<span class="code-box">${esc(connection.grader_code)}</span>`;
      $('#connection-intro').textContent='Grader code for this computer';
      $('#connection-help').textContent='To invite other graders, open the grading desk at its network address.';
      return;
    }
    $('#connection-info').innerHTML = `<div class="connection"><img src="/api/qr?url=${encodeURIComponent(url)}" alt="QR code to join the grading app"><div><a class="connection-url mono" href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a><label>Grader access code</label><span class="code-box">${esc(connection.grader_code)}</span></div></div><div class="actions section-gap"><button class="btn btn-small" data-action="copy-invite">Copy invitation</button></div>`;
    $('#connection-intro').textContent = connection.hosted ? 'Open this link from any internet connection and sign in with your name and the grader code.' : 'Join the host’s Wi-Fi, open this link, and sign in with your name and the grader code.';
    $('#connection-help').textContent = connection.hosted ? 'Each grading desk needs internet access. Use one tab per grader, with a separate device or browser profile for each grader.' : 'Keep the host laptop awake and this app running. Use one tab per grader desk, with a separate device or browser profile for each grader. No internet needed once installed.';
  } catch(error) { if($('#connection-info')) $('#connection-info').innerHTML=`<div class="error-box">${esc(error.message)}</div>`; }
}

async function refreshState(force = false) {
  if (!session || isPublic) return;
  const token = session.token;
  const epoch = stateEpoch;
  const request = ++stateRequest;
  const suffix = !force && state?.contest_id ? `?revision=${state.revision}&contest_id=${encodeURIComponent(state.contest_id)}` : '';
  const next = await api('/api/state' + suffix);
  if (session?.token !== token || epoch !== stateEpoch || request < appliedStateRequest) return;
  appliedStateRequest = request;
  if (next.unchanged) return;
  if (state?.contest_id === next.contest_id && next.revision < state.revision) return;
  const previous = state;
  state = next;
  if(paperDownloads&&paperDownloads.fingerprint!==paperSetupFingerprint(state,paperDownloads.selected))clearPaperDownloads();
  const contestChanged = previous?.contest_id && previous.contest_id !== next.contest_id;
  if(contestChanged){rulesDraft=null;logFilter='all';logSearch='';auditSearch='';auditQuestion='';teamNameDraft='';teamDraftContestId=next.contest_id;lastTeamAdded=null;answerDraft=null;registrationStatus=null;answerRequest++;registrationRequest++;}
  if (contestChanged) { projectorFrame=null;presentationRequest++;presentationDurationDraft=null;lastReadback = null; queueData=null; if(gradeSelection)gradeSelection.stale=true;saveWorkflow();if (dialog.open) dialog.close(); }
  if (lastReadback) {
    const slip = state.slips.find(s => s.id === lastReadback.slip.id);
    if (slip) lastReadback = {slip,standing:state.standings.find(s => s.team_id === slip.team_id)};
    else lastReadback = null;
  }
  if (!$('.shell')) { renderShell(); return; }
  $('#contest-label').textContent = state.settings.contest_name;
  if (force) { renderView(); renderPending(); return; }
  if (view === 'grade') {
    const setupChanged = contestChanged || previous && (!!previous.teams.length!==!!next.teams.length || previous.questions.length!==next.questions.length || previous.settings.numbered_slips!==next.settings.numbered_slips);
    if (setupChanged && !busy) renderGrade();
    else {
      if ($('#desk-stats')) $('#desk-stats').innerHTML=stats();
      if ($('#recent-slips')) $('#recent-slips').innerHTML=recentMarkup();
      if ($('#mini-board')) $('#mini-board').innerHTML=miniBoard();
      updateReadback();
      if ($('#team-options')) $('#team-options').innerHTML=state.teams.map(team=>`<option value="${esc(team.id+' · '+team.name)}"></option>`).join('');
    }
  } else if(view==='setup'){if(contestChanged)renderSetup();else{updateSetupTeams();loadAnswerKey();}}
  else if (view === 'log' && !dialog.open) {
    if (contestChanged) renderLog();
    else updateLogTable();
  }
  else if (view === 'audit') await (contestChanged ? renderAudit() : updateAudit());
  if (view === 'board') {
    const freeze = $('[data-action="freeze"]');
    if (freeze) freeze.innerHTML = `${state.settings.frozen?'Unfreeze board':'Freeze board'}`;
  }
  renderPending();
}

async function refreshAfterSave(message, force = false) {
  try { await refreshState(force); if(session&&!isPublic)await refreshQueue(); }
  catch { notify(`${message || 'Slip saved.'} The live display will catch up when the host reconnects.`); return; }
  if (message) notify(message);
}

async function beginChange(kind, method, path, body, {line='',label='',contestId=state?.contest_id} = {}) {
  noPending();
  const record = {key:requestKey(),kind,method,path,body,line,label,contest_id:contestId,
    session_token:session.token,selection:gradeSelection,draft_line:entryDraft,entry_fields:entryFieldDraft?{...entryFieldDraft}:null,entry_numbered:entryDraftNumbered,entry_version:entryDraftVersion,
    workflow_note:kind==='queue_note'?{...queueNoteDraft}:null,uncertain:false,created_at:new Date().toISOString()};
  // Persist before sending: even closing the tab during a save must leave a safe retry key.
  persistPending(record);
  await executePending();
}

async function executePending() {
  if (busy || !pending) return;
  let record = pending;
  if (record.session_token !== session?.token) {
    notify('This request belongs to a previous sign-in. Ask the host to check the submission log before clearing the notice.',true);
    return;
  }
  busy = true;
  renderPending();
  updateSetupTeams();
  if ($('#entry-form button[type=submit]')) $('#entry-form button[type=submit]').disabled=true;
  if ($('#entry-error')) $('#entry-error').innerHTML='';
  if ($('#edit-error')) $('#edit-error').textContent='';
  if(record.kind==='team_add'&&$('#team-add-error'))$('#team-add-error').textContent='';
  if(record.kind==='answer_key'&&$('#answer-key-error'))$('#answer-key-error').textContent='';
  const token=record.session_token;
  let result;
  let saved=false;
  let clearedEntry=false;
  try {
    const send=()=>api(record.path,{method:record.method,body:record.body,headers:{'Idempotency-Key':record.key,'X-Contest-ID':record.contest_id}});
    try { result=await send(); }
    catch(error) {
      if (!record.uncertain && ['create','edit'].includes(record.kind) && error.status===409 && /duplicate|same interval|same.*bounds/i.test(error.message) && confirm(`${error.message}\n\nOnly continue if this is a separate paper slip. Save it anyway?`)) {
        // The rejected request did not commit. This explicitly changed payload gets a new key.
        record={...record,key:requestKey(),body:{...record.body,allow_duplicate:true}};
        persistPending(record);
        result=await send();
      } else throw error;
    }
    saved=true;
    stateEpoch++;
    persistPending(null);
    if (session?.token !== token) return;
    if (record.kind==='create') {
      lastReadback=result;
      if (entryDraft.trim()===record.line && draftContestId===record.contest_id && (record.entry_version===undefined||record.entry_version===entryDraftVersion)) {
        saveDraft('');
        clearedEntry=true;
        syncEntryInputs();
      }
      updateReadback();
      try { markSaved(); } catch { /* Feedback must never interrupt a recorded grade. */ }
      if (view!=='grade') notify(`Saved ${result.slip.team_name} · slip ${result.slip.slip_number}.`);
    } else if(record.kind==='team_add') {
      lastTeamAdded={...result.team,contest_id:record.contest_id};
      if(teamNameDraft.trim()===record.body.name&&teamDraftContestId===record.contest_id){teamNameDraft='';if($('#new-team-name'))$('#new-team-name').value='';}
    } else if(record.kind==='answer_key') {
      answerRequest++;
      answerDraft={...result,values:Object.fromEntries(result.questions.map(q=>[q.number,q.answer])),dirty:false};
      paintAnswerKey();
    } else if(record.kind==='registration_settings') {
      registrationRequest++;registrationStatus=result;updateSetupExtras();
    } else if(record.kind==='edit') {
      if(dialog.open)dialog.close();
    } else if(record.kind==='undo') {
      lastReadback=null;
      updateReadback();
    } else if(record.kind==='presentation') {
      if(record.body.action==='set_duration')presentationDurationDraft=null;
      presentationRequest++;
      acceptPresentation(result);
    }
    await workflowSaved(record,result);
  } catch(error) {
    // A response loss or server error can happen after commit. Never silently create a new request.
    if (!saved && (error.uncertain || record.uncertain)) {
      record={...record,uncertain:true};
      try {persistPending(record);} catch {pending=record;renderPending();}
      const message=`${error.message} The save outcome is unconfirmed. ${['answer_key','registration_settings'].includes(record.kind)?'Retry safely to confirm this setup change before editing again.':record.kind==='presentation'?'Retry safely to confirm the original clock or display change.':record.kind==='team_add'?'Retry safely to confirm the assigned team number; do not register the team again.':'Retry safely to check the original request; do not re-enter this slip as a new submission.'}`;
      if(record.kind==='answer_key')showAnswerError(message);else if(record.kind==='team_add')showTeamError(message);else if(record.kind==='edit'&&$('#edit-error'))$('#edit-error').textContent=message;else if(!workflowError(record,message))showEntryError(message);
    } else if (!saved) {
      persistPending(null);
      if(record.kind==='answer_key')showAnswerError(error.message);else if(record.kind==='team_add')showTeamError(error.message);else if(record.kind==='edit'&&$('#edit-error'))$('#edit-error').textContent=error.message;else if(!workflowError(record,error.message))showEntryError(error.message);
    } else {
      notify(record.kind==='presentation'?'The projector change was saved. Refresh the clock controls to review its current status.':'Your change was saved. Refresh the log or paper queue to review its current status. Retrying an existing recovery notice is safe.',true);
    }
  } finally {
    busy=false;
    renderPending();
    updateSetupTeams();
    if($('#entry-form button[type=submit]'))$('#entry-form button[type=submit]').disabled=!state?.teams.length||!state?.questions.length;
    if(record.kind==='team_add'&&!saved&&!pending)$('#new-team-name')?.focus();
    const activeEntry=document.activeElement?.matches('#slip-line,[data-entry-field]');
    if(session?.token===token&&view==='grade'&&!dialog.open&&!(record.kind==='create'&&!clearedEntry&&activeEntry))focusEntry();
  }
  if(saved && session?.token===token) {
    const message=record.kind==='answer_key'?'Answer key saved. Live scores now use these answers.':record.kind==='registration_settings'?(result.open?(result.remaining>0?'Team registration is open.':'All sign-up places are taken.'):'Team registration is closed.'):record.kind==='presentation'?'Projector and shared clock updated.':['create','team_add'].includes(record.kind)?'':record.kind==='edit'?'Correction saved.':record.kind==='undo'?'Your last grade was removed. Checked-in paper returns to clarification; direct entries free their slot.':record.kind==='intake'?(view==='queue'?'':'Paper received.'):record.kind==='queue_claim'?(result.item?'Paper assigned to your desk.':''):record.kind==='queue_release'?'Paper released to waiting.':record.kind==='queue_note'?'Paper status and note saved.':'Grade removed. Checked-in paper returns to clarification; direct entries free their slot.';
    await refreshAfterSave(message);
    if(record.kind==='answer_key')await loadAnswerKey();
    if(record.kind==='team_add'){
      if(state?.contest_id===record.contest_id){notify(`Team ${result.team.id} registered: ${result.team.name}`);$('#new-team-name')?.focus();}
      else notify('The contest changed. Review the current team list before registering again.',true);
    }
  }
}

async function grade() {
  if(busy||!session||!state)return;
  const input=$('#slip-line');
  if(!input)return;
  if(entryMode==='fields'){
    captureEntryFields();
    const fields=entryFieldDraft;
    const required=ENTRY_KEYS.filter(key=>key!=='slip'||state.settings.numbered_slips);
    const missing=required.find(key=>!fields[key].trim());
    if(missing){showEntryError(`Enter ${ {team:'the team number',slip:'the slip number',question:'the question',low:'the minimum',high:'the maximum'}[missing] } before saving.`);$(`#field-${missing}`)?.focus();return;}
    const spaced=ENTRY_KEYS.find(key=>/\s/.test(entryFieldValue(fields,key)));
    if(spaced){showEntryError('Use one number per box. Minimum and Maximum allow a space before k, m, b or t, such as 3.5 B.');$(`#field-${spaced}`)?.focus();return;}
  }else if(input.value!==entryDraft)saveDraft(input.value,draftContestId||state.contest_id);
  const line=entryDraft.trim();
  if(!line)return;
  if(line.split(/\s+/).includes('?')){showEntryError('Fill each missing value marked ? before saving. Separate fields keeps each value in its own place.');return;}
  if(pending){
    if(pending.kind==='create'&&pending.line===line&&pending.session_token===session.token)await executePending();
    else{showEntryError('Resolve the previous change using Retry safely or Review log before entering another slip.');renderPending();}
    return;
  }
  if(draftContestId!==state.contest_id){showEntryError('The contest changed while this entry was being written. Clear the entry and enter the slip again for the new contest.');return;}
  if(entryDraftNumbered!==null&&entryDraftNumbered!==state.settings.numbered_slips){showEntryError('The numbered-slip setting changed. Clear this entry and re-enter it using the current format.');return;}
  try {
    const body={line};
    if(gradeSelection){const parts=entryParts();if(gradeSelection.contest_id!==state.contest_id||gradeSelection.stale)throw new Error('This paper selection changed. Review the queue before saving.');if(Number(parts[0])!==gradeSelection.team_id||Number(parts[1])!==gradeSelection.slip_number)throw new Error('The typed team and slip must match the selected paper. Clear the selection or release its claim before changing papers.');if(gradeSelection.queue_id){body.queue_id=gradeSelection.queue_id;body.queue_version=gradeSelection.queue_version;}}
    await beginChange('create','POST','/api/slips',body,{line});
  }catch(error){showEntryError(error.message);}
}

async function undo() {
  if(busy||!session||isPublic)return;
  try {await beginChange('undo','POST','/api/undo',{}, {label:'Undo your last entry'});}
  catch(error){notify(error.message,true);}
}

function openResetContest() {
  if(!isAdmin())return;
  noPending();
  dialog.innerHTML=`<div class="panel-head">
      <h2 id="edit-title">Reset entire contest?</h2>
      <button class="btn btn-ghost btn-icon" data-action="close-dialog" aria-label="Close reset dialog">${icon('close')}</button></div>
      <form id="reset-contest-form" data-contest-id="${esc(state.contest_id)}">
      <p>Clear all teams, the answer key, submitted grades, paper-intake records, and contest settings.</p>
      <p><strong>Remove ${state.teams.length} team${state.teams.length===1?'':'s'}, ${state.questions.length} answer${state.questions.length===1?'':'s'}, and ${state.slips.length} saved grade${state.slips.length===1?'':'s'}.</strong></p>
      <p class="field-help">A private backup is saved first. You will start with an empty contest, ready to import a new workbook.</p>
      <label for="reset-contest-confirm">Type RESET CONTEST to confirm</label>
      <input id="reset-contest-confirm" name="confirm" autocomplete="off" spellcheck="false" required pattern="RESET CONTEST">
      <div id="reset-contest-error" class="error-box" role="alert"></div>
      <div class="form-footer">
      <button class="btn" type="button" data-action="close-dialog" autofocus>Cancel</button>
      <button class="btn btn-danger" type="submit" disabled>Reset contest</button></div></form>`;
  dialog.showModal();
}

async function resetContest(form) {
  const confirmation=$('#reset-contest-confirm',form).value;
  if(!isAdmin()||confirmation!=='RESET CONTEST'||busy)return;
  const controls=[...dialog.querySelectorAll('button')];
  const submit=$('button[type="submit"]',form);
  try {
    noPending();busy=true;
    controls.forEach(button=>button.disabled=true);
    $('#reset-contest-error',form).textContent='';
    const result=await api('/api/reset',{method:'POST',body:{confirm:confirmation},headers:{'X-Contest-ID':form.dataset.contestId}});
    stateEpoch++;lastReadback=null;saveDraft('');
    if(dialog.contains(form))dialog.close();
    await refreshAfterSave(`Contest reset. Ready to import new teams and an answer key.${result.backup_file?' Previous contest backed up automatically.':''}`,true);
  } catch(error) {
    if(form.isConnected&&dialog.open)$('#reset-contest-error',form).textContent=error.message;
    else notify(error.message,true);
  } finally {
    busy=false;controls.forEach(button=>button.disabled=false);
    submit.disabled=$('#reset-contest-confirm',form).value!=='RESET CONTEST';
  }
}

dialog.addEventListener('cancel',event=>{if(busy&&$('#reset-contest-form',dialog))event.preventDefault();});

function openEdit(id) {
  const s=state.slips.find(s=>s.id===Number(id));
  if(!s||!canEdit(s))return;
  dialog.innerHTML=`<div class="panel-head">
      <div>
      <h2 id="edit-title">Edit slip ${s.slip_number}</h2></div>
      <button class="btn btn-ghost btn-icon" data-action="close-dialog" aria-label="Close edit dialog">${icon('close')}</button></div>
      <form id="edit-form" data-id="${s.id}" data-version="${s.version}" data-contest-id="${esc(state.contest_id)}">
      <div class="form-grid">
      <div class="full">
      <label for="edit-team">Team</label>
      <select id="edit-team" name="team_id" ${state.settings.numbered_slips?'disabled':''}>${state.teams.map(t=>`<option value="${t.id}"${t.id===s.team_id?' selected':''}>${esc(t.id+' · '+t.name)}</option>`).join('')}</select>${state.settings.numbered_slips?`<input type="hidden" name="team_id" value="${s.team_id}">`:''}</div>
      <div>
      <label for="edit-slip">Slip number</label>
      <input id="edit-slip" name="slip_number" ${state.settings.numbered_slips?'readonly':''} type="number" min="1" max="${state.settings.numbered_slips?state.settings.slip_limit:1000000}" value="${s.slip_number}" required></div>
      <div>
      <label for="edit-question">Question</label>
      <input id="edit-question" name="question" type="number" min="1" max="${state.settings.question_count}" value="${s.question}" required></div>
      <div>
      <label for="edit-low">Minimum</label>
      <input id="edit-low" name="low" value="${esc(s.low)}" required></div>
      <div>
      <label for="edit-high">Maximum</label>
      <input id="edit-high" name="high" value="${esc(s.high)}" required></div></div>
      <p class="field-help">Use the values on the paper slip. This correction updates scores immediately. ${state.settings.numbered_slips?'Team and slip identity are locked. An organizer can cancel a clerical queue record and re-enter the correct identity.':''}</p>
      <div id="edit-error" class="error-box" role="alert"></div>
      <div class="form-footer">
      <button class="btn" type="button" data-action="close-dialog">Cancel</button>
      <button class="btn btn-primary" type="submit">Save correction</button></div></form>`;
  dialog.showModal();
  $('#edit-form :is(input:not([type=hidden]),select):not(:disabled):not([readonly])').focus();
}

async function saveEdit(form) {
  if(busy)return;
  const values=Object.fromEntries(new FormData(form));
  for(const key of ['team_id','slip_number','question'])values[key]=Number(values[key]);
  for(const key of ['low','high'])values[key]=numberFieldValue(values[key]);
  values.version=Number(form.dataset.version);
  const button=$('button[type="submit"]',form);button.disabled=true;
  try {await beginChange('edit','PUT',`/api/slips/${form.dataset.id}`,values,{label:`Correct team ${values.team_id}, slip ${values.slip_number}`,contestId:form.dataset.contestId});}
  catch(error){if($('#edit-error'))$('#edit-error').textContent=error.message;else notify(error.message,true);}
  finally{button.disabled=false;}
}

async function deleteSlip(id) {
  noPending();
  const s=state.slips.find(s=>s.id===Number(id));if(!s||!canEdit(s))return;
  if(!confirm(`Remove ${s.team_name} · slip ${s.slip_number} · Q${s.question}\n[${interval(s)}]?\n\nChecked-in paper returns to clarification. Direct entries free their slot. The score will be recalculated.`))return;
  await beginChange('delete','DELETE',`/api/slips/${s.id}?version=${s.version}`,undefined,{label:`Remove ${s.team_name}, slip ${s.slip_number}`});
}

async function downloadExport(backup=false) {
  const blob=await api(backup?'/api/backup':'/api/export');
  const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=backup?'estimathon-backup.db':'estimathon-results.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  notify(backup?'Private database backup downloaded. Store it securely; it includes access codes.':'Contest workbook exported.');
}

function chooseTeam() {
  const field=$('#team-search');if(!field)return;
  const value=field.value.trim().toLowerCase();
  const team=state.teams.find(t=>`${t.id} · ${t.name}`.toLowerCase()===value||String(t.id)===value) || state.teams.find(t=>t.name.toLowerCase()===value);
  if(!team){notify('Choose a team from the suggestions.',true);field.focus();return;}
  if (gradeSelection?.queue_id) {
    notify('Finish or release the claimed paper before choosing another team.', true);
    return;
  }
  if (busy || pending) { notify('Finish the current save before choosing a team.',true); return; }
  let parts;
  try { parts = entryParts(); } catch { /* Preserve malformed lines until explicitly discarded. */ }
  if (parts && Number(parts[0]) === team.id && draftContestId === state.contest_id) {
    field.value = '';
    focusEntry();
    return;
  }
  if ((!parts || parts.slice(1).some(value=>value.trim()) || gradeSelection || (draftContestId && draftContestId!==state.contest_id))
      && !confirm(`Discard the unfinished slip and start a new one for Team ${team.id}?`)) {
    focusEntry();
    return;
  }
  gradeSelection = null;
  saveWorkflow();
  if ($('#grade-selection')) $('#grade-selection').innerHTML='';
  saveDraft(`${team.id} `,state.contest_id,{numbered:state.settings.numbered_slips});
  syncEntryInputs();
  focusEntry();
  field.value='';
}

function paperSetupFingerprint(source, selected) {
  const settings=source.settings;
  return JSON.stringify([source.contest_id,settings.contest_name,settings.slip_limit,settings.numbered_slips,
    source.teams.filter(team=>selected==='all'||String(team.id)===selected).map(team=>team.id).sort((a,b)=>a-b)]);
}

function clearPaperDownloads() {
  paperDownloadGeneration++;
  paperDownloads=null;
  const target=$('#paper-downloads');
  if(target){target.innerHTML='';target.hidden=true;}
}

function savePaperFile(file) {
  const url=URL.createObjectURL(file.blob),link=document.createElement('a');
  link.href=url;link.download=file.filename;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}

async function checkPaperDownload(record) {
  if(session?.token!==record.token||state?.contest_id!==record.contestId)throw new Error('Your sign-in or contest changed. Save fresh PDFs from the current setup.');
  if(record.generation!==paperDownloadGeneration)throw new Error('The selection or paper-sheet setup changed. Use the files from your latest selection.');
  if(paperSetupFingerprint(state,record.selected)!==record.fingerprint)throw new Error('The paper-sheet setup changed. Save fresh PDFs from the current setup.');
  const current=await api('/api/state');
  if(session?.token!==record.token||state?.contest_id!==record.contestId)throw new Error('Your sign-in or contest changed. Save fresh PDFs from the current setup.');
  if(record.generation!==paperDownloadGeneration)throw new Error('The selection or paper-sheet setup changed. Use the files from your latest selection.');
  if(session?.token!==record.token||state?.contest_id!==record.contestId||paperSetupFingerprint(state,record.selected)!==record.fingerprint||paperSetupFingerprint(current,record.selected)!==record.fingerprint){
    clearPaperDownloads();
    throw new Error('The contest or paper-sheet setup changed. Save fresh PDFs from the current setup.');
  }
}

async function downloadPaperAgain(kind) {
  const record=paperDownloads;
  if(!record)throw new Error('Save fresh PDFs from the current setup.');
  await checkPaperDownload(record);
  if(paperDownloads!==record)throw new Error('The prepared files changed. Save fresh PDFs from the current setup.');
  const file=record.files.find(file=>file.kind===kind);
  if(file)savePaperFile(file);
}

async function downloadPaperSlips(button) {
  const selected=$('#print-team').value;
  const includeCodes=$('#print-codes').checked;
  const contestId=state.contest_id,token=session.token;
  const teams=selected==='all'?state.teams:state.teams.filter(team=>String(team.id)===selected);
  if(!teams.length)return;
  if(teams.length*state.settings.slip_limit>3000)throw new Error('This batch is too large for one PDF. Choose a single team from the list.');
  if(includeCodes&&!state.settings.numbered_slips)throw new Error('Scanner codes need numbered-slip mode. You can save manual slips without codes.');
  clearPaperDownloads();
  const record={selected,contestId,token,generation:paperDownloadGeneration,fingerprint:paperSetupFingerprint(state,selected),files:[]};
  const label=button.innerHTML;
  button.textContent='Preparing both PDFs…';
  button.setAttribute('aria-busy','true');
  try {
    const query=new URLSearchParams({include_codes:String(includeCodes)});
    if(selected!=='all')query.set('team_id',selected);
    const result=await api(`/api/paper-slips-package?${query}`,{headers:{'X-Contest-ID':contestId},timeoutMs:120000});
    await checkPaperDownload(record);
    if(result.contest_id!==contestId||!Array.isArray(result.files)||result.files.length!==2)throw new Error('The PDFs could not be prepared. Try saving them again.');
    for(const kind of ['trial','full']){
      const file=result.files.find(file=>file.kind===kind);
      if(!file||!/^estimathon-[a-z0-9-]+\.pdf$/.test(file.filename)||typeof file.content_base64!=='string')throw new Error('The PDFs could not be prepared. Try saving them again.');
      const decoded=atob(file.content_base64);
      if(!decoded.startsWith('%PDF-'))throw new Error('The PDFs could not be prepared. Try saving them again.');
      record.files.push({kind,filename:file.filename,blob:new Blob([Uint8Array.from(decoded,char=>char.charCodeAt(0))],{type:'application/pdf'})});
    }
    paperDownloads=record;
    const target=$('#paper-downloads');
    if(target){
      target.hidden=false;
      target.innerHTML='<strong>Both PDFs are ready.</strong><p class="field-help">If your browser saved only one file, save the missing PDF below.</p><div class="actions"><button class="btn btn-small" data-action="paper-pdf-again" data-kind="trial">Save trial sheet</button><button class="btn btn-small" data-action="paper-pdf-again" data-kind="full">Save full set</button></div>';
    }
    record.files.forEach(savePaperFile);
    notify('Both PDFs are ready: one trial sheet and the full set.');
  } finally {
    button.innerHTML=label;
    button.removeAttribute('aria-busy');
  }
}

document.addEventListener('submit',async event=>{
  const form=event.target;
  if(form.id==='presentation-duration-form'){
    event.preventDefault();
    try{await changePresentation('set_duration',Number($('#round-duration').value)*60);}catch(error){notify(error.message,true);}
    return;
  }
  if(!['login-form','entry-form','edit-form','reset-contest-form','add-team-form','answer-key-form','settings-form','import-form','scan-form','intake-form','intake-scan-form','queue-action-form','team-results-form'].includes(form.id))return;
  event.preventDefault();
  if(form.id==='scan-form'){identifyPaper(form);return;}
  if(form.id==='intake-form'||form.id==='intake-scan-form'){receivePaper(form,form.id==='intake-scan-form');return;}
  if(form.id==='queue-action-form'){submitQueueNote(form);return;}
  if(form.id==='team-results-form'){submitTeamResults();return;}
  if(form.id==='entry-form'){grade(form);return;}
  if(form.id==='edit-form'){saveEdit(form);return;}
  if(form.id==='reset-contest-form'){resetContest(form);return;}
  if(form.id==='add-team-form'){addTeam(form);return;}
  if(form.id==='answer-key-form'){saveAnswerKey(form);return;}
  const button=$('button[type="submit"]',form);if(button.disabled)return;button.disabled=true;
  try {
    if(form.id==='login-form'){
      $('#login-error').innerHTML='';
      try {localStorage.setItem('estimathon.storage-check','ok');localStorage.removeItem('estimathon.storage-check');storageAvailable=true;}
      catch {storageAvailable=false;throw new Error('Browser storage is unavailable. Allow this site to store data before signing in.');}
      const values=Object.fromEntries(new FormData(form));
      const signedIn=await api('/api/login',{method:'POST',body:{name:values.name.trim(),code:values.code.trim()}});
      localStorage.setItem('estimathon.session',JSON.stringify(signedIn));
      session=signedIn;clearWorkflowSession();restoreWorkflow();
      stateEpoch++;
      state=null;
      entryDraft='';draftContestId=null;entryFieldDraft=null;entryDraftNumbered=null;entryDraftVersion=0;
      if(pending?.session_token===session.token&&pending.kind==='create'){gradeSelection=pending.selection||gradeSelection;saveDraft(pending.line,pending.contest_id,{fields:pending.entry_fields||null,numbered:pending.entry_numbered});entryDraftVersion=pending.entry_version||entryDraftVersion;persistEntryDraft();}
      view='grade';
      await refreshState(true);
      if(state&&isAdmin()&&!state.teams.length){view='setup';renderView();}
      location.hash=view;
    }else if(form.id==='settings-form'){
      noPending();
      if (rulesDraft && rulesDraft.original!==savedRules() && !confirm('Rules have changed at another desk. Replace those changes with the rules shown here?')) return;
      const values=ruleValues(form);
      for(const k of ['question_count','slip_limit','base_score','miss_multiplier'])values[k]=Number(values[k]);
      const submitted=rulesDraft;
      await api('/api/settings',{method:'PUT',body:values,headers:{'X-Contest-ID':form.dataset.contestId}});
      if (submitted===rulesDraft) rulesDraft=null;
      stateEpoch++;await refreshAfterSave('Contest rules saved. Scores recalculated.',true);
    }else if(form.id==='import-form'){
      noPending();
      const result=await api('/api/import',{method:'POST',body:new FormData(form),headers:{'X-Contest-ID':form.dataset.contestId}});stateEpoch++;lastReadback=null;await refreshAfterSave(`Workbook imported.${result.backup_file?' Previous contest backed up automatically.':''}`,true);
    }
  }catch(error){if(form.id==='login-form'&&$('#login-error')){
      $('#login-error').textContent=error.message;
      if(error.status===401){$('#access-code').focus();$('#access-code').select();}
    }else notify(error.message,true);}
  finally{button.disabled=false;}
});

document.addEventListener('click',async event=>{
  if (event.target.closest('.wordmark')) {
    $('#menu-toggle').setAttribute('aria-expanded','false');
    if (view==='grade') focusEntry();
  }
  const nav=event.target.closest('[data-view]');
  if(nav){event.preventDefault();const next=nav.dataset.view;if(next==='setup'&&!isAdmin())return;view=next;location.hash=next;renderView();
    if(!$('#entry-form')?.contains(document.activeElement)) $('#main').focus();
    window.scrollTo(0,0);return;}
  const button=event.target.closest('[data-action]');if(!button||button.disabled)return;
  const action=button.dataset.action;
  try {
    if(await workflowAction(action,button))return;
    if(action==='retry-audit')await updateAudit();
    else if(action==='entry-mode')changeEntryMode(button.dataset.mode);
    else if(action==='entry-focus'){entryPreferences.focus[isAdmin()?'admin':'grader']=!entryOnlyActive();view='grade';location.hash='grade';saveEntryPreferences();renderView();}
    else if(action==='presentation')await changePresentation(button.dataset.presentation);
    else if(action==='registration-toggle')await toggleRegistration();
    else if(action==='copy-registration-link'){const link=$('#self-registration-link');if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(link.value);notify('Team registration link copied.');}else{link.focus();link.select();notify('Copy the selected registration link.');}}
    else if(action==='reload-answer-key'){noPending();if(!answerDraft?.dirty||confirm('Discard your unsaved answer changes and reload the saved key?'))await loadAnswerKey(true);}
    else if(action==='logout'){noPending();button.disabled=true;await api('/api/logout',{method:'POST'});signedOut();}
    else if(action==='undo')await undo();
    else if(action==='choose-team')chooseTeam();
    else if(action==='edit')openEdit(button.dataset.id);
    else if(action==='delete'){button.disabled=true;await deleteSlip(button.dataset.id);}
    else if(action==='close-dialog')dialog.close();
    else if(action==='export'||action==='backup'){button.disabled=true;await downloadExport(action==='backup');}
    else if(action==='retry-pending'){await executePending();}
    else if(action==='discard-pending'){if(!busy&&confirm(pending?.kind==='presentation'?'The server may already have applied this clock or display change. Check the shared clock first.\n\nClear this local recovery notice? This does not undo the saved action.':pending?.kind==='team_add'?'The team may already be registered. Check the registered teams first.\n\nClear this recovery notice? This does not remove a registered team.':'The host may already have saved this change. Check the submission log first.\n\nClear this local recovery notice? This does not remove a saved slip.'))persistPending(null);}
    else if(action==='freeze'){noPending();button.disabled=true;const frozen=!state.settings.frozen;await api('/api/freeze',{method:'POST',body:{frozen}});stateEpoch++;await refreshAfterSave(frozen?'Public standings are frozen. Grading continues.':'Public standings are live again.',true);}
    else if(action==='demo'){noPending();button.disabled=true;await api('/api/demo',{method:'POST',body:{confirm:'LOAD DEMO'}});stateEpoch++;await refreshAfterSave('Practice contest loaded. Try team 12, slip 9, question 7, interval 300–5k.',true);}
    else if(action==='reset')openResetContest();
    else if(action==='copy-invite'){
      const url=registrationURL().replace(/\/register$/, '');
      const text=`Join the Estimathon grading desk${connection.hosted?'':' on the same Wi-Fi'}: ${url}\nGrader access code: ${connection.grader_code}\nSign in with your own name.`;
      if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(text);notify('Grader invitation copied.');}else prompt('Copy this invitation:',text);
    }else if(action==='paper-pdf'){button.disabled=true;await downloadPaperSlips(button);}
    else if(action==='paper-pdf-again'){button.disabled=true;await downloadPaperAgain(button.dataset.kind);}
    else if(action==='board-prev')changeBoardPage(-1);
    else if(action==='board-next')changeBoardPage(1);
    else if(action==='question-prev')changeBoardPage(-1,true);
    else if(action==='question-next')changeBoardPage(1,true);
    else if(action==='board-rotate'){boardRotating=!boardRotating;boardNextPageAt=Date.now()+12000;updateBoardControls();}
    else if(action==='round-prev')turnRoundPage(-1);
    else if(action==='round-next')turnRoundPage(1);
    else if(action==='round-question-prev')turnRoundPage(-1,true);
    else if(action==='round-question-next')turnRoundPage(1,true);
    else if(action==='fullscreen'){if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}
  }catch(error){notify(error.message,true);}
  finally{button.disabled=false;if(['registration-toggle','reload-answer-key'].includes(action))updateSetupExtras();}
});

document.addEventListener('input',event=>{
  workflowInput(event);
  if(event.target.dataset.answerNumber&&answerDraft){answerDraft.values[event.target.dataset.answerNumber]=event.target.value;answerDraft.dirty=true;}
  if(event.target.id==='new-team-name'){teamNameDraft=event.target.value;teamDraftContestId=state?.contest_id;}
  if(event.target.id==='reset-contest-confirm')$('#reset-contest-form button[type="submit"]').disabled=busy||event.target.value!=='RESET CONTEST';
  if(event.target.id==='round-duration')presentationDurationDraft=event.target.value;
  if(event.target.id==='slip-line'){saveDraft(event.target.value,entryDraft?draftContestId:state?.contest_id);const help=$('#entry-placeholder-help');if(help)help.hidden=!event.target.value.includes('?');}
  if(event.target.dataset.entryField)captureEntryFields();
  if(event.target.id==='log-search'){logSearch=event.target.value;updateLogTable();}
  if(event.target.id==='audit-search')auditSearch=event.target.value;
});
document.addEventListener('change',event=>{if(['print-team','print-codes'].includes(event.target.id))clearPaperDownloads();if(event.target.id==='board-order'){boardOrder=event.target.value;boardPage=0;boardNextPageAt=Date.now()+12000;paintBoard();}});
document.addEventListener('keydown',event=>{
  const shortcut=!event.repeat&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&!['INPUT','SELECT','TEXTAREA'].includes(event.target.tagName);
  if(isProjector&&shortcut&&!$('.projector-menu')?.open){
    if(event.key.toLowerCase()==='f'&&document.fullscreenEnabled)$('[data-action="fullscreen"]')?.click();
    if(projectorFrame&&['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();turnRoundPage(event.key==='ArrowLeft'?-1:1,event.shiftKey);}
  }else if(!isPublic&&view==='board'&&shortcut&&!dialog.open&&['ArrowLeft','ArrowRight'].includes(event.key)){
    event.preventDefault();
    changeBoardPage(event.key==='ArrowLeft'?-1:1,event.shiftKey);
  }
  if(event.key==='Escape' && !dialog.open && !$('#toast').hidden){$('#toast').hidden=true;toastHandler?.abort();}
  if(event.key==='Escape' && $('#menu-toggle[aria-expanded="true"]') && !dialog.open) {
    $('#menu-toggle').setAttribute('aria-expanded','false');
    $('#menu-toggle').focus();
  }
  if(event.key==='F2'&&!event.repeat&&session&&!isPublic&&!dialog.open){event.preventDefault();undo();}
  if(event.key==='Enter'&&event.target.id==='team-search'){event.preventDefault();chooseTeam();}
});
window.addEventListener('hashchange',()=>{
  const next=currentView();
  if(session&&!isPublic&&next!==view&&['grade','queue','log','board','audit','setup'].includes(next)){
    if(next==='setup'&&!isAdmin())return;view=next;renderView();
  }
});
window.addEventListener('storage',event=>{
  if(isPublic)return;
  if(event.key==='estimathon.session')location.reload();
  if(event.key==='estimathon.pending'&&!busy){try{pending=JSON.parse(event.newValue||'null');renderPending();}catch{}}
});

async function start() {
  if(isProjector){pageMeta('Scoreboard','Follow the clock, question results and team rankings.');renderProjector();return;}
  if(isTeamResults){renderTeamResults();return;}
  if(!session){renderLogin();return;}
  try {await refreshState(true);}
  catch(error){if(session){app.innerHTML=`<main id="main" class="loading-screen" tabindex="-1"><div class="error-box" role="alert">${esc(error.message)}</div><button class="btn btn-primary" onclick="location.reload()">Reconnect to contest</button></main>`;}else if(!$('#login-form'))renderLogin();}
}
setInterval(async()=>{
  // Sign-up availability must keep refreshing even if the score request is slow.
  if(isProjector&&!document.hidden)refreshProjectorRegistration();
  if(polling||busy||document.hidden)return;
  polling=true;
  try{if(isTeamResults)await refreshTeamResults();else if(isProjector||view==='board'&&session)await refreshBoard();if(session&&!isPublic){await refreshState();if(view==='grade'||view==='queue')await refreshQueue();if(['board','setup'].includes(view)&&isAdmin())await refreshPresentation();if(view==='setup'&&isAdmin())await refreshRegistration();}}
  catch{connectivity(false);}
  finally{polling=false;}
},2000);
let boardResizeTimer;
window.addEventListener('resize',()=>{clearTimeout(boardResizeTimer);boardResizeTimer=setTimeout(()=>{if(isProjector||view==='board')paintBoard();},100);});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)boardNextPageAt=Date.now()+12000;});
setInterval(()=>{
  updatePresentationClock();
  if(isProjector||document.hidden||view!=='board'||!boardLastLayout)return;
  if(boardRotating&&boardOnline&&boardLastLayout.pages*boardLastLayout.questionPages>1&&Date.now()>=boardNextPageAt){
    if(boardQuestionPage+1<boardLastLayout.questionPages)boardQuestionPage++;
    else{boardQuestionPage=0;boardPage=(boardPage+1)%boardLastLayout.pages;}
    boardNextPageAt=Date.now()+12000;
    paintBoard();
  }
  updateBoardControls();
},250);
start();
