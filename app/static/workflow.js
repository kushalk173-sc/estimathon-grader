'use strict';

let queueData = null;
let queueRequest = 0;
let queueFilter = 'waiting';
let queueSearch = '';
let gradeSelection = null;
let queueNoteDraft = null;
let intakeTeamDraft = '';
let intakeSlipDraft = '';
let intakeCodeDraft = '';
let scanCodeDraft = '';
let scanBusy = false;
let feedbackRequest = 0;
let feedbackTeam = '';
let feedbackData = null;
let feedbackConnected = false;
let feedbackLastConnected = null;

function restoreWorkflow() {
  try {
    const draft=JSON.parse(sessionStorage.getItem('estimathon.workflow')||'null');
    if(draft?.session_token!==session?.token)return;
    gradeSelection=draft.selection||null;
    queueNoteDraft=draft.note||null;
    intakeTeamDraft=draft.intake_team||'';
    intakeSlipDraft=draft.intake_slip||'';
    intakeCodeDraft=draft.intake_code||'';
    scanCodeDraft=draft.scan_code||'';
  } catch { /* Submitted operations also carry their own durable recovery record. */ }
}

function saveWorkflow() {
  try {sessionStorage.setItem('estimathon.workflow',JSON.stringify({session_token:session?.token,selection:gradeSelection,note:queueNoteDraft,intake_team:intakeTeamDraft,intake_slip:intakeSlipDraft,intake_code:intakeCodeDraft,scan_code:scanCodeDraft}));} catch {}
}

function clearWorkflowSession() {
  queueRequest++;
  queueData=null;gradeSelection=null;queueNoteDraft=null;
  queueFilter='waiting';queueSearch='';
  intakeTeamDraft='';intakeSlipDraft='';intakeCodeDraft='';scanCodeDraft='';
}

function workflowEntryTools() {
  if (!state.settings.numbered_slips) return '';
  return `<div id="grade-selection" aria-live="polite">${selectionMarkup()}</div>
  <div class="paper-shortcuts">
    <button class="btn" disabled data-action="claim-next">Checking queue…</button>
    <button class="btn" data-action="set-aside">Set aside for clarification</button>
    <details class="optional-scanner">
    <summary>Scan a slip</summary>
    <form id="scan-form">
      <label for="scan-code">Printed QR code</label>
      <div class="inline-form">
        <input id="scan-code" name="code" value="${esc(scanCodeDraft)}" autocomplete="off" spellcheck="false" required aria-describedby="scan-help scan-error">
        <button class="btn" type="submit">Identify slip</button>
      </div>
      <p id="scan-help" class="field-help">Scanning fills in the team and slip numbers only.</p>
      <div id="scan-error" role="alert"></div>
    </form>
    </details>
  </div>`;
}

function selectionMarkup() {
  if (!gradeSelection) return '';
  const paper = gradeSelection;
  const identity = `<strong>Team ${esc(paper.team_id)} · Slip ${esc(paper.slip_number)}</strong>`;
  if (paper.contest_id !== state?.contest_id || paper.stale) {
    return `<div class="selected-paper selected-paper-stale"><div>${identity}
      <p>The claim or contest changed. Clear this selection and check the paper queue before grading.</p>
    </div><button class="btn btn-small" data-action="clear-selection">Clear outdated selection</button></div>`;
  }
  return `<div class="selected-paper">
    <div>${identity}<span>${esc(paper.team_name)}</span>
      <p>${paper.queue_id ? 'Assigned to this desk' : 'Identified by scanner'}</p>
    </div>
    <div class="actions">${paper.queue_id ? `
      <button class="btn btn-small" data-action="queue-release" data-id="${esc(paper.queue_id)}">Release paper</button>
      <button class="btn btn-small" data-action="queue-review" data-id="${esc(paper.queue_id)}">Flag assigned slip</button>`
      : '<button class="btn btn-small" data-action="clear-selection">Clear selection</button>'}
    </div>
  </div>`;
}

function mayReplaceEntry(teamId,slipNumber) {
  const parts=entryParts();
  if(parts.slice(2).some(value=>value.trim())&&(Number(parts[0])!==teamId||Number(parts[1])!==slipNumber))throw new Error('Finish or clear the current entry before selecting a different paper. Your typed values have been kept.');
}

function selectPaper(identity,item=null) {
  mayReplaceEntry(identity.team_id,identity.slip_number);
  const same=Number(entryParts()[0])===identity.team_id&&Number(entryParts()[1])===identity.slip_number;
  gradeSelection={contest_id:identity.contest_id||queueData?.contest_id||state.contest_id,team_id:identity.team_id,team_name:identity.team_name,slip_number:identity.slip_number,queue_id:item?.id||null,queue_version:item?.version||null,stale:false};
  if(!same||!entryHasAnswers())saveDraft(`${identity.team_id} ${identity.slip_number} `,gradeSelection.contest_id);
  saveWorkflow();
  view='grade';location.hash='grade';renderView();
  focusEntry();
}

