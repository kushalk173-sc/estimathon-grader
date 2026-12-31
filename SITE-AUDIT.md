# Estimathon design and interaction audit

This review starts with [the first public version](https://github.com/kushalk173-sc/estimathon-grader/tree/9b2e2a3). Its [original audit](https://github.com/kushalk173-sc/estimathon-grader/blob/9b2e2a3/SITE-AUDIT.md) covers the earlier redesign. The findings below describe what was still visible or reproducible at that commit. All file references are relative to `app/static` unless indicated otherwise.

## What still needed work

In a disposable contest, choosing Team 52 replaced an unfinished Team 51 slip. A laptop could display a registration QR pointing to itself. A closed 60-team practice contest invited its organizer to open registration despite the 56-place limit. At 320 pixels, we measured 4 pixels of name space alongside a long team number and a 7,129-pixel setup page. The sign-in page still divided the room into two flat blocks. The first review missed the two developer interfaces.

### 30 visual and content checks

| # | Check | Baseline and location |
|---|---|---|
| 1 | Purple and blue gradients | Clear. The public and staff palettes in common.css use flat ink colors. |
| 2 | Three marketing cards | Clear. The desk statistics in app.js are live counts. |
| 3 | Testimonials | Clear across public pages. |
| 4 | Sparkle icons | Clear in the app.js icon set. |
| 5 | Reversal slogans | Clear in sign-in and registration copy. |
| 6 | Gradient titles | Clear in styles.css and register.css. |
| 7 | Excessive glass | Clear. Only dialogs need separation from the task behind them. |
| 8 | Decorative terminals | Clear. The one-line slip entry accepts real grades. |
| 9 | Buzzwords | Clear in public copy. Setup and results still repeated explanatory text. |
| 10 | Unmodified component defaults | No shadcn. The developer pages at /docs and /redoc did use unmodified framework layouts and remote assets. |
| 11 | Light orbs | Clear in the page backgrounds. |
| 12 | Emoji headings | Clear across all views. |
| 13 | Badges above headings | Clear. Remaining labels in the log explain saved outcomes. |
| 14 | Repeated em dashes | Clear in prose. A dash in the projector grid is a key for an ungraded question. |
| 15 | Repeated library icons | Clear. The staff menu uses text and functional symbols. |
| 16 | Empty tile layouts | Found in the audit view. A mostly blank team still received a large tile for every possible question. |
| 17 | Generic price tiers | No pricing or checkout. |
| 18 | Scroll fades | Clear in all three original page stylesheets. |
| 19 | Cursor effects | Clear in app.js, workflow.js and register.js. |
| 20 | Dark display contrast | The projector uses light text and a dark ground. Small text and cut-off names still affected readability. |
| 21 | Inconsistent spacing | Found across registration, team lookup, busy mobile tables, setup and the separate information header. |
| 22 | Vague or misleading actions | Found in empty paper intake and full registration. Both offered actions that could not deliver the stated result. |
| 23 | No usable demo | The interactive practice interval works. The phone page had no direct route to the example below the form. |
| 24 | Unproven claims | Found in registration recovery and the full-capacity organizer confirmation. A stale or unavailable receipt needs an explicit warning. |
| 25 | Excess inputs | Clear. Team sign-up needs only a name. Staff sign-in needs a name and code. |
| 26 | Keyboard and focus | Found in team lookup, edit and clarification dialogs, the projector rows and setup. |
| 27 | Third-party embeds | Found in FastAPI’s /docs and /redoc. The default script and stylesheet URLs require internet access. |
| 28 | Placeholder contact information | Clear. The grading desk is the point of contact in /privacy and /terms. |
| 29 | Missing privacy policy | Already at /privacy with storage, public records and retention information. |
| 30 | Missing terms | Already at /terms with participation and staff responsibilities. |

### 20 functional checks

| # | Check | Baseline and correction |
|---|---|---|
| 1 | Horizontal scroll | Fixed a 640px round layout at 320px in the long-title and long-score case. Tables reflow and exceptionally tall rankings can scroll vertically. |
| 2 | Broken links | Fixed the loopback QR in setup and on the projector. Use the configured event origin, LAN address or an explicit local-only explanation. |
| 3 | Mobile navigation | Registration duplicated the menu and the information pages lacked it. public.js now supplies one disclosure, with keyboard dismissal. |
| 4 | Favicon | Event pages had one. The API views now use the same local mark. |
| 5 | Titles | The staff preview shared the public board title. It now has a distinct preview title. Team results name the selected team. |
| 6 | Descriptions | Retained public and staff descriptions. Added the missing developer page descriptions in app/pages.py. |
| 7 | Footer links | Public layouts now share Privacy and Terms. On a projector these links stay in the menu to preserve row height. |
| 8 | Error page | Preserved the HTTP 404 and recovery links. Added the shared navigation. Missing API resources still report JSON errors. |
| 9 | Copyright | Preserved the dynamic year with a server-rendered fallback on information pages. |
| 10 | Images | Kept the two compressed event marks. The wide desk is about 148 KiB and smaller screens use separate WebP crops. |
| 11 | Broken actions | Guarded draft replacement and full sign-up. Disabled empty claims. Corrected repeated lookup and unavailable clock states. |
| 12 | Success | Save feedback follows acknowledgment. Sign-up offers a direct route from the assigned number to results. |
| 13 | Errors | Name conflicts stay beside the field. Team-number syntax, missing teams and lost connections have distinct messages. |
| 14 | Placeholder text | Forms already used labels. Kept real examples outside the fields. |
| 15 | Unused navigation | The shared public menu leaves out the current destination. The staff selector only lists authorized views. |
| 16 | Mobile overflow | Fixed the tight team ID column, log rows, setup controls and dialogs. Tested 301-digit totals and long names. |
| 17 | Clickable logos | Both public marks return home. Staff return to grading and the projector keeps its separate return link. |
| 18 | Phone link | No public phone number is supplied. |
| 19 | Email link | No public email address is supplied. |
| 20 | Mobile layout | The queue filter moved from y=1294 to 551 in a 320px rehearsal. At 390×460 the results score moved from y=516 to 405. Setup now jumps directly to the selected heading. |

## How the fixes fit the contest

### 1. Function before layout

- The picker reads the ID, slip number and unsaved values before replacing an entry because even an unfinished slip can represent paper already handed in.
- Rules stay in memory across staff views, with a discard action and a check against the latest loaded settings, because operators switch to the clock and back while editing.
- Exact number matching distinguishes Team 1 from Team 11. Free text still finds team names and graders.
- The roster and registration controls explain the difference between an imported roster and available sign-up places. The 60-team rehearsal stays intact.
- Registration recovery distinguishes a pending request from a saved number. Closed or full events point to results unless someone is already typing.
- Team lookup requires a positive whole number before it polls for that team. Clearing a selection removes the previous score from a shared screen.
- The public registration link contains no staff code. Only the LAN launcher can supply a network address to a loopback client. A laptop with several network adapters may still need the organizer to open the correct Wi-Fi address.
- A real server response drives the clock’s ready state. Polls preserve focus, result rows and an unchanged clock.
- [FastAPI’s self-hosting guide](https://fastapi.tiangolo.com/how-to/custom-docs-ui-assets/) informed the local Swagger UI and ReDoc assets. The browser blocks ReDoc’s optional remote logo on the reference page, leaving its text attribution and documentation available offline.

### 2. Reading order, spacing and typography

- [Estimathon’s official play instructions](https://estimathon.com/how-to-play) informed the sequence of team, question and interval. The practice problem uses 10,080 minutes per week and a visible whole-number ratio. Custom scoring rules and stored contest records are unchanged.
- Sign-in starts with staff identity. The separate practice controls cannot write to a contest, and a small-screen jump reaches them directly.
- The registration receipt puts the assigned number first. A printed rule and perforated divider separate that identifier from the instructions a team needs when collecting slips.
- A team’s current rank and score precede question outcomes and processing details because a player is usually checking one result.
- On the projector, clock and totals have priority over secondary labels. Underlined IDs link to unabridged team results in a separate tab so the event display stays open.
- The grading desk keeps entry and saved bounds together for comparison with the paper. The quieter right column holds counts and the team lookup, which moves above recent slips on a phone.
- The queue pairs its waiting count with the claim action. Its guide and scanner stay within disclosure controls so manual intake is visible first.
- The log keeps intervals together on narrow screens, while the audit prints answered questions in rows and compresses empty ones into a single wrapping list per team.
- Setup offers a keyboard-operable section selector because a round clock should be reachable even when the answer key has 100 entries.
- Edit, clarification and reset dialogs retain the contest underneath a dimmed backdrop so a grader can return to the correct row. Confirmation and correction fields stay labeled.
- Privacy, terms and the missing-page view use a readable single column and ordinary links to support scanning and recovery even without scripts.
- A shared masthead and a right-aligned menu connect public pages. Staff see their role-specific workspace, and the projector reserves its screen height for results.
- Eight-pixel increments organize sections, columns and vertical rhythm. Four-pixel optical adjustments, 44px targets and proportional screen gutters keep labels and controls aligned.
- The working scale is 14, 16, 20 and 32px at default zoom. Georgia marks section titles, familiar sans-serif labels stay legible, and fixed-width figures align handwritten bounds transcribed from paper. The sign-in heading, receipt number and resizable projection are deliberate display-size exceptions.
- [The U.S. Web Design System table patterns](https://designsystem.digital.gov/components/table/) informed narrow rows with their labels preserved. [W3C reflow guidance](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html) informed the 320px tests.

### 3. Materials and visual direction

- The existing ink navy and warm paper anchored the palette before composition. Rust marks the answer position. Green and red verdicts always have words alongside color.
- [Design Reviewed’s Otl Aicher archive](https://designreviewed.com/designer/otl-aicher/) and [Munich ticket coding](https://www.olympic-museum.de/ticket/olympic-games-tickets-1972.php) suggested using rules and short number groups to distinguish information on an event slip.
- [Art of the Title’s interview about object-based credits](https://www.artofthetitle.com/title/napoleon-dynamite/) prompted the choice to introduce the work through familiar objects. The full-width desktop scene uses an original generated still life of graph paper, a cloth ledger, a wire clip and a pencil.
- Paper grain, irregular page edges, fabric texture and contact shadows provide depth. One high left window lights the desk. A fixed overhead camera keeps the form readable while the adjacent practice slip rests at the angle of the ledger.
- The phone composition uses two crops of the same surface to keep controls clear of the book spine. The text, marks, interactive interval, answer and verdict are separate DOM elements.
- Only a modal needs optical separation from the surface behind it. The translucent backdrop has a solid dimming fallback. No fog, bloom, animated reflections or repeated stock motifs compete with numbers.
- [Book of Shapes](https://bookofshapes.com/) was a reference for spacing and repetition. The physical graph ruling serves that purpose without adding a decorative pattern to every page.
- [Bencho](https://bencho.dev/), [BoardUI](https://www.boardui.com/) and [Transitions](https://transitions.dev/) were interaction references. A native input, disclosure or table covers each task without a runtime component service.

### 4. Motion and sound decisions

[W3C guidance on reduced motion](https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html) and [status messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html) informed the reduced-motion override and the decision to animate confirmed actions only. [Disclosure navigation](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/) informed menu expansion and Escape handling.

| # | Effect | Decision |
|---|---|---|
| 1 | Cursor tilt and glare | Omit. Moving the bounds while someone enters them would make alignment harder. |
| 2 | Staggered digits | Omit. A team number and an exact total need to appear as one value. |
| 3 | Blurred text swaps | Omit. A paused clock needs an immediately readable label. |
| 4 | Button confetti | Omit. A save may also record a missed answer. |
| 5 | Liquid plus | Omit. Intake actions name the task in words. |
| 6 | Animated icon handoff | Omit. Stable labels prevent confusion between starting and ending the round. |
| 7 | Check with adjacent lift | Use on receipts and a confirmed grade. A drawn check and small neighboring lift distinguish the new record. |
| 8 | Avatar spring | Omit. No player portraits are collected. |
| 9 | Card stack shake | Omit. The practice paper is an editable form. |
| 10 | Error shake | A single short displacement marks a failed sign-in or entry while keeping the actual message readable. |
| 11 | Dissolving input | Omit. Draft text stays intact through an uncertain save. |
| 12 | Skeleton cross-fade | Omit. A connection message explains why the clock or score is unavailable. |
| 13 | Staggered line reveal | Omit. Staff need every instruction at the moment they start. |
| 14 | Shimmer text | Omit. No decorative loading cycle competes with the clock. |
| 15 | Organic shimmer | Omit. A steady text label signals connection state. |
| 16 | Menu growth | Public and staff links open from the button edge and collapse on Escape. |
| 17 | Toast timing | The message enters in 180ms and leaves in 100ms. It moves clear of keyboard focus and does not catch pointer input. |
| 18 | Like particles | Omit. The app has no social reactions. |
| 19 | Learn-more arrow | No promotional link is needed. The desk arrow advances slightly to indicate entry. |
| 20 | Drawn checkboxes | Checks trace the two strokes as a paper option is selected. Forced-colors mode retains the system checkbox. |

The optional 120ms stamp sound uses filtered noise with a quieter return impact. It is off at sign-in, plays only after a confirmed grade and never replaces the written result. A user can enable it from the full grading workspace when comparing paper without looking up.

## How to verify

Use a disposable contest and the commands in [the browser workflow](.github/workflows/tests.yml). The new desk and registration rehearsals cover interrupted work, team search, sign-up capacity, lookup errors and mobile focus. Projector tests cover row stability, unusually long scores, QR failure and keyboard links. The site check covers the shared menu, public links, exact practice verdicts, reduced motion, the opt-in sound and both API views. Additional axe-core checks sampled rendered pages. Automated checks cannot establish full accessibility or replace a venue rehearsal.
