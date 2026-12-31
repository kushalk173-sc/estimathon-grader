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
  return `<div class="paper-shortcuts">
    <button class="btn btn-small" data-action="claim-next">Take next waiting slip</button>
    <button class="btn btn-small" data-action="set-aside">Needs clarification</button>
  </div>
  <div id="grade-selection" aria-live="polite">${selectionMarkup()}</div>
  <details class="optional-scanner">
    <summary>Identify a slip with a QR scanner</summary>
    <form id="scan-form">
      <label for="scan-code">Printed QR code</label>
      <div class="inline-form">
        <input id="scan-code" name="code" value="${esc(scanCodeDraft)}" autocomplete="off" spellcheck="false" required aria-describedby="scan-help scan-error">
        <button class="btn" type="submit">Identify slip</button>
      </div>
      <p id="scan-help" class="field-help">Scanning fills in the team and slip numbers. Enter the question and bounds to grade the answer.</p>
      <div id="scan-error" role="alert"></div>
    </form>
  </details>`;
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
      <p>${paper.queue_id ? 'Take the matching slip from the waiting tray and enter the answer.' : 'Check the numbers on the slip, then enter the question and bounds.'}</p>
    </div>
    <div class="actions">${paper.queue_id ? `
      <button class="btn btn-small" data-action="queue-release" data-id="${esc(paper.queue_id)}">Release paper</button>
      <button class="btn btn-small" data-action="queue-review" data-id="${esc(paper.queue_id)}">Needs clarification</button>`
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

function queueBadge(status) {
  const color=status==='graded'?'green':status==='review'?'amber':status==='claimed'?'green':'muted';
  return `<span class="badge badge-${color}">${esc(queueStatus(status))}</span>`;
}

const queueFilters = [['waiting', 'Waiting'], ['claimed', 'Claimed'], ['review', 'Needs clarification'], ['graded', 'Graded'], ['all', 'All']];

function renderQueue() {
  const disabled = state.settings.numbered_slips ? '' : 'disabled';
  const takeNext = `<button class="btn btn-primary" data-action="claim-next" ${disabled}>Take next waiting slip</button>`;
  $('#main').innerHTML = heading('Paper queue', 'Check in slips for other graders or take the oldest waiting slip.', takeNext) + `
    <p id="queue-unavailable" class="notice" ${disabled ? '' : 'hidden'}>An organizer must enable numbered slips in Contest setup before check-in.</p>
    <div id="queue-stats"></div>
    <div id="queue-own-claim"></div>
    <div id="queue-note-link"></div>
    <div class="queue-intake-grid">
      <section class="panel">
        <div class="panel-head"><h2>Check in a slip</h2></div>
        <div class="panel-body">
          <form id="intake-form">
            <div class="form-grid">
              <div><label for="intake-team">Team number</label>
                <input id="intake-team" type="number" inputmode="numeric" min="1" max="1000000" value="${esc(intakeTeamDraft)}" required ${disabled} aria-describedby="intake-error"></div>
              <div><label for="intake-slip">Slip number</label>
                <input id="intake-slip" type="number" inputmode="numeric" min="1" max="${state.settings.slip_limit}" value="${esc(intakeSlipDraft)}" required ${disabled} aria-describedby="intake-error"></div>
            </div>
            <button class="btn btn-primary section-gap" type="submit" ${disabled}>Mark received</button>
          </form>
          <details class="optional-scanner">
            <summary>Check in with a QR scanner</summary>
            <form id="intake-scan-form">
              <label for="intake-code">Printed QR code</label>
              <div class="inline-form">
                <input id="intake-code" value="${esc(intakeCodeDraft)}" autocomplete="off" spellcheck="false" required ${disabled} aria-describedby="intake-error">
                <button class="btn" type="submit" ${disabled}>Check in scanned slip</button>
              </div>
            </form>
          </details>
          <div id="intake-error" role="alert"></div>
          <div id="intake-readback" role="status" aria-atomic="true"></div>
        </div>
      </section>
      <section class="panel">
        <div class="panel-head"><h2>Where each slip goes</h2></div>
        <div class="panel-body">
          <ol class="guide-list">
            <li><span class="step" aria-hidden="true">1</span><div><b>Waiting tray</b>After check-in, leave both numbers visible. Check-in records receipt only.</div></li>
            <li><span class="step" aria-hidden="true">2</span><div><b>Grading desk</b>Take the slip with the assigned team and slip numbers. Release it to return it to the tray.</div></li>
            <li><span class="step" aria-hidden="true">3</span><div><b>After grading</b>File graded slips in Done. If the writing is unclear, ask the organizer for clarification.</div></li>
          </ol>
        </div>
      </section>
    </div>
    <section class="panel section-gap" aria-label="Slips by status">
      <div class="toolbar">
        <div id="queue-filter" class="queue-tabs" role="group" aria-label="Filter slips by status">
          ${queueFilters.map(([key, label]) => `<button class="btn btn-small${queueFilter === key ? ' btn-primary' : ''}" data-action="queue-filter" data-status="${key}" aria-pressed="${queueFilter === key}">${label}</button>`).join('')}
        </div>
        <div class="search-box">
          <label for="queue-search">Search by team, slip or grader</label>
          <input id="queue-search" type="search" value="${esc(queueSearch)}" aria-controls="queue-table">
        </div>
      </div>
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

function queueRow(q) {
  const action = (operation, label, style = '') => `<button class="btn btn-small ${style}" data-action="queue-${operation}" data-id="${q.id}">${label}<span class="offscreen"> for team ${q.team_id}, slip ${q.slip_number}</span></button>`;
  const actions = [];
  if (q.status === 'waiting') actions.push(action('claim', 'Take slip'));
  if (q.status === 'claimed') {
    if (q.can_grade) actions.push(action('grade', 'Grade slip'));
    if (q.can_release) actions.push(action('release', 'Release slip'), action('review', 'Request clarification'));
    if (!q.can_grade && isAdmin()) actions.push(action('takeover', 'Take over'));
  }
  if (q.status === 'review' && isAdmin()) actions.push(action('resolve', 'Return to waiting'), action('adjudicate', 'Count as miss'));
  if (q.status !== 'void' && isAdmin()) actions.push(action('void', 'Cancel clerical record', 'btn-ghost'));
  return `<tr data-queue-id="${q.id}">
    <td data-label="Team / Slip"><strong>Team ${q.team_id} · Slip ${q.slip_number}</strong><small>${esc(q.team_name)}</small></td>
    <td data-label="Status">${queueBadge(q.status)}</td>
    <td data-label="Received">${q.received_at ? `${esc(time(q.received_at))}<small>${esc(q.received_by)}</small>` : q.source === 'direct' ? 'Graded directly' : 'No receipt'}</td>
    <td data-label="Desk">${esc(q.claimed_by || 'Unassigned')}</td>
    <td data-label="Note" class="queue-note">${esc(q.reason || 'None')}</td>
    <td data-label="Actions">${actions.length ? `<div class="actions">${actions.join('')}</div>` : 'None'}</td>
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
  const enabled = state.settings.numbered_slips;
  $('#queue-unavailable').hidden = enabled;
  $('#intake-slip').max = state.settings.slip_limit;
  document.querySelectorAll('[data-action="claim-next"], .queue-intake-grid input, .queue-intake-grid button').forEach(control => {
    if (!busy) control.disabled = !enabled;
  });
  const stats = queueFilters.slice(0, 4).map(([key, label]) =>
    `<div class="stat"><span class="stat-label">${label}</span><span class="stat-value">${queueData.counts[key]}</span></div>`);
  replaceQueueContent($('#queue-stats'), `<div class="stats-row">${stats.join('')}</div>`);
  const own = queueData.own_claim;
  replaceQueueContent($('#queue-own-claim'), own ? `<div class="notice">
    <div><strong>Team ${own.team_id} · Slip ${own.slip_number} · ${esc(own.team_name)}</strong><p>This slip is assigned to your desk.</p></div>
    <button class="btn" data-action="queue-grade" data-id="${own.id}">Resume grading</button>
  </div>` : '');
  const query = queueSearch.trim().toLowerCase();
  const items = queueData.items.filter(q => (queueFilter === 'all' || q.status === queueFilter) &&
    `team ${q.team_id} ${q.team_name} slip ${q.slip_number} ${q.claimed_by || ''} ${q.received_by || ''}`.toLowerCase().includes(query));
  const table = items.length ? `<div class="table-wrap"><table>
    <caption class="offscreen">Paper queue, ${items.length} matching ${items.length === 1 ? 'slip' : 'slips'}</caption>
    <thead><tr>${['Team / Slip', 'Status', 'Received', 'Desk', 'Note', 'Actions'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead>
    <tbody>${items.map(queueRow).join('')}</tbody>
  </table></div>` : query ? empty('No matching slips', 'Try a different team, slip number or grader.')
    : empty('No paper in this view', queueFilter === 'waiting' ? 'Checked-in slips appear here until a grader takes them.' : 'Choose another status to find a slip.');
  replaceQueueContent($('#queue-table'), table);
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
  const labels={review:'Set aside for clarification',resolve:'Return resolved paper to waiting',takeover:'Take over this paper',void:'Cancel a clerical record',adjudicate:'Count this paper as a miss',intake_review:'Set aside for clarification'};
  let draft=restore?queueNoteDraft:{action,id:item?.id,version:item?.version,contest_id:state.contest_id,team_id:item?.team_id,team_name:item?.team_name,slip_number:item?.slip_number,reason:'',question:''};
  if(action==='intake_review'&&!restore){const parts=entryParts();draft.team_id=Number(parts[0]);draft.slip_number=Number(parts[1]);draft.team_name=state.teams.find(t=>t.id===draft.team_id)?.name||'';if(!draft.team_name||!Number.isInteger(draft.slip_number)||draft.slip_number<1||draft.slip_number>state.settings.slip_limit)throw new Error('Enter a valid team and slip number first. The question and bounds can remain incomplete.');}
  const sameNote=queueNoteDraft?.contest_id===draft.contest_id&&queueNoteDraft?.action===draft.action&&queueNoteDraft?.team_id===draft.team_id&&queueNoteDraft?.slip_number===draft.slip_number;
  if(!restore&&queueNoteDraft?.reason&&!sameNote&&!confirm('An unsaved clarification note is kept in this browser. Replace it with a note for this paper?'))return;
  if(!restore&&sameNote){draft.reason=queueNoteDraft.reason;draft.question=queueNoteDraft.question;}
  queueNoteDraft=draft;saveWorkflow();
  const guidance = {
    adjudicate: 'Confirm the question number first. This miss counts as a submission and may replace an earlier answer. No bounds will be recorded.',
    void: 'Use this only for a clerical error. Cancellation removes any linked grade and frees the slip number. Keep legitimate wrong answers on record.',
    takeover: 'Collect the slip from the other grader first. That desk will lose access to this claim.',
    resolve: 'Record the clarification and return the slip to the waiting tray.',
    review: 'Describe what needs checking and give the slip to an organizer.',
    intake_review: 'Describe what needs checking and give the slip to an organizer.'
  };
  dialog.innerHTML = `<div class="panel-head">
    <div>
      <h2 id="edit-title">${esc(labels[draft.action])}</h2>
      <p>Team ${esc(draft.team_id)} · Slip ${esc(draft.slip_number)}</p>
    </div>
    <button class="btn btn-ghost btn-icon" data-action="close-dialog" aria-label="Close clarification dialog">${icon('close')}</button>
  </div>
  <form id="queue-action-form">
    <p class="setup-intro">${esc(guidance[draft.action])}</p>
    ${draft.action === 'adjudicate' ? `
      <label for="queue-question">Known question number</label>
      <input id="queue-question" type="number" inputmode="numeric" min="1" max="${state.settings.question_count}" required value="${esc(draft.question)}">` : ''}
    <label for="queue-reason" class="section-gap">${draft.action === 'resolve' ? 'Resolution' : 'Reason'}</label>
    <textarea id="queue-reason" maxlength="500" rows="4" required aria-describedby="queue-action-error">${esc(draft.reason)}</textarea>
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
  if (action === 'queue-filter') {
    queueFilter = button.dataset.status;
    document.querySelectorAll('#queue-filter button').forEach(filter => {
      const selected = filter.dataset.status === queueFilter;
      filter.classList.toggle('btn-primary', selected);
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
    if($('#intake-readback'))$('#intake-readback').innerHTML=`<div class="notice section-gap"><div><strong>Team ${result.item.team_id} · Slip ${result.item.slip_number}</strong><p>${esc(result.item.team_name)} · ${esc(queueStatus(result.item.status))}</p></div></div>`;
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
  const initial=new URLSearchParams(location.search).get('team_id');
  feedbackTeam=initial&&/^\d+$/.test(initial)?initial:'';
  pageMeta('Team results','Look up your team number to check scores and paper slip progress.');
  app.innerHTML=`<div class="public-page">
    ${publicHeader([['/register','Register a team'],['/scoreboard','Scoreboard']])}
    <main class="team-results-page" id="main" tabindex="-1">
      ${heading('Team results','Use the number printed on your paper slips.')}
      <form id="team-results-form" class="team-results-lookup">
        <div><label for="team-results-number">Team number</label>
          <input id="team-results-number" type="number" inputmode="numeric" min="1" max="1000000" value="${esc(feedbackTeam)}" required></div>
        <button class="btn btn-primary" type="submit">Show results</button>
      </form>
      <div id="team-results-status" role="status" class="notice section-gap">Connecting to the host…</div>
      <div id="team-results-content" class="section-gap"></div>
      <p class="field-help">Give your paper slips to the grading desk. Ask the organizer about corrections.</p>
    </main>${siteFooter()}
  </div>`;
  refreshTeamResults();
}

function renderFeedback() {
  const data=feedbackData;
  if(!data||!$('#team-results-content'))return;
  const status=$('#team-results-status');
  status.className=`notice section-gap${!feedbackConnected?' feedback-offline':data.frozen?' feedback-frozen':''}`;
  const message=!feedbackConnected?`Offline · showing the last received ${data.frozen?'frozen ':''}results. Last connected ${time(feedbackLastConnected)}.`:data.frozen?'Results frozen. Processing details and scores are held together while grading continues.':'Live results · updates every 2 seconds.';
  if (status.textContent !== message) status.textContent = message;
  if(!feedbackTeam){$('#team-results-content').replaceChildren();return;}
  const team=data.teams.find(t=>t.team_id===Number(feedbackTeam));
  if(!team){
    const content=$('#team-results-content');
    if (!content.querySelector('[role="alert"]')) content.innerHTML='<p class="error-box" role="alert">Team not found. Check the number on your slip and try again.</p>';
    return;
  }
  const processing=team.processing;
  const available=processing&&processing.received_count!==null&&processing.received_count!==undefined;
  const html=`<section class="panel"><div class="panel-head"><h2>${esc(team.team_name)} <small>Team ${team.team_id}</small></h2><strong class="rank-result">Rank ${team.rank}</strong></div><div class="panel-body"><div class="feedback-score"><span>Score <strong>${esc(num(team.score))}</strong></span><span>${team.good_count}/${data.settings.question_count} good answers</span><span>${team.slips_used}/${data.settings.slip_limit} graded slips</span></div>${available?`<div class="feedback-processing">${[['received_count','Checked in'],['waiting_count','Waiting'],['claimed_count','At a grading desk'],['review_count','Needs clarification'],['graded_count','Graded']].map(([key,label])=>`<div><strong>${num(processing[key]??0)}</strong><span>${label}</span></div>`).join('')}</div><p class="field-help">Checked-in paper and graded answers are different counts. Paper entered directly can be graded without a recorded check-in.</p>`:'<div class="notice section-gap">Processing details are unavailable for this frozen snapshot. Current queue details remain hidden.</div>'}</div></section><section class="panel section-gap"><div class="panel-head"><h3>Question results</h3><span class="muted">Lower penalties are better</span></div><div class="panel-body feedback-questions">${(team.question_results||[]).map(q=>`<div class="feedback-question ${q.status==='good'?'good':q.status==='miss'?'miss':''}"><strong>Q${q.question}</strong><span>${q.status==='good'?`Good · penalty ${esc(num(q.ratio))}`:q.status==='miss'?'Miss':'No graded slip'}</span></div>`).join('')}</div></section><section class="panel section-gap"><div class="panel-head"><h3>Paper at the desk</h3></div><div class="panel-body">${Array.isArray(team.slips)?team.slips.length?`<div class="feedback-slips">${team.slips.map(s=>`<div><strong>Slip ${s.slip_number}</strong>${queueBadge(s.status)}${s.question?`<small>Question ${s.question}</small>`:''}</div>`).join('')}</div>`:'<p class="muted">No paper has been recorded for this team yet.</p>':'<p class="muted">Slip details are unavailable in this frozen snapshot.</p>'}</div></section>`;
  const content = $('#team-results-content');
  if (content.innerHTML !== html) content.innerHTML = html;
}

async function refreshTeamResults() {
  const request=++feedbackRequest,selection=feedbackTeam;
  try {
    const data=await api('/api/team-results'+(selection?`?team_id=${encodeURIComponent(selection)}`:''));
    if(request!==feedbackRequest||selection!==feedbackTeam)return;
    feedbackData=data;feedbackConnected=true;feedbackLastConnected=new Date().toISOString();renderFeedback();
  }catch(error){
    if(request!==feedbackRequest||selection!==feedbackTeam)return;
    feedbackConnected=false;
    if(error.status===404||!feedbackData?.teams.some(t=>t.team_id===Number(selection))){$('#team-results-content').innerHTML=`<div class="error-box" role="alert">${esc(error.message)}</div>`;$('#team-results-status').textContent=error.status===404?'Check the team number and try again.':'Could not connect. Retrying automatically.';}
    else renderFeedback();
  }
}

function submitTeamResults() {
  feedbackTeam=$('#team-results-number').value.trim();
  history.replaceState(null,'',`/team-results?team_id=${encodeURIComponent(feedbackTeam)}`);
  $('#team-results-content').innerHTML='<div class="empty muted">Loading team results…</div>';
  refreshTeamResults();
}