async function identifyPaper(form) {
  if (scanBusy) return;
  const field = $('#scan-code', form);
  const code = field.value.trim();
  const token = session?.token, contestId = state?.contest_id;
  const button = $('button', form);
  const current = () => form.isConnected && token === session?.token &&
    contestId === state?.contest_id && field.value.trim() === code;
  button.disabled = true;
  scanBusy = true;
  $('#scan-error').textContent = '';
  try {
    noPending();
    if (!code) throw new Error('Scan the QR code on the paper slip.');
    const identity = await api('/api/barcode/resolve', {method:'POST', body:{code}});
    if (!current()) return;
    await refreshQueue();
    if (!current()) return;
    if (queueData?.contest_id !== identity.contest_id) throw new Error('The contest changed. Check the paper and scan again.');
    const item = queueData.items.find(q => q.team_id === identity.team_id && q.slip_number === identity.slip_number && q.status !== 'void');
    if (item?.status === 'claimed' && !item.can_grade) throw new Error(`This paper is claimed by ${item.claimed_by || 'another grader'}. Use the queue for a handoff.`);
    if (item?.status === 'review') throw new Error('This paper needs clarification. An organizer must resolve it before grading.');
    if (item?.status === 'graded') throw new Error('This slip has already been graded. Use the submission log to correct it.');
    if (queueData.own_claim && queueData.own_claim.id !== item?.id) throw new Error('Finish or release the paper at your desk before selecting another slip.');
    selectPaper(identity, item?.can_grade ? item : null);
    scanCodeDraft = '';
    $('#scan-code').value = '';
    saveWorkflow();
    notify(`Identified team ${identity.team_id}, slip ${identity.slip_number}. Enter the question and bounds.`);
  } catch (error) {
    if (!current()) return;
    $('#scan-error').innerHTML = `<div class="error-box">${esc(error.message)}</div>`;
    field.focus();
    field.select();
  } finally {
    scanBusy = false;
    button.disabled = false;
  }
}

async function refreshQueue() {
  if (!session || isPublic) return;
  const token = session.token, request = ++queueRequest, contestId = state?.contest_id;
  const enabled = state?.settings.numbered_slips;
  const data = enabled ? await api('/api/queue') : {
    items: [], counts: {waiting:0, claimed:0, review:0, graded:0, void:0},
    own_claim: null, contest_id: contestId, revision: state?.revision
  };
  if (token !== session?.token || request !== queueRequest || contestId !== state?.contest_id || data.contest_id !== contestId) return;
  const changed = data.revision !== queueData?.revision || data.contest_id !== queueData?.contest_id;
  queueData = data;
  const next=$('.paper-shortcuts [data-action="claim-next"]');
  if (next) {
    next.disabled=!data.own_claim && data.counts.waiting===0;
    const text=data.own_claim?'Resume assigned slip':next.disabled?'No slips waiting':'Take next waiting slip';
    if (next.textContent!==text) next.textContent=text;
    const clarify=$('.paper-shortcuts [data-action="set-aside"]');
    const label=data.own_claim?'Clarify typed slip':'Set aside for clarification';
    if(clarify.textContent!==label)clarify.textContent=label;
  }
  if (!enabled && gradeSelection) {
    gradeSelection = null;
    saveWorkflow();
  }
  if (gradeSelection?.queue_id && !gradeSelection.stale) {
    const item = data.items.find(q => q.id === gradeSelection.queue_id);
    if (data.contest_id !== gradeSelection.contest_id || !item?.can_grade || item.version !== gradeSelection.queue_version) {
      gradeSelection.stale = true;
      saveWorkflow();
      const selection = $('#grade-selection');
      if (selection) {
        const focused = selection.contains(document.activeElement);
        selection.innerHTML = selectionMarkup();
        if (focused) $('button', selection).focus({preventScroll:true});
      }
    }
  }
  if (view === 'queue' && $('#queue-table')) {
    $('#queue-load-error').textContent = '';
    if (changed) updateQueue();
  }
}

function queueStatus(status) {
  return {waiting:'Waiting',claimed:'At a grading desk',review:'Needs clarification',graded:'Graded',void:'Cancelled'}[status]||status;
}

const queueFilters = [['waiting', 'Waiting'], ['claimed', 'Claimed'], ['review', 'Review'], ['graded', 'Graded'], ['all', 'All']];

