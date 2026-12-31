# Paper workflow implementation contract

This extends the current local grader. The projector shows question results in rank order during the round and a simpler final-ranking view on reveal. Paper queue and barcodes require numbered-slip mode; direct receive-order entry remains supported separately. All mutating calls retain durable idempotency, contest-generation checks, transactions, and version checks.

**User constraint: no scanner is required.** Manual keyboard entry and ordinary printed slips are the default. Scanner controls are optional and hidden until requested; printed barcodes are opt-in and off by default. Direct five-field entry must not require a separate receipt/claim step. A runner can optionally record intake manually using team/slip numbers.

## Team registration

Organizers register a team in **Contest setup → Add a team** with only its name. `POST /api/teams` accepts `{name}`, requires the current contest and an idempotency key, and returns `{team: {id, name}}`. In one write transaction it assigns the lowest unused number in 1–56, enforces a 56-team manual-registration limit, and records an audit event. Names are trimmed, strict strings of 1–100 characters; control characters are rejected. Existing team numbers and contest data are preserved. Replaying a successful request returns the original team, including when the roster is now full. Separate registrations may share a name.

The form preserves pending recovery and drafts, refreshes the roster and paper selector without replacing other setup fields, and preserves active grader input during ordinary roster growth. Workbook imports still replace the roster, as stated beside the import control; load the answer-key workbook before registrations or retain those registrations in its Teams sheet.

## Public registration and reusable answer keys

`/register` is a separate, unauthenticated name-only page. `GET /api/registration` exposes only contest identity/title, registration availability/version, and capacity/count. `POST /api/registration` requires a current contest header and durable request key; it atomically allocates a number from 1–56 shared with admin registration. Normalized duplicate names are rejected. Successful replies replay after closure, capacity, or restart; old-contest requests never create teams in a new contest. Public requests cannot access the answer-key or staff APIs.

Organizers use `POST /api/registration/settings` with `{open, version}` through the normal session/contest/idempotency checks. Availability is stored separately from scoring settings, scoped to the contest UUID, and defaults closed after import/reset. The public page preserves receipts and uncertain requests in browser storage; retry keeps the original key.

`GET /api/answers` is organizer-only and returns the key, configured question count, contest ID, and content hash. `PUT /api/answers` accepts `{answers: [{number, answer}], version}` with one valid positive answer for every configured question. It requires organizer access, exact contest and request keys, and a matching content version. Backup and audit precede commit; team IDs, interval records, question text, and frozen public snapshots are retained. Scores are derived from the corrected key. A cached success is followed by a fresh read so another organizer’s newer key remains visible. Registration/rules/key drafts survive unrelated polling.

## Queue and grading

Graders can use a focused entry screen with either one line or separate fields. Both submit the existing `line` payload through the same durable save path. Separate fields retain a named draft map, its originating settings, contest, and session so blank positions cannot shift or be reinterpreted after refresh. Explicit `?` placeholders preserve those positions when converting an unfinished form to one line. A new draft must not be cleared when an older save finishes. In receive-order mode an empty optional Slip creates four tokens; an explicit Slip creates five. Focused entry retains pending recovery, active paper identity, errors, connection state, and saved readback.

`GET /api/queue` returns `{items, counts, own_claim, contest_id, revision}`. Items contain `id, team_id, team_name, slip_number, status, source, received_at, received_by, claimed_by, can_grade, can_release, version, reason, graded_slip_id`. Claim session tokens are private. Statuses: `waiting`, `claimed`, `review`, `graded`, `void`. Sources: `intake`, `direct`, `legacy`. Real paper receipt time is nullable for direct/legacy records; do not invent a receipt time from grading time.

- `POST /api/intake`: `{code}` OR `{team_id, slip_number}`, with optional `reason`. Returns `{item}`. New items with a reason go directly to review atomically; otherwise they wait. Repeated physical identity returns the existing item, including when already claimed or graded; a new reason must not silently modify another claim or completed record.
- `POST /api/queue/claim-next`: `{}` → `{item|null}`. FIFO. At most one claimed item per exact staff session; return its existing claim instead of claiming a second. Claims persist across restart and do not expire automatically.
- `POST /api/queue/{id}/claim`: `{version}`. Waiting item → claimed by caller.
- `.../release`: `{version}`. Owner or organizer releases a claim to waiting.
- `.../review`: `{version, reason}`. Owner or organizer sends paper to clarification and clears the claim.
- `.../resolve`: `{version, reason}`. Organizer resolves review → waiting; retain the issue and resolution in history.
- `.../takeover`: `{version, reason}`. Organizer explicitly takes another session's claim. Its previous version can no longer save.
- `.../void`: `{version, reason}`. Organizer records a clerical cancellation, freeing the identity. If linked to an active scored slip, soft-delete it atomically. Preserve history.
- `.../adjudicate`: `{version, reason, question}`. Organizer explicitly counts an invalid paper as a miss for a KNOWN question. Store an explicit invalid reason and empty bounds, not fabricated values. It consumes one graded submission and replaces older answers by slip number. A claim held by another session requires takeover first. Unknown-question paper stays in review.

Extend `POST /api/slips` with optional `queue_id` AND `queue_version`; both must identify a current owned claim and match the line's team/slip. Inserting the scored slip and completing the queue item must commit together. A manual direct entry can complete waiting intake, but cannot bypass a claim or clarification. Without intake it creates a graded item with source `direct` and no paper receipt timestamp.

