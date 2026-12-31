# Estimathon Grader

Run a paper-slip Estimathon from one computer. Graders enter intervals from their browsers while the host saves the contest in SQLite and updates the projector. A local event can run without internet access once the Python dependencies are installed.

[Start locally](#start-the-app) · [Rehearse](#try-a-complete-practice-event) · [Register teams](#register-teams) · [Print slips](#print-paper-slips) · [Recover a contest](#back-up-and-recover) · [Host online](DEPLOYMENT.md)

## Event pages

| Open this path on your host | Who uses it |
| --- | --- |
| `/` | Staff sign in here. Drag either end of the sample interval or type both estimates to see the grade. Practice here leaves the contest unchanged. |
| `/register` | One person per team enters a name to receive a team number while sign-up is open. |
| `/scoreboard` | The projector shows question results, the round clock and final rankings. |
| `/team-results` | Teams look up their scores and the status of submitted slips. |
| `/privacy` and `/terms` | Participants can read the privacy policy and terms of use before registering. |

Only staff need a code. Team names and scores appear on public screens, so ask participants to choose names they are comfortable sharing.

For a hosted event, follow the [deployment guide](DEPLOYMENT.md). Keep the contest database, staff codes, backups and private workbooks outside the public repository.

The [page-by-page audit](SITE-AUDIT.md) explains the design and the browser checks. The offline API console lives at `/docs` and the reference at `/redoc`. Console actions use the current contest. Reinstall the requirements when upgrading an older local checkout to get the bundled documentation assets.

## Start the app

Install Python 3.11 or later. For a first run on Windows, open PowerShell in this folder and use the following commands.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python run.py --host 127.0.0.1
```

Open [the local grading desk](http://localhost:8000/) on the host computer. Enter your name and the **Admin code** printed in the terminal to sign in as organizer. Share only the separate **Grader code** with grading staff. Codes and sessions persist with the database. Keep the terminal open and the host awake during the event.

On macOS or Linux, substitute `.venv/bin/python` for `.\.venv\Scripts\python`. The example above limits access to this computer. To [connect other graders](#connect-the-other-graders) on a trusted event network, stop the server with Ctrl+C, then run `python run.py` or double-click **Start Grader.cmd** on Windows.

## Try a complete practice event

Open **Setup** in an empty contest and choose **Load practice contest**. This gives you 60 fictional teams, 13 synthetic answers and sample grades. To keep your rehearsal separate, start a practice database with `python run.py --host 127.0.0.1 --db data/practice.db --demo`. The demo loads only into an empty contest.

For a rehearsal with no existing grades, import [the sample workbook](samples/demo-contest.xlsx) into a fresh contest. It contains 60 teams and answers of 100, 200, …, 1,300. Regenerate it with `python samples/generate_demo.py`. The 56-team sign-up limit applies to registration, so both 60-team practice rosters start with registration full.

Imports can replace teams and answers before grading or paper intake begins. Back up any setup you need to preserve. After entries or queue history exist, export and back up the contest before using **Reset contest** to start over.

## Enter slips quickly

Use **Find a team by name or number** to fill in the team number. Picking the same team preserves your entry. Changing teams asks before discarding a partial slip. In the full workspace, enable **Sound on save** for a short confirmation when the desk receives a successful save. Sound starts off at each sign-in.

Search the log or queue for `Team 1`, `Slip 4` or `Q7` to match those numbers exactly. A plain integer means a team number. Filter the log by counting slips, superseded slips, misses, corrections or the slips you graded in this session. In **Audit grid**, choose a question to compare the counted intervals across teams.

Use the links in **Contest setup** or the **Jump to** selector on a phone to reach the clock, invitations, rules or paper tools. Unsaved rule edits stay in this tab while switching views and clear on reload, sign-out or a contest change.

Graders start in **Entry only** mode with the entry form, last saved grade, errors, connection status and undo together. Choose **Workspace** for the queue, submission log and other tools. Organizers start in the workspace and can also choose **Entry only**.

Choose **One line** for keyboard entry or **Separate fields** for Team, Slip, Question, Minimum and Maximum. Press Tab to move between fields and Enter to grade. Both modes use the same validation, duplicate checks and retry mechanism.

Drafts survive a mode switch and a page refresh. When a partial draft moves to One line, `?` marks each missing field. Complete those positions before saving. In receive-order mode, leave Slip blank to let the app assign a number.

With numbered slips enabled, print the team number and slip numbers 1–18 on each team's papers. Ask teams to submit them in ascending order. Graders can type them in any order. For example, enter the following line.

```text
12 9 7 300 5k
```

This means **team 12 · slip 9 · question 7 · interval [300, 5,000]**. Press Enter to save. The readback shows the team, interval, good/missed result, ratio, and slips used. The entry field stays ready for the next slip. Press **F2** to undo your last unchanged entry.

Keep an ungraded pile and a processed pile. Move each paper only after checking the saved readback. Graders can type directly from a shared pile without a scanner or a separate receipt or claim step.

Use positive decimals or shorthand such as `1,500`, `5k`, `2m`, `3b`, `3.5T` or `3e9`. The suffix `T` or `t` means one trillion. Values must fall between `1e-100` and `1e100`. The app rejects zero, negative or nonfinite values, unknown teams, invalid questions and reversed bounds.

Individual minimum, maximum, correction and answer-key fields accept a space before the unit, as in `3.5 B`, `1.2 M`, `2.5 k` or `3.5 T`. Switching to One line removes the spaces because each space separates fields there. Spaces inside a number such as `3 5` are invalid. The app stores the exact decimal values.

For unnumbered paper, disable numbered slips in Setup and enter four fields.

```text
12 7 300 5k
```

The server assigns numbers as entries arrive. Use this mode only when entry order matches submission order. For multiple graders, numbered slips make the order unambiguous. The paper queue requires numbered slips.

## Print paper slips

In **Setup → Paper slips**, choose one team or all teams, then **Save PDFs**. You get a one-page trial and a complete set. If your browser downloads only one, choose **Save trial sheet** or **Save full set**. Each slip shows the Estimathon and Apex Fund logos, team and slip numbers, and spaces for the question, minimum and maximum. Team names are omitted. Scanner QR codes are optional and off by default.

Each A4 page has eight positions in two columns and four rows, with no outer layout margins or gaps. At 18 slips per team, teams 1–8 keep the same positions on pages 1–18. Page 1 contains everyone's first slip, page 2 their second and so on. The next 18 pages contain the next eight teams. Cut each aligned stack along the shared lines to produce eight bundles.

For 56 teams, seven stacks of 18 pages yield 1,008 slips on 126 sheets. The stack length follows the configured slip limit. Unused positions in a partial group stay blank. A single-team print uses one position per page.

Test and discard the trial page. Print the full set **single-sided on A4 at 100% or actual size**, with automatic scaling off. Keep each page group together in print order. A printer may leave a narrow unprinted edge. The writing areas and logos sit inside the cut lines.

The PDF embeds logos and fonts for offline use. Contest titles support Latin, Greek and Cyrillic characters. The app reports unsupported characters before printing. A single download is limited to 3,000 slips. Select individual teams for larger events.

## Unclear papers and an optional shared queue

Use **Needs clarification** when a paper's team and slip number are known but its answer needs the organizer's attention. Enter the team, slip number, and a short note. Receipt and clarification status save together, so an unclear interval does not hold up the next ordinary paper. Keep that paper in a separate clarification pile. If its identity itself is unreadable, have the organizer identify the physical paper before assigning it to a team.

For a busy collection desk, a runner can optionally record team/slip numbers in **Paper queue** as papers arrive. A grader chooses **Take next waiting slip**. The app fills in team and slip, leaving question and bounds to type. Keep physical papers in the same receipt order. A claim belongs to that exact sign-in, and another grader cannot finish it accidentally. Finish or release it before changing papers. Claims persist after a restart. The organizer can explicitly take over a stranded claim with a reason.

The queue distinguishes **waiting**, **being graded**, **needs clarification**, **graded**, and **void**. Received and pending counts are separate from the number of graded submissions. Receipt time is recorded only when paper is actually checked in. Direct entries and older records have no invented receipt timestamp.

The organizer can resolve a clarification and return it to waiting, or explicitly **count an invalid paper as a miss** when its question is known. This retains the real submission, consumes its slip, and can replace an older correct answer. Unknown-question paper stays unresolved. **Void** is for a clerical cancellation, with a recorded reason. It can remove a linked grade and release the numbered identity. Do not void a legitimate wrong answer to improve a team's score.

Deleting or undoing a grade from checked-in paper returns that paper to clarification. Deleting or undoing an ordinary direct entry frees its identity for retyping. Correct question/bounds through the submission log. A linked record's team/slip identity cannot be silently changed. Cancel the clerical mistake and enter the right paper identity explicitly.

Optional scanner controls are hidden initially, and **Include optional scanner QR codes** is unchecked when printing. Codes only identify the current contest, team, and slip. Scanning never saves an answer. The normal manual path works without the codes, scanner hardware, cameras, or an internet connection.

## Scoring and corrections

For each team and question, the **highest active slip number** counts, regardless of entry order. A later incorrect interval replaces an earlier correct one. Every active grade counts toward the team's total limit, including resubmissions and explicit invalid-paper misses. Deleting or undoing an erroneous grade restores the previous counting answer when applicable. Checked-in paper remains reserved for clarification as described above. The database retains an audit record.

An interval is good when `min ≤ true answer ≤ max`. The score uses the following default settings.

```text
(10 + sum(floor(max / min) for each good counting interval))
    × 2 ** (13 - number of good counting intervals)
```

Lower scores rank first. Equal scores share rank. Question count, submission limit, base score, and missed-question multiplier are configurable. Interval calculations use exact decimal arithmetic, including flooring at decimal boundaries. The default scoring follows the [official Estimathon rules](https://estimathon.com/how-to-play).

The legacy scoring option uses `ceil(max/min) - 1`. For example, `[5, 50]` contributes 10 under the standard rule and 9 under the legacy rule. Choose the rule printed on your event handout. Changing it recalculates the contest.

The same team/question/interval entered again triggers a duplicate warning. Explicitly confirm only if it really is another paper slip. A team/slip number cannot be used twice. The log supports corrections and deletion. Graders can change their own entries, and organizers can change any entry. Version checks prevent an older edit from silently replacing a newer correction. Undo refuses an entry that has already been edited.

## Register teams

In **Setup → Add a team**, enter only the team name and click **Add team**. The app assigns the next available number from 1–56 and shows it beside the saved name. Give the team the slips bearing that number. The registered-team list stays visible below the form. Existing numbers stay fixed, and safe retries cannot add the same registration twice.

To allow self-registration, open registration in Setup and share the `/register` link or QR code with one person from each team. The confirmation page shows the assigned number. Duplicate names are rejected, retries recover the same number and both sign-up methods share the 56-team limit. Close sign-up once everyone has joined. Resetting or importing a different contest closes registration automatically.

On the public projector, choose **Add teams** to display the sign-up QR code or **Hide QR** to clear it. This changes only that screen. Reloading hides the code again. Closing registration or reaching capacity hides the QR code while scores stay visible.

Use **Setup → Answer key** to enter or correct the real answers without replacing any teams. New teams can be added during grading while space remains. Printed slips continue to show numbers only.

## Enter answers and start the contest

Before saving the first key, set the question count in **Contest rules**. Then fill every **Answer key** field with the correct positive value and choose **Save answer key**. Shorthand such as `5k`, `1.2m`, `3.5 T`, and `3e9` is accepted. The key stays private to staff. The public sign-up page never exposes it. Grading becomes available when the key and at least one team are saved.

Use **Start contest & round clock** in Setup to set the duration and start, pause, or end the clock. These controls are also available on the organizer scoreboard. Grading remains available after the clock ends.

Corrections to a saved key retain team numbers and submitted intervals, recalculate live scores, and record the before/after key in the change history. A backup is saved before the change. An older editor cannot overwrite a newer key. Frozen public results stay frozen until released. For a later event, export and back up the completed contest, then use **Reset contest** and enter the new teams and answers. Staff access is retained. Registration starts closed.

## Import the real contest

Download the Excel template in Setup and fill in the following sheets.

| Sheet | Columns or settings |
| --- | --- |
| Teams | `Team Number`, `Team Name` |
| Answers | `Question`, `Answer`, optional `Text` |
| Settings | `Key`, `Value` |

Supported setting keys are `contest_name`, `question_count`, `slip_limit`, `base_score`, `miss_multiplier`, `numbered_slips`, and `ratio_rule` (`floor` or `ceil_minus_one`). Question numbers must cover the configured contest. Use unique positive team numbers and a positive numeric answer for each question. Convert formulas to values when Excel has not saved their calculated results.

Imports validate the complete workbook before changing anything. A bad row does not partially replace the current contest. Once slips or queue history exist, export and reset before replacing the roster or answer key. Numbering mode cannot change while queue history exists, and the slip limit cannot be reduced below a reserved paper number. Existing custom spreadsheets may need their columns copied into the template. Arbitrary scoring formulas are not executed.

## Connect the other graders

1. Put the host and grader laptops on the same trusted Wi-Fi network.
2. Start the host with `python run.py` to listen on the local network, then open Setup's connection details.
3. Share a listed network URL or its QR code, plus the grader code, with your graders.
4. If Windows asks about the app's network access, allow it on your private event network. The host must accept inbound connections on the selected port, normally 8000.
5. Disable sleep on the host for the event. Some guest Wi-Fi networks isolate devices. Use a private router or hotspot that permits devices to communicate.

Graders need only a browser. Entries go to one SQLite database on the host. If a reply is lost, the browser retains the unconfirmed change through refreshes and offers **Retry safely**. Reusing the original request identity prevents duplicate saves, edits, deletions, undos, receipts, claims and clarifications.

Keep the paper and the recovery notice until the app confirms the result. Enable browser storage and use one active grading tab per grader. Drafts require a connection to submit. Keep this HTTP server on a trusted network. For internet access, use the [hosted configuration](DEPLOYMENT.md).

## Projector, audit, and exports

Open `/scoreboard` on the projector. It does not require a staff code and does not expose the answer key. It refreshes about every two seconds. **Freeze board** preserves the currently displayed public standings while grading continues privately. Unfreeze reveals current standings.

The projector starts with a **question-by-question round view**, in live rank order, with first place first. Read down the left panel, then down the right. Tied scores keep the same rank. Columns read **Rank → Team number/name → Q1–Q13 → Total → Slips graded**, with counts such as **7/18** and the shared clock above. A green number gives the penalty for a correct interval. **X** marks a miss and a dash means no result has been graded. The board keeps answers, submitted bounds and waiting-paper counts private. Only completed grades count toward the public total.

Sign in as an organizer and open **Setup → Start contest & round clock** (also available on Scoreboard). Set the round length, then choose **Start contest**. Pause/resume controls use a shared server clock that survives a restart. Setting the clock prepares a new countdown. It does not start it. At zero, the display says that time has been called and grading continues. Staff can finish entering papers already handed in.

Choose **Show final rankings** to reveal the latest results and switch every projector to the simpler final view. This also unfreezes any held public scores. The final view shows rank, team number/name, and total score, with equal scores sharing a rank. **Back to question grid** restores question feedback. Set the clock again when preparing a new timed round. Changing presentation never clears teams or grades.

On Full HD and 4K projectors, the ordinary 60-team, 13-question round fits in two fixed panels. Smaller screens or larger events provide manual team/question pages with no automatic rotation. On Full HD and 4K, ordinary final rankings show all sixty teams in side-by-side lists. Smaller screens and exceptionally long exact totals use manual pages. Use the full-screen button or press **F** to fill the projector.

The staff **Scoreboard** retains its detailed grid and paging controls. Its remaining-slip count is based on recorded entries, excluding papers still waiting at the grading desk. A disconnected projector retains the last received scores and holds the last synchronized countdown with an explicit offline warning. Reconnection restores the server's current time. Frozen standings remain identified as frozen too.

Open **`/team-results`** on a separate event laptop for team feedback. It shows a team's per-question outcomes and paper-processing status, without the answer key, submitted bounds, staff details, or clarification notes. Teams do not need personal phones. Freeze preserves this entire public feedback snapshot along with the projector standings. Private grading and queue activity continue. An old frozen event without a saved processing snapshot shows processing as unavailable instead of leaking current private activity.

Public total scores show every digit, including totals above 10 million. Very long totals wrap across lines. Manual pages keep them readable. Exceptionally large individual question penalties may still use **≈**, with their exact value in the tooltip. Exact server scores determine ranks. Check the projector from the farthest seat before the event, since room size and lighting affect legibility.

The **Audit** grid shows which interval counts for each team and question. The organizer's Excel export includes standings, all slips (including deleted entries and invalid-paper reasons), the Intake sheet, audit information, the answer key, settings, and change history. Claim credentials are excluded from the Intake sheet. Keep exports private until you intend to release answers. Export before resetting the contest.

The SQLite file contains the live event, staff access details, and change history. Do not commit it to GitHub. For a file-level backup, stop the host before copying the database, or use SQLite's online backup facility. Copying only the main file while WAL writes are active can omit recent data. Restart with the same database to recover the event after a laptop restart. Use `python run.py --db path/to/event.db` to select a separate event database. `--host` and `--port` change the listening address and port. The default serves the local network on port 8000.

### Back up and recover

Choose **Back up database** in Setup to download a consistent SQLite snapshot while graders continue working. It includes the full contest and staff sessions. Store it privately. Before a reset or setup replacement, the host also saves a snapshot to the `backups` directory beside the active database. The app blocks the operation if the snapshot fails.

Restore a private snapshot to a new database file. For example, save your backup as `data/estimathon-private-backup.db` and run the following command.

```powershell
python run.py --host 127.0.0.1 --restore "data/estimathon-private-backup.db" --db "data/recovered.db" --port 8001
```

Restore checks database integrity and refuses to overwrite an existing file. The original backup is preserved. The recovered event retains its staff codes and records. Excel exports include Teams, Answers, and Settings for reusing a setup, but importing an export does **not** replay its submission history. Use the database backup for full recovery.

Stale tabs from a reset or replaced contest cannot submit their pending changes into the new contest. Review and clear the old recovery notice before working on the new event.

## Tests

```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m pytest tests/test_event_rehearsal.py -s
```

For the browser rehearsal, run `.\.venv\Scripts\python scripts/browser_check.py`. It uses an installed Chrome on Windows or Playwright Chromium elsewhere. Install Chromium with `.venv/bin/python -m playwright install chromium` on macOS or Linux. The rehearsal uses a disposable database.

Run `python scripts/paper_workflow_check.py` in the active development environment to rehearse manual intake and grading. To test concurrent receipts, claims, grades and abrupt restart recovery, run `python scripts/queue_stress_check.py --teams 60 --graders 4`. The QR decoder in the development environment verifies printed codes without scanner hardware.

The heavier real-HTTP test is `python scripts/extreme_check.py --teams 240 --graders 8`. It creates a separate test server, uses eight grader sessions and four viewers, validates scores against an independent model, kills that test server abruptly, and checks recovery plus safe retry. Results are written below `test-results/`. For a 60-team paced run, use `--teams 60 --graders 4 --pace-ms 100`.

The suite checks exact scoring, input validation, out-of-order numbered slips, resubmissions, simultaneous graders, duplicate protection, permissions, optimistic edits, undo, atomic Excel import, exports, freeze behavior, and restart persistence. The rehearsal submits **1,080 slips for 60 teams from four simultaneous workers** and reports median and p95 response time. Timing is measured rather than enforced as a machine-dependent CI threshold. A real rehearsal should also include your Wi-Fi, host laptop, printers, and graders.

[GitHub Actions](.github/workflows/tests.yml) runs the Python suite on 3.11 and 3.13 and the browser rehearsals on 3.13. [WORKFLOW.md](WORKFLOW.md) describes the paper queue, retries and team feedback contracts. The included Noto Sans fonts are distributed under the [SIL Open Font License](app/static/fonts/OFL.txt).