function renderQueue() {
  const disabled = state.settings.numbered_slips && state.teams.length ? '' : 'disabled';
  $('#main').innerHTML = heading('Paper queue') + `
    <p id="queue-unavailable" class="notice" hidden></p>
    <div id="queue-note-link"></div>
    <div class="queue-intake-grid">
      <section class="queue-slip">
        <h2 id="intake-heading" class="offscreen">Check in a slip</h2>
        <form id="intake-form" aria-labelledby="intake-heading">
          <div><label for="intake-team">Team number</label>
            <input id="intake-team" type="number" inputmode="numeric" min="1" max="1000000" value="${esc(intakeTeamDraft)}" required ${disabled} aria-describedby="intake-error"></div>
          <div><label for="intake-slip">Slip number</label>
            <input id="intake-slip" type="number" inputmode="numeric" min="1" max="${state.settings.slip_limit}" value="${esc(intakeSlipDraft)}" required ${disabled} aria-describedby="intake-error"></div>
          <button class="btn btn-primary" type="submit" ${disabled}>Mark received</button>
        </form>
        <div id="intake-error" role="alert"></div>
        <div id="intake-readback" role="status" aria-atomic="true"></div>
      </section>
      <section class="queue-tally" aria-label="Checked-in slips">
        <div id="queue-stats" role="status" aria-atomic="true"></div>
        <button class="btn" id="queue-next" data-action="claim-next" disabled hidden>Take next waiting slip</button>
        <div id="queue-own-claim"></div>
      </section>
      <div class="queue-tools">
        <details class="optional-scanner">
          <summary>Use a QR scanner</summary>
          <form id="intake-scan-form">
            <label for="intake-code">Printed QR code</label>
            <div class="inline-form">
              <input id="intake-code" value="${esc(intakeCodeDraft)}" autocomplete="off" spellcheck="false" required ${disabled} aria-describedby="intake-error">
              <button class="btn" type="submit" ${disabled}>Check in scanned slip</button>
            </div>
          </form>
        </details>
        <details>
          <summary>How to handle slips</summary>
          <ol class="guide-list">
            <li><span class="step" aria-hidden="true">1</span><div><b>Waiting tray</b>Check in each slip in arrival order. Leave its team and slip numbers visible.</div></li>
            <li><span class="step" aria-hidden="true">2</span><div><b>Grading desk</b>Take the oldest waiting slip and match both numbers before grading. Release it to return it to the tray.</div></li>
            <li><span class="step" aria-hidden="true">3</span><div><b>After grading</b>File graded slips together. Set unclear papers aside for the organizer.</div></li>
          </ol>
        </details>
      </div>
    </div>
    <section class="panel queue-register" aria-label="Slips by status">
      <div class="toolbar">
        <div id="queue-filter" class="queue-tabs" role="group" aria-label="Filter slips by status">
          ${queueFilters.map(([key, label]) => `<button type="button" data-action="queue-filter" data-status="${key}" aria-pressed="${queueFilter === key}" aria-controls="queue-table">${label} <span></span></button>`).join('')}
        </div>
        <div class="search-box">
          <label for="queue-search">Find a slip</label>
          <input id="queue-search" type="search" value="${esc(queueSearch)}" aria-controls="queue-table" aria-describedby="queue-search-hint">
          <small id="queue-search-hint" class="offscreen">Search by team number, name, grader, or a number prefixed with Slip or Q.</small>
        </div>
      </div>
      <div id="queue-count" class="offscreen" role="status" aria-atomic="true"></div>
      <div id="queue-load-error" role="alert"></div>
      <div id="queue-table"><div class="empty muted" role="status">Loading paper queue…</div></div>
    </section>`;
  updateQueueNoteLink();
  if (queueData) updateQueue();
  const errorBox = $('#queue-load-error');
  refreshQueue().catch(error => {
    if (!errorBox.isConnected) return;
    if (!queueData) $('#queue-table').textContent = '';
    errorBox.innerHTML = `<div class="error-box">${esc(error.message)} Retrying automatically.</div>`;
  });
}

function updateQueueNoteLink() {
  const link = $('#queue-note-link');
  if (link) replaceQueueContent(link, queueNoteDraft ? '<button class="btn section-gap" data-action="queue-resume-note">Resume unsaved note</button>' : '');
}

function queueRow(q, grade) {
  const action = (operation, label, style = '') => `<button class="btn btn-small ${style}" data-action="queue-${operation}" data-id="${q.id}">${label}<span class="offscreen"> for team ${q.team_id}, slip ${q.slip_number}</span></button>`;
  const actions = [];
  if (q.status === 'waiting' && !queueData.own_claim) actions.push(action('claim', 'Take slip'));
  if (q.status === 'claimed') {
    if (q.can_grade) actions.push(action('grade', 'Grade slip'));
    if (q.can_release) actions.push(action('release', 'Release slip'), action('review', 'Request clarification'));
    if (!q.can_grade && isAdmin()) actions.push(action('takeover', 'Take over'));
  }
  if (q.status === 'review' && isAdmin()) actions.push(action('resolve', 'Return to waiting'), action('adjudicate', 'Count as miss'));
  if (q.status !== 'void' && isAdmin()) actions.push(action('void', 'Cancel clerical record', 'btn-ghost'));
  const desk = q.claimed_by || grade?.grader || (q.status === 'waiting' ? 'Unassigned' : '');
  return `<tr data-queue-id="${q.id}">
    <td data-label="Team / Slip"><strong>Team ${q.team_id} · Slip ${q.slip_number}</strong><small>${esc(q.team_name)}</small></td>
    <td data-label="Status"><span class="queue-status" data-state="${q.status}">${esc(queueStatus(q.status))}</span></td>
    <td data-label="Received">${q.received_at ? `${esc(time(q.received_at))}<small>${esc(q.received_by)}</small>` : q.source === 'direct' ? 'Graded directly' : 'No receipt'}</td>
    <td data-label="Desk">${esc(desk)}</td>
    <td data-label="Note" class="queue-note">${esc(q.reason || '')}</td>
    <td data-label="Actions">${actions.length ? `<div class="actions">${actions.join('')}</div>` : ''}</td>
  </tr>`;
}

// A queue refresh can happen between Tab and Enter. Leave unchanged controls
// in place and return to the same paper and action when a different row changed.
const renderedQueue = new WeakMap();
function replaceQueueContent(target, markup) {
  if (renderedQueue.get(target) === markup) return;
  const focused = target.contains(document.activeElement) ? document.activeElement.dataset : null;
  target.innerHTML = markup;
  renderedQueue.set(target, markup);
  if (focused) {
    const match = $(`[data-action="${focused.action}"][data-id="${focused.id}"]`, target);
    (match || $('#queue-filter [aria-pressed="true"]')).focus({preventScroll:!!match});
  }
}

