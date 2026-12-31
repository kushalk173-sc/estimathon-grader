'use strict';

(() => {
  const $ = selector => document.querySelector(selector);
  const storageKey = 'estimathon.registration';
  let status = null;
  let connected = false;
  let busy = false;
  let checking = false;
  let statusChecked = false;
  let storageError = false;
  let errorMessage = '';
  let invalidName = false;
  let pendingMessage = '';
  let record = readRecord();
  const blankRecord = () => ({version: 1, pending: null, receipt: null});

  function validTeam(team) {
    return team && Number.isSafeInteger(team.id) && team.id > 0 && typeof team.name === 'string';
  }

  function readRecord() {
    try {
      const raw = localStorage.getItem(storageKey);
      if (!raw) return {version: 1, pending: null, receipt: null};
      const value = JSON.parse(raw);
      if (value?.version !== 1 || (value.pending &&
          (typeof value.pending.contest_id !== 'string' || typeof value.pending.key !== 'string' || typeof value.pending.name !== 'string')) ||
          (value.receipt && (typeof value.receipt.contest_id !== 'string' || !validTeam(value.receipt.team)))) throw new Error('Invalid saved registration');
      return {version: 1, pending: value.pending || null, receipt: value.receipt || null};
    } catch {
      storageError = true;
      return {version: 1, pending: null, receipt: null};
    }
  }

  function persist(next) {
    try {
      const value = JSON.stringify(next);
      localStorage.setItem(storageKey, value);
      if (localStorage.getItem(storageKey) !== value) throw new Error('Registration was not saved');
      record = next;
      storageError = false;
      return true;
    } catch {
      storageError = true;
      errorMessage = 'This browser can’t safely save your registration. Try another browser or ask an organizer for help.';
      return false;
    }
  }

  function isStale() {
    const previous = record.pending || record.receipt;
    return !!(status && previous && previous.contest_id !== status.contest_id);
  }

  // Polling must not re-announce an unchanged status or interrupt a selection.
  function setText(node, value) {
    if (node.textContent !== value) node.textContent = value;
  }

  function render() {
    const stale = isStale();
    const pending = !!record.pending && !stale;
    const receipt = !!record.receipt && !stale && !pending;
    const canRegister = status && connected && status.open && status.remaining > 0 && !storageError;
    const dialog = $('#another-team-dialog');
    const hadFocus = $('#registration-main').contains(document.activeElement) || dialog.open;
    if ((!receipt || !connected) && dialog.open) dialog.close();
    $('#registration-entry').hidden = receipt || pending || stale;
    $('#pending-recovery').hidden = !pending;
    $('#registration-receipt').hidden = !receipt;
    $('#stale-registration').hidden = !stale;
    $('#team-name').disabled = busy || !status || !status.open || status.remaining <= 0 || storageError;
    $('#team-name').setAttribute('aria-invalid', String(invalidName && !!errorMessage));
    $('#register-team').disabled = busy || !canRegister;
    $('#registration-form').setAttribute('aria-busy', String(busy));
    $('#retry-registration').disabled = busy || storageError;
    setText($('#retry-registration'), busy ? 'Checking…' : 'Check registration');
    $('#start-new-registration').disabled = busy || !connected || storageError;
    $('#register-another').disabled = busy || storageError || !connected;
    const statusLine = $('#registration-status');
    const offline = statusChecked && !connected;
    const title = receipt ? 'Your team number' : stale ? 'Contest changed' : pending ? 'Check registration' : 'Team registration';
    const contestName = status?.contest_name || 'Estimathon';
    const pageTitle = `${title} · ${contestName}`;
    if (document.title !== pageTitle) document.title = pageTitle;
    setText($('#contest-name'), contestName);
    $('#contest-name').hidden = !status;
    // Show a useful next step at capacity. Keep a drafted name visible if sign-up
    // closes while a team is typing or checking a submission.
    const unavailable = status && !offline && (!status.open || status.remaining <= 0)
      && !busy && !errorMessage && !storageError && !$('#team-name').value;
    $('#registration-closed').hidden = !unavailable;
    $('#signup-instructions').hidden = Boolean(unavailable);
    for (const field of document.querySelectorAll('#registration-form > :is(label,input,button,.field-help)')) {
      field.hidden = Boolean(unavailable);
    }
    const count = $('#registration-place-count'), label = $('#registration-place-label');
    if (!status || offline) {
      setText(statusLine, 'Team registration');
      setText(count, '');
      setText(label, offline ? 'Availability unknown' : 'Checking availability…');
    } else if (!status.open || status.remaining <= 0) {
      setText(statusLine, status.remaining <= 0 ? 'Registration full' : 'Registration closed');
      setText(count, String(status.team_count));
      setText(label, status.team_count === 1 ? 'team registered' : 'teams registered');
    } else {
      setText(statusLine, 'Register your team');
      setText(count, String(status.remaining));
      setText(label, status.remaining === 1 ? 'team place left' : 'team places left');
    }
    $('#connection-note').hidden = !offline;
    setText($('#connection-note'), receipt ? 'Offline. This number was saved on this device. Check with an organizer before collecting slips.' : 'Registration is offline. We’ll reconnect automatically.');
    const message = storageError && !errorMessage ? 'This browser can’t restore your saved registration. Please ask an organizer for help.' : errorMessage;
    const error = $('#registration-entry').hidden ? $('#registration-save-error') : $('#registration-error');
    for (const area of [$('#registration-save-error'), $('#registration-error')]) {
      area.hidden = !message || area !== error;
      setText(area, area === error ? message : '');
    }
    if (pending) {
      setText($('#pending-title'), busy ? 'Checking registration' : 'Check your registration');
      setText($('#pending-name'), record.pending.name);
      setText($('#pending-message'), pendingMessage || 'We haven’t received confirmation yet. Check again to recover your team number.');
    }
    if (receipt) {
      setText($('#assigned-number'), String(record.receipt.team.id));
      setText($('#receipt-name'), record.receipt.team.name);
      setText($('#receipt-state'), connected ? `Registered for ${contestName}` : 'Saved registration');
      $('#receipt-note').hidden = storageError || !connected;
      $('#receipt-results').hidden = !connected;
      $('#receipt-results').href = `/team-results?team_id=${record.receipt.team.id}`;
    }
    if (stale) {
      setText($('#stale-message'), record.receipt ? `Team ${record.receipt.team.id} (${record.receipt.team.name}) was registered for an earlier contest. Check with the organizers before registering again.` : 'Your unfinished registration belongs to an earlier contest. It will not be submitted to this contest. Check with the organizers before continuing.');
    }
    // Only move focus on a state change that removed the active control.
    if (hadFocus && (document.activeElement === document.body || document.activeElement.closest('[hidden], :disabled'))) {
      if (storageError) error.focus();
      else if (!$('#registration-entry').hidden) focusEntry();
      else $('.slip:not([hidden])').focus();
    }
  }

  async function request(path, options = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(path, {...options, signal: controller.signal, credentials: 'omit', cache: 'no-store'});
      let data;
      try { data = await response.json(); } catch { throw new Error('Unreadable response'); }
      return {response, data};
    } finally { clearTimeout(timeout); }
  }

  async function refreshStatus() {
    if (checking) return;
    checking = true;
    try {
      const {response, data} = await request('/api/registration');
      if (!response.ok || typeof data.contest_id !== 'string' || typeof data.contest_name !== 'string' || typeof data.open !== 'boolean' || !Number.isInteger(data.remaining) || !Number.isInteger(data.team_count)) throw new Error('Registration unavailable');
      status = data;
      connected = true;
    } catch { connected = false; }
    finally { checking = false; statusChecked = true; render(); }
  }

  async function savePending() {
    if (busy || !record.pending || storageError || isStale()) return;
    const pending = {...record.pending};
    busy = true;
    errorMessage = '';
    invalidName = false;
    pendingMessage = 'Waiting for your team number…';
    render();
    try {
      const {response, data} = await request('/api/registration', {
        method: 'POST', headers: {'Content-Type': 'application/json', 'X-Contest-ID': pending.contest_id, 'Idempotency-Key': pending.key},
        body: JSON.stringify({name: pending.name})
      });
      if (response.ok) {
        if (!validTeam(data.team) || data.contest_id !== pending.contest_id) throw new Error('Registration confirmation could not be read');
        const next = {version: 1, pending: null, receipt: {contest_id: data.contest_id, team: data.team}};
        if (!persist(next)) {
          // The existing durable pending request can still recover this receipt.
          record = next;
          errorMessage = 'Your team is registered. Take a screenshot of your number. This browser couldn’t save the confirmation.';
        }
        pendingMessage = '';
      } else {
        const code = response.headers.get('X-Registration-Error');
        const detail = typeof data.detail === 'string' ? data.detail : 'Check your team name and try again.';
        if (response.status >= 500 || response.status === 408 || response.status === 429 || code === 'key_conflict') {
          pendingMessage = response.status === 429 ? 'Registration is busy. Wait a minute, then check again using the button below.' : code === 'key_conflict' ? 'This registration needs an organizer’s help. Please keep this page open and speak to them.' : 'We couldn’t confirm your registration. Check again to recover the same team number.';
        } else if (code === 'stale') {
          pendingMessage = detail;
        } else {
          if (persist(blankRecord())) {
            $('#team-name').value = pending.name;
            invalidName = code === 'duplicate' || (response.status === 422 && !code);
            errorMessage = detail;
          }
        }
      }
    } catch {
      connected = false;
      pendingMessage = 'We couldn’t confirm your registration. Check again to recover the same team number.';
    } finally {
      busy = false;
      render();
      await refreshStatus();
    }
  }

  $('#registration-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (busy || !status || !connected || !status.open || status.remaining <= 0 || storageError) return;
    const saved = readRecord();
    if (saved.pending || saved.receipt) { record = saved; render(); return; }
    const name = $('#team-name').value.trim();
    if (!name) {
      invalidName = true;
      errorMessage = 'Enter your team name.'; render(); $('#team-name').focus(); return;
    }
    const key = crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(24)), value => value.toString(16).padStart(2, '0')).join('');
    const next = {version: 1, pending: {contest_id: status.contest_id, key, name}, receipt: null};
    if (!persist(next)) { render(); return; }
    await savePending();
  });
  $('#team-name').addEventListener('input', () => {
    if (!storageError && errorMessage) { invalidName = false; errorMessage = ''; render(); }
  });
  function focusEntry() {
    if (!$('#team-name').disabled) {
      $('#team-name').focus();
      if (invalidName) $('#registration-error').scrollIntoView({block:'nearest'});
    } else if (!$('#registration-status').hidden) $('#registration-status').focus();
  }
  $('#retry-registration').addEventListener('click', savePending);
  $('#register-another').addEventListener('click', () => {
    if (busy || !connected || !record.receipt || isStale()) return;
    $('#another-team-number').textContent = `Team ${record.receipt.team.id} · ${record.receipt.team.name}`;
    $('#another-team-dialog').showModal();
    $('#cancel-another').focus();
  });
  $('#cancel-another').addEventListener('click', () => $('#another-team-dialog').close());
  $('#confirm-another').addEventListener('click', () => {
    if (!persist(blankRecord())) { $('#another-team-dialog').close(); render(); return; }
    errorMessage = ''; pendingMessage = ''; $('#team-name').value = '';
    $('#another-team-dialog').close(); render();
    focusEntry();
  });
  $('#start-new-registration').addEventListener('click', () => {
    if (busy || !connected || !isStale()) return;
    if (!persist(blankRecord())) { render(); return; }
    errorMessage = ''; pendingMessage = ''; $('#team-name').value = ''; render();
    focusEntry();
  });
  window.addEventListener('storage', event => {
    if (event.key !== storageKey || busy) return;
    if ($('#another-team-dialog').open) $('#another-team-dialog').close();
    record = readRecord(); errorMessage = ''; pendingMessage = ''; render();
  });
  window.addEventListener('online', refreshStatus);
  window.addEventListener('focus', refreshStatus);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshStatus(); });
  setInterval(() => { if (!document.hidden) refreshStatus(); }, 10000);
  render();
  refreshStatus();
})();