Keep `standings.slips_used` as the active GRADED count. Pending paper reserves its numbered identity: unique non-void team/slip and a slip number in `1..slip_limit` prevent exceeding the physical allowance. Display pending/received counts separately.

Linked scored-slip correction cannot silently change its team/slip identity; it may correct question/bounds and clear an invalid adjudication. Delete/undo of a grade from explicit intake returns paper to review. Delete/undo of a direct/legacy grade voids its automatically created queue item, preserving existing clerical undo/retype behavior. All changes remain audited.

Block workbook replacement if any queue history exists. Block changing numbering mode or reducing limits below existing reserved identities. Reset backs up first, then clears queue before its referenced slips/teams. Backfill existing active numbered-mode grades with source `legacy`; backup/restore includes queue, claims, adjudications, and retry records. Export adds an Intake sheet and adjudication data.

Organizers can choose **Reset contest** at the top of Contest setup. The confirmation shows the current team, answer, and grade counts. The submit button remains disabled until `RESET CONTEST` is entered exactly. The dialog sends `/api/reset` with the contest ID captured when it opened; a changed contest closes the old dialog. It blocks unresolved saves and duplicate submissions, and shows backup failures without clearing data. A successful reset clears the entire contest and returns the setup to an empty state for a new workbook. Staff access remains available.

## Barcode identification and printing

Use a QR barcode carrying a full contest UUID, team number, slip number, and checksum. This avoids tiny wide linear barcodes and truncated event identifiers. It requires a QR-capable scanner operating as a keyboard; manual entry is always available. It is an identifier, never a credential or URL.

Root-owned `app/paper_codes.py` exports:

- `make_code(contest_id, team_id, slip_number) -> str`
- `parse_code(code) -> {contest_id, team_id, slip_number}`; malformed input/checksum raises `ValueError`.
- `qr_data_uri(code) -> PNG data URI`

`POST /api/barcode/resolve {code}` is an authenticated READ operation. Validate current contest, numbered mode, team, and slip limit; return `{contest_id,team_id,team_name,slip_number}`. Scanner Enter only identifies the slip. It never saves an answer or consumes a submission.

`GET /api/paper-codes?team_id=N` remains available for one team's scanner manifest. **Save PDFs** fetches admin-only `GET /api/paper-slips-package?team_id=N&include_codes=false` with `X-Contest-ID`; omit `team_id` for all teams. The JSON response contains `contest_id` and two `files` with `kind`, `filename`, and `content_base64`: a one-page trial and the complete set, generated from the same guarded snapshot. The original `/api/paper-slips.pdf` endpoint still returns the full PDF. No print dialog or popup is used; individual download buttons recover a browser-blocked second download. Prepared files are invalidated on sign-out or changed sheet settings, and re-downloads check the current server state.

Every occupied slip embeds both official logos, team and slip numbers (no team names), open question/minimum/maximum writing lines, and short submission instructions. The selected minimal design gives both identifiers the same large type and baseline, with the slip-limit suffix secondary. Field labels are 8.5pt, writing depth is 32pt, and equal columns use 16pt gutters. The actual event title appears once in the header. Eight positions tile A4 in two columns and four rows, without outer margins or gutters. Sorted teams are grouped eight at a time; each team stays in one position while pages advance through all slip numbers, before the next team group begins. The trial repeats the first page geometry with a discard label. Unused positions in a partial group stay blank. Optional QR codes use the same contest/team/slip identifiers and remain off by default. Manual PDFs do not generate codes. The 3,000-slip cap and single-render limit bound resource use. Generation is read-only, rejects stale contests/sessions and changed sheet settings, and never records receipt or grading activity.

A 60-team practice roster can be reduced to teams 1–56 using organizer-only `POST /api/roster/trim-to-56`, with `X-Contest-ID` and exact body `{"confirm":"REMOVE TEAMS 57-60"}`. This narrowly scoped maintenance action accepts only the exact 1–60 roster or its already-trimmed 1–56 result. It backs up before deletion, rechecks organizer/session authority inside the write transaction, preserves surviving records and audit history, removes affected cached replies, and filters any frozen snapshots without revealing newer scores. It is intrinsically idempotent and does not restrict future workbook imports. The matching CLI requires an explicit database path and expected contest identifier.

## Team feedback station

Serve `/team-results` using the same local frontend. Public `GET /api/team-results` (optional `team_id`) returns `{frozen,updated_at,settings,teams}`. Settings use the existing public allowlist. Each team contains only `team_id,team_name,rank,score,good_count,slips_used,question_results,processing,slips`.

`processing` contains `received_count,waiting_count,claimed_count,review_count,graded_count`; `slips` contains only `{slip_number,status,question}`. No bounds, answers, notes, staff names, session identifiers, or access codes. Void clerical records are omitted. Distinguish receipt from grading. An unknown team is not a request for a private API.

Freeze captures the ENTIRE public feedback response into a separate snapshot in the same transaction as the existing scoreboard snapshot. Never fetch live queue details while frozen. Old frozen databases lacking this snapshot may expose the old scoreboard's safe team/question values with processing marked unavailable; they must not reveal current data. Missing frozen-board data fails closed.

## Verification

Tests must cover cross-table rollback, concurrent receive/claim/grade, exact-session ownership, stale versions and contests, idempotent retry after response loss/restart, explicit adjudication, delete/undo reconciliation, void/resubmit, import/reset/settings boundaries, Unicode and malformed barcode input, independent barcode decoding, complete frozen privacy, migration and backup recovery, and browser refresh/navigation while work is pending. Server timing is not a claim about human paper throughput or physical scanner/printer performance.