function updateQueue() {
  if (!queueData || !$('#queue-table')) return;
  const enabled = state.settings.numbered_slips && state.teams.length > 0;
  const notice = $('#queue-unavailable');
  notice.hidden = enabled;
  if (!enabled) notice.textContent = state.settings.numbered_slips
    ? 'An organizer must register a team in Contest setup before check-in.'
    : 'An organizer must enable numbered slips in Contest setup before check-in.';
  $('#intake-slip').max = state.settings.slip_limit;
  document.querySelectorAll('.queue-intake-grid input, .queue-intake-grid button').forEach(control => {
    if (!busy) control.disabled = !enabled;
  });
  const waiting = queueData.counts.waiting;
  const own = queueData.own_claim;
  const next = $('#queue-next');
  const canTake = enabled && !own && waiting > 0;
  if (!canTake && document.activeElement === next) $(enabled ? '#intake-team' : '#queue-filter [aria-pressed="true"]').focus();
  next.disabled = next.hidden = !canTake;
  const received = queueData.items.filter(q => q.received_at && q.status !== 'void').length;
  replaceQueueContent($('#queue-stats'), `
    <span><strong>${waiting}</strong> Waiting</span>
    <span><strong>${received}</strong> Received</span>`);
  for (const filter of document.querySelectorAll('#queue-filter button')) {
    const key = filter.dataset.status;
    const count = key === 'all' ? queueData.items.length : queueData.counts[key];
    const value = $('span', filter);
    if (value.textContent !== String(count)) value.textContent = count;
  }
  replaceQueueContent($('#queue-own-claim'), own ? `
    <button class="btn" data-action="queue-grade" data-id="${own.id}">Resume grading Team ${own.team_id} · Slip ${own.slip_number}</button>
    <small>${esc(own.team_name)}</small>` : '');
  const query = queueSearch.trim().toLowerCase();
  const grades = new Map(state.slips.map(s => [s.id, s]));
  const items = queueData.items.filter(q => {
    if (queueFilter !== 'all' && q.status !== queueFilter) return false;
    if (!query) return true;
    const grade = grades.get(q.graded_slip_id);
    return matchesSlipSearch(query, {...q, question: grade?.question},
      `Team ${q.team_id} ${q.team_name} Slip ${q.slip_number} ${q.claimed_by || ''} ${q.received_by || ''} ${grade?.grader || ''}`);
  });
  const count = `${items.length} matching ${items.length === 1 ? 'slip' : 'slips'}`;
  const result = $('#queue-count');
  if (result.textContent !== count) result.textContent = count;
  const table = items.length ? `<div class="table-wrap"><table>
    <caption class="offscreen">Paper queue, ${count}</caption>
    <thead><tr>${['Team / Slip', 'Status', 'Received', 'Desk', 'Note', 'Actions'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead>
    <tbody>${items.map(q => queueRow(q, grades.get(q.graded_slip_id))).join('')}</tbody>
  </table></div>` : queueEmptyState(enabled, query);
  replaceQueueContent($('#queue-table'), table);
}

function queueEmptyState(enabled, query) {
  if (!enabled) return empty('No paper queue', state.settings.numbered_slips
    ? 'Registered teams can hand in their numbered slips here.'
    : 'Grade directly at the grading desk while slips are unnumbered.');
  if (query) return empty('No matching slips', 'Try another team, slip number or grader, or change the status filter.',
    '<button class="btn btn-small" data-action="queue-clear-search">Clear search</button>');
  if (queueFilter === 'waiting') {
    const direct = queueData.items.filter(q => q.status === 'graded' && q.source === 'direct').length;
    const message = queueData.counts.review ? 'Check the Review list for slips that need clarification.'
      : queueData.counts.claimed ? 'Graders have taken the remaining slips.'
      : direct ? `${num(direct)} ${direct === 1 ? 'slip was' : 'slips were'} graded directly, without check-in.`
      : 'Enter the team and slip numbers above to check in the next paper.';
    return empty('Waiting tray empty', message);
  }
  const messages = {
    claimed: ['No slips claimed', 'Slips appear here when a grader takes them from the waiting tray.'],
    graded: ['No slips graded yet', 'Completed grades from the grading desk appear here.'],
    review: ['No slips need clarification', 'A grader can set aside an unclear slip for the organizer to review.'],
    all: ['No slips recorded', 'Check in the first slip above or enter a grade at the grading desk.']
  };
  return empty(...messages[queueFilter]);
}

async function receivePaper(form,scanned=false) {
  const body=scanned?{code:$('#intake-code').value.trim()}:{team_id:Number($('#intake-team').value),slip_number:Number($('#intake-slip').value)};
  $('#intake-readback').textContent = '';
  if (scanned && !body.code) {
    $('#intake-error').textContent = 'Scan the QR code printed on the slip.';
    $('#intake-code').focus();
    return;
  }
  const button=$('button[type="submit"]',form);button.disabled=true;
  if($('#intake-error'))$('#intake-error').innerHTML='';
  try {
    if(pending?.kind==='intake'&&JSON.stringify(pending.body)===JSON.stringify(body)){await executePending();return;}
    await beginChange('intake','POST','/api/intake',body,{label:scanned?'Check in scanned paper':`Receive team ${body.team_id}, slip ${body.slip_number}`});
  }catch(error){if($('#intake-error'))$('#intake-error').innerHTML=`<div class="error-box">${esc(error.message)}</div>`;else notify(error.message,true);}
  finally{button.disabled=false;}
}

async function takeNextPaper() {
  noPending();
  if(entryHasAnswers()&&!gradeSelection?.queue_id)throw new Error('Finish or clear the current entry before taking another paper.');
  await beginChange('queue_claim','POST','/api/queue/claim-next',{}, {label:'Take next waiting paper'});
}

function openQueueNote(action,item=null,restore=false) {
  noPending();
  const labels={review:'Request clarification',resolve:'Return to waiting',takeover:'Take over slip',void:'Cancel record',adjudicate:'Count as miss',intake_review:'Request clarification'};
  let draft=restore?queueNoteDraft:{action,id:item?.id,version:item?.version,contest_id:state.contest_id,team_id:item?.team_id,team_name:item?.team_name,slip_number:item?.slip_number,reason:'',question:''};
  if(action==='intake_review'&&!restore){const parts=entryParts();draft.team_id=Number(parts[0]);draft.slip_number=Number(parts[1]);draft.team_name=state.teams.find(t=>t.id===draft.team_id)?.name||'';if(!draft.team_name||!Number.isInteger(draft.slip_number)||draft.slip_number<1||draft.slip_number>state.settings.slip_limit)throw new Error('Enter a valid team and slip number first. The question and bounds can remain incomplete.');}
  const sameNote=queueNoteDraft?.contest_id===draft.contest_id&&queueNoteDraft?.action===draft.action&&queueNoteDraft?.team_id===draft.team_id&&queueNoteDraft?.slip_number===draft.slip_number;
  if(!restore&&queueNoteDraft?.reason&&!sameNote&&!confirm('An unsaved clarification note is kept in this browser. Replace it with a note for this paper?'))return;
  if(!restore&&sameNote){draft.reason=queueNoteDraft.reason;draft.question=queueNoteDraft.question;}
  queueNoteDraft=draft;saveWorkflow();
  const guidance = {
    adjudicate: 'This submission may replace an earlier answer. No bounds will be recorded.',
    void: 'For clerical errors only. Cancelling removes the grade and frees this slip number.',
    takeover: 'Collect the slip first. The other desk will lose its claim.',
    resolve: 'Record the clarification, then put the slip in the waiting tray.',
    review: 'Give the paper to the organizer with the details below.',
    intake_review: 'Give the paper to the organizer with the details below.'
  };
  dialog.innerHTML = `<div class="panel-head">
    <h2 id="edit-title">${esc(labels[draft.action])}</h2>
    <button class="btn btn-ghost btn-icon" data-action="close-dialog" aria-label="Close ${['review','intake_review','resolve'].includes(draft.action)?'clarification':'paper'} dialog">${icon('close')}</button>
  </div>
  <form id="queue-action-form" aria-describedby="queue-paper-id">
    <p id="queue-paper-id"><strong>Team ${esc(draft.team_id)} · Slip ${esc(draft.slip_number)}</strong>${esc(draft.team_name)}</p>
    <p class="setup-intro">${esc(guidance[draft.action])}</p>
    ${draft.action === 'adjudicate' ? `
      <label for="queue-question">Known question number</label>
      <input id="queue-question" type="number" inputmode="numeric" min="1" max="${state.settings.question_count}" required value="${esc(draft.question)}">` : ''}
    <label for="queue-reason" class="section-gap">${draft.action === 'resolve' ? 'Resolution' : draft.action.includes('review') ? 'What needs checking?' : 'Reason'}</label>
    <textarea id="queue-reason" maxlength="500" rows="4" required aria-describedby="queue-paper-id queue-action-error">${esc(draft.reason)}</textarea>
    <div id="queue-action-error" class="error-box" role="alert"></div>
    <div class="form-footer">
      <button type="button" class="btn" data-action="close-dialog">Keep note for later</button>
      <button type="submit" class="btn ${draft.action === 'void' || draft.action === 'adjudicate' ? 'btn-danger' : 'btn-primary'}">${esc(labels[draft.action])}</button>
    </div>
  </form>`;
  dialog.addEventListener('close', updateQueueNoteLink, {once:true});
  dialog.showModal();
  ($('#queue-question') || $('#queue-reason')).focus();
}

async function submitQueueNote(form) {
  const draft={...queueNoteDraft,reason:$('#queue-reason').value.trim(),question:$('#queue-question')?.value||''};
  queueNoteDraft=draft;saveWorkflow();
  $('#queue-action-error').textContent = '';
  if (!draft.reason) {
    $('#queue-action-error').textContent = 'Write a note explaining this change.';
    $('#queue-reason').focus();
    return;
  }
  const body=draft.action==='intake_review'?{team_id:draft.team_id,slip_number:draft.slip_number,reason:draft.reason}:{version:draft.version,reason:draft.reason,...(draft.action==='adjudicate'?{question:Number(draft.question)}:{})};
  const path=draft.action==='intake_review'?'/api/intake':`/api/queue/${draft.id}/${draft.action}`;
  const button=$('button[type="submit"]',form);button.disabled=true;
  try {
    if(pending?.kind==='queue_note'&&pending.path===path&&JSON.stringify(pending.body)===JSON.stringify(body)){await executePending();return;}
    await beginChange('queue_note','POST',path,body,{label:`${draft.action}: team ${draft.team_id}, slip ${draft.slip_number}`,contestId:draft.contest_id});
  }catch(error){if($('#queue-action-error'))$('#queue-action-error').textContent=error.message;else notify(error.message,true);}
  finally{button.disabled=false;}
}

async function workflowAction(action,button) {
  if(action==='claim-next'){await takeNextPaper();return true;}
  if (action === 'clear-selection') {
    noPending();
    if (gradeSelection?.queue_id && !gradeSelection.stale && gradeSelection.contest_id === state?.contest_id) {
      throw new Error('Release the claimed paper through the queue first.');
    }
    gradeSelection = null;
    saveWorkflow();
    $('#grade-selection').textContent = '';
    focusEntry();
    return true;
  }
  if (action === 'set-aside') {
    const [team, slip] = entryParts();
    await refreshQueue();
    if (!button.isConnected) return true;
    const parts = entryParts();
    if (queueData?.contest_id !== state.contest_id || team !== parts[0] || slip !== parts[1]) {
      throw new Error('The contest or slip changed. Check the entry and try again.');
    }
    const item = queueData.items.find(q => q.team_id === Number(team) && q.slip_number === Number(slip) && q.status !== 'void');
    if (!item) openQueueNote('intake_review');
    else if (item.status === 'claimed' && item.can_release) openQueueNote('review', item);
    else throw new Error('Use the queue to claim or review this existing paper before changing its status.');
    return true;
  }
  if(action==='queue-resume-note'){if(queueNoteDraft)openQueueNote(queueNoteDraft.action,null,true);return true;}
  if (action === 'queue-clear-search') {
    const field = $('#queue-search');
    queueSearch = field.value = '';
    field.focus();
    updateQueue();
    return true;
  }
  if (action === 'queue-filter') {
    queueFilter = button.dataset.status;
    document.querySelectorAll('#queue-filter button').forEach(filter => {
      const selected = filter.dataset.status === queueFilter;
      filter.setAttribute('aria-pressed', String(selected));
    });
    updateQueue();
    return true;
  }
  if(!action.startsWith('queue-'))return false;
  noPending();
  const item=queueData?.items.find(q=>q.id===Number(button.dataset.id));
  if(!item)throw new Error('This queue item changed. Refresh the queue and try again.');
  const operation=action.slice(6);
  if(operation==='grade'){if(!item.can_grade)throw new Error('This paper belongs to another grading desk.');selectPaper({...item,contest_id:queueData.contest_id},item);}
  else if(operation==='claim'){mayReplaceEntry(item.team_id,item.slip_number);await beginChange('queue_claim','POST',`/api/queue/${item.id}/claim`,{version:item.version},{label:`Take team ${item.team_id}, slip ${item.slip_number}`});}
  else if(operation==='release')await beginChange('queue_release','POST',`/api/queue/${item.id}/release`,{version:item.version},{label:`Release team ${item.team_id}, slip ${item.slip_number}`});
  else if(['review','resolve','takeover','void','adjudicate'].includes(operation))openQueueNote(operation,item);
  return true;
}

async function workflowSaved(record,result) {
  if(record.kind==='create'){
    if(gradeSelection&&gradeSelection.team_id===result.slip.team_id&&gradeSelection.slip_number===result.slip.slip_number){gradeSelection=null;saveWorkflow();if($('#grade-selection'))$('#grade-selection').innerHTML='';}
    return;
  }
  if(record.kind==='intake'){
    if(record.body.code){if(intakeCodeDraft.trim()===record.body.code)intakeCodeDraft='';if($('#intake-code'))$('#intake-code').value=intakeCodeDraft;}
    else if(Number(intakeTeamDraft)===record.body.team_id&&Number(intakeSlipDraft)===record.body.slip_number){intakeTeamDraft='';intakeSlipDraft='';if($('#intake-team'))$('#intake-team').value='';if($('#intake-slip'))$('#intake-slip').value='';}
    saveWorkflow();
    if ($('#intake-readback')) {
      const paper = result.item;
      $('#intake-readback').innerHTML = `<div class="notice"><div>
        <strong>Team ${paper.team_id} · Slip ${paper.slip_number}</strong>
        <p>${esc(paper.team_name)} · ${paper.status === 'waiting' ? 'Checked in' : esc(queueStatus(paper.status))}</p>
      </div></div>`;
    }
    const nextField = record.body.code ? $('#intake-code') : $('#intake-team');
    if (nextField && !nextField.value && (document.activeElement === document.body || nextField.form.contains(document.activeElement))) nextField.focus();
  }
  if(record.kind==='queue_claim'){
    if(!result.item){notify('No waiting paper. You can keep grading directly.');return;}
    selectPaper({...result.item,contest_id:record.contest_id},result.item);
  }
  if(record.kind==='queue_release'||record.kind==='queue_note'){
    let draftParts=null;
    try{draftParts=entryParts();}catch{ /* A newer malformed draft must not interrupt saved-paper cleanup. */ }
    if(draftParts&&result.item&&entryDraft===record.draft_line&&draftContestId===record.contest_id&&(record.entry_version===undefined||record.entry_version===entryDraftVersion)&&Number(draftParts[0])===result.item.team_id&&Number(draftParts[1])===result.item.slip_number&&!record.path.endsWith('/takeover')){saveDraft('');syncEntryInputs();}
    if(gradeSelection&&result.item&&gradeSelection.team_id===result.item.team_id&&gradeSelection.slip_number===result.item.slip_number){gradeSelection=null;saveWorkflow();if($('#grade-selection'))$('#grade-selection').innerHTML='';}
    if(record.kind==='queue_note'){
      if(queueNoteDraft?.reason.trim()===record.body.reason&&String(queueNoteDraft?.question||'')===String(record.body.question||'')){queueNoteDraft=null;saveWorkflow();if(dialog.open)dialog.close();}
      else notify('The submitted note was saved. Your newer note text is still kept in this browser.');
      if(record.path.endsWith('/takeover')&&result.item)selectPaper({...result.item,contest_id:record.contest_id},result.item);
      if(result.slip){lastReadback={slip:result.slip,standing:result.standing};if($('#readback'))$('#readback').innerHTML=readbackMarkup();}
    }
  }
}

function workflowError(record,message) {
  const target=record.kind==='queue_note'?$('#queue-action-error'):record.kind==='intake'?$('#intake-error'):null;
  if(!target)return false;
  if(record.kind==='queue_note')target.textContent=message;else target.innerHTML=`<div class="error-box">${esc(message)}</div>`;
  return true;
}

function workflowInput(event) {
  const id=event.target.id;
  if(id==='queue-search'){queueSearch=event.target.value;updateQueue();return;}
  if(id==='intake-team')intakeTeamDraft=event.target.value;
  else if(id==='intake-slip')intakeSlipDraft=event.target.value;
  else if(id==='intake-code')intakeCodeDraft=event.target.value;
  else if(id==='scan-code')scanCodeDraft=event.target.value;
  else if(id==='queue-reason'&&queueNoteDraft)queueNoteDraft.reason=event.target.value;
  else if(id==='queue-question'&&queueNoteDraft)queueNoteDraft.question=event.target.value;
  else return;
  saveWorkflow();
}

function renderTeamResults() {
  const initial = new URLSearchParams(location.search).get('team_id');
  pageMeta('Team results', 'Check your Estimathon rank, score, question results and paper slips.');
  app.innerHTML = `<div class="public-page">
    ${publicHeader()}
    <main class="team-results-page${initial === null ? ' awaiting-lookup' : ''}" id="main" tabindex="-1">
      <div class="results-lookup">
        <div>
          <h1>Team results</h1>
          <p id="lookup-help">Find your number on a paper slip.</p>
        </div>
        <form id="team-results-form" novalidate>
          <label for="team-results-number">Team number</label>
          <div class="lookup-controls">
            <input id="team-results-number" type="text" inputmode="numeric" enterkeyhint="go" autocomplete="off"
              required aria-describedby="lookup-help lookup-error" value="${esc(initial || '')}">
            <button class="btn btn-primary" type="submit">Show results</button>
          </div>
          <p id="lookup-error" role="alert"></p>
        </form>
      </div>
      <p id="team-results-status" role="status"></p>
      <div id="team-results-content"></div>
      <p class="results-help">For corrections, take your slip to the grading desk.</p>
    </main>
    ${siteFooter()}
  </div>`;
  $('#team-results-number').addEventListener('input', () => {
    // A shared device must never display the previous team's score under a new number.
    if (feedbackTeam || $('#lookup-error').textContent) clearTeamResults();
  });
  if (initial !== null) submitTeamResults(false);
}

function setLookupMessage(node, message) {
  if (node.textContent !== message) node.textContent = message;
}

function lookupError(message) {
  setLookupMessage($('#lookup-error'), message);
  $('#team-results-number').setAttribute('aria-invalid', String(Boolean(message)));
}

function resultStatus(message, state = '') {
  const status = $('#team-results-status');
  status.className = state;
  setLookupMessage(status, message);
}

function clearTeamResults() {
  feedbackRequest++;
  feedbackTeam = '';
  feedbackData = null;
  feedbackLoading = '';
  feedbackMarkup = '';
  $('#team-results-content').replaceChildren();
  lookupError('');
  resultStatus('');
  if (location.search) history.replaceState(null, '', '/team-results');
  document.title = 'Team results · Estimathon';
}

function questionResults(team) {
  // The standing uses the highest numbered graded slip per question. Keep
  // public integer ratios exact even when they exceed Number.MAX_SAFE_INTEGER.
  const counting = new Map();
  for (const slip of team.slips || []) {
    if (slip.status === 'graded' && slip.question) {
      counting.set(slip.question, Math.max(slip.slip_number, counting.get(slip.question) || 0));
    }
  }
  const questions = team.question_results || [];
  let subtotal = 0n;
  const rows = [];
  for (let i = 0; i < questions.length; i++) {
    const q = questions[i];
    if (q.status === 'blank') {
      while (questions[i + 1]?.status === 'blank') i++;
      const range = questions[i] === q ? `Q${q.question}` : `Q${q.question}–Q${questions[i].question}`;
      rows.push(`<tr class="ungraded"><th scope="row">${range}</th><td colspan="3">No graded slip</td></tr>`);
      continue;
    }
    const good = q.status === 'good';
    if (good) subtotal += BigInt(q.ratio);
    rows.push(`<tr>
      <th scope="row">Q${q.question}</th>
      <td>${counting.get(q.question) ?? 'N/A'}</td>
      <td class="${good ? 'good' : 'miss'}">${good ? 'Good' : 'Miss'}</td>
      <td class="penalty">${good ? '+' + esc(num(q.ratio)) : '×'}</td>
    </tr>`);
  }
  return `<table class="question-ledger" aria-labelledby="question-results">
    <thead><tr><th scope="col">Question</th><th scope="col">Slip</th><th scope="col">Result</th><th scope="col">Penalty</th></tr></thead>
    <tbody>${rows.join('')}</tbody>
    <tfoot><tr><th scope="row" colspan="3">Interval penalties</th><td class="penalty">${num(subtotal)}</td></tr></tfoot>
  </table>
  <p class="results-help">Penalties add to the base score. Each miss or unanswered question applies the contest multiplier.</p>`;
}

function slipResults(team) {
  const counts = team.processing;
  if (counts?.received_count == null || !Array.isArray(team.slips)) {
    return '<p class="results-help">Slip details were unavailable when these results were frozen.</p>';
  }
  const slips = team.slips.map(slip => `<li>
    <b>Slip ${slip.slip_number}</b>
    <span>${esc(queueStatus(slip.status))}${slip.question ? ` · Q${slip.question}` : ''}</span>
  </li>`);
  const summary = [
    [counts.waiting_count, 'waiting'],
    [counts.claimed_count, 'at a desk'],
    [counts.review_count, 'for review']
  ].map(([n, label]) => `<span><b>${n}</b> ${label}</span>`).join('');
  return `<p class="slip-totals">${summary}</p>
    ${slips.length ? `<ul class="slip-history">${slips.join('')}</ul>` : '<p class="results-help">No slips recorded yet.</p>'}
    <p class="results-help">${counts.received_count} checked in · ${counts.graded_count} graded.
      ${counts.received_count < counts.graded_count ? 'Graders can enter slips without check-in.' : ''}
    </p>`;
}

let feedbackMarkup = '';
let feedbackLoading = '';
function renderFeedback() {
  const data = feedbackData;
  const team = data.teams.find(t => t.team_id === Number(feedbackTeam));
  if (!team) {
    feedbackMarkup = '';
    const content = $('#team-results-content');
    if (content.childElementCount) content.replaceChildren();
    resultStatus('');
    lookupError(data.frozen ? 'This team is missing from the frozen standings. Check with an organizer.'
      : 'Team not found. Check the number on your slip.');
    return;
  }
  lookupError('');
  if (!feedbackConnected) {
    resultStatus(`Offline. Showing ${data.frozen ? 'frozen ' : ''}results last checked at ${time(feedbackLastConnected)}.`, 'offline');
  } else if (data.frozen) {
    resultStatus('Results frozen. Scores and slip updates will resume when the organizer releases them.', 'frozen');
  } else {
    resultStatus('Live · refreshes every 2 seconds', 'live');
  }
  const title = `Team ${team.team_id} results · ${data.settings.contest_name}`;
  if (document.title !== title) document.title = title;
  const html = `<section aria-labelledby="result-team" class="result-summary">
      <div class="result-identity">
        <h2 id="result-team" tabindex="-1"><span>Team ${team.team_id}</span> <bdi>${esc(team.team_name)}</bdi></h2>
        <p>${team.good_count}/${data.settings.question_count} good answers · ${team.slips_used}/${data.settings.slip_limit} graded slips</p>
      </div>
      <div class="result-numbers">
        <p>Rank <strong>${team.rank}</strong></p>
        <p>Score <strong>${esc(num(team.score))}</strong></p>
      </div>
    </section>
    <div class="result-detail">
      <section aria-labelledby="question-results">
        <h3 id="question-results">Question results</h3>
        <p class="results-help">The highest numbered graded slip counts for each question.</p>
        ${questionResults(team)}
      </section>
      <section aria-labelledby="paper-progress">
        <h3 id="paper-progress">Paper slips</h3>
        ${slipResults(team)}
      </section>
    </div>`;
  if (html !== feedbackMarkup) {
    const headingFocused = document.activeElement.id === 'result-team';
    $('#team-results-content').innerHTML = html;
    feedbackMarkup = html;
    if (headingFocused) $('#result-team').focus({preventScroll:true});
  }
}

async function refreshTeamResults(focusResult = false) {
  const selection = feedbackTeam;
  if (!selection || feedbackLoading === selection) return;
  const request = ++feedbackRequest;
  feedbackLoading = selection;
  try {
    const data = await api(`/api/team-results?team_id=${selection}`);
    if (request !== feedbackRequest) return;
    if (!Array.isArray(data?.teams) || !data.settings) throw new Error('Incomplete team results');
    feedbackData = data;
    feedbackConnected = true;
    feedbackLastConnected = new Date().toISOString();
    renderFeedback();
    // Dismiss the phone keyboard on explicit lookup, without shifting focus on a poll.
    if (focusResult && $('#team-results-form').contains(document.activeElement)) {
      const heading = $('#result-team');
      if (heading) heading.focus();
      else $('#team-results-number').focus();
    }
  } catch (error) {
    if (request !== feedbackRequest) return;
    feedbackConnected = false;
    if (error.status === 404 || error.status === 422) {
      clearTeamResults();
      lookupError('Team not found. Check the number on your slip.');
    } else if (feedbackData?.teams.length) {
      renderFeedback();
    } else {
      resultStatus('Offline. We’ll retry this lookup automatically.', 'offline');
    }
  } finally {
    if (request === feedbackRequest) feedbackLoading = '';
  }
}

function submitTeamResults(focusResult = true) {
  const field = $('#team-results-number');
  const value = field.value.trim();
  if (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 1000000) {
    clearTeamResults();
    lookupError('Enter a team number from 1 to 1,000,000 using digits only.');
    if (focusResult) field.focus();
    return;
  }
  $('.team-results-page').classList.remove('awaiting-lookup');
  feedbackTeam = String(Number(value));
  history.replaceState(null, '', `/team-results?team_id=${feedbackTeam}`);
  if (!feedbackData) resultStatus(`Looking up team ${feedbackTeam}…`);
  refreshTeamResults(focusResult);
}
