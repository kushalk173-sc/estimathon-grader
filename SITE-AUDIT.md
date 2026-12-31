# Estimathon design and interaction audit

## Findings

The [previous audit](https://github.com/kushalk173-sc/estimathon-grader/blob/6b24470/SITE-AUDIT.md) documents the original defects, including lost grading drafts, a QR code that pointed back to the laptop and registration prompts for a full contest. This review covers the design that followed those fixes.

A staged picture of a desk took up the most space on sign-in. Players could type bounds but had to infer why an interval missed. Similar boxes gave a waiting slip and a historical count equal weight. The log offered a long search through records when a grader often needed just their own work. On the projector, controls, status and standings competed for the same space.

[Nielsen Norman Group](https://www.nngroup.com/articles/ai-prototyping/) describes how familiar component defaults can make prototypes look alike. The [Design Creativity Bench preprint](https://arxiv.org/abs/2610.11539) studies repetition across briefs. Resemblance alone cannot establish who made a page. Following [Anthropic’s discussion of originality and working flows](https://www.anthropic.com/research/harness-design-long-running-apps), this review asks what a player or grader can actually do with the most prominent element.

The tables give the finding and current treatment for each check. File names refer to [app/static](app/static/) unless a path is shown.

### 30 visual and content checks

| # | Check | Finding and page evidence |
|---|---|---|
| 1 | Purple to blue gradients | Absent. The shared palette in common.css uses solid inks and paper. |
| 2 | Three feature cards | No marketing cards. The grading desk did repeat boxes for totals. It now lists each grader’s count alongside contest totals. |
| 3 | Fake testimonials | Absent from sign-in, registration and results. |
| 4 | Sparkles | Absent from the staff icons in app.js. |
| 5 | Reversal slogans | Absent. The sign-in and registration copy explains whose details to enter. |
| 6 | Gradient headings | Absent in styles.css, register.css and results.css. |
| 7 | Excess glass | Absent. A dimmed backdrop separates an open editing dialog from the underlying record. |
| 8 | Decorative terminal | Absent. The desk’s one-line entry submits a real slip. |
| 9 | Buzzwords | No promotional claims. Repeated instructions took space in the queue and log, so longer guidance now opens on request. |
| 10 | Untouched component defaults | No shadcn. Repeated panels made unrelated tasks look alike. Intake now pairs writing lines with a tally, while results use a ledger. |
| 11 | Glowing orbs | Absent from public and staff backgrounds. |
| 12 | Emoji headings | Absent across contest views. |
| 13 | Badges over titles | Absent. The scoreboard labels the connection and freeze state beside the clock. |
| 14 | Repeated em dashes | Absent from prose. The scoreboard key uses a dash for an ungraded question. |
| 15 | Repeated Lucide icons | Absent. Staff navigation names the destinations. |
| 16 | Empty tile grids | Previously fixed in Audit grid. Unanswered questions share a compact list instead of a tile per question. |
| 17 | Pricing tiers | No sales or checkout pages. |
| 18 | Scroll fades | Absent. Registration, results and legal text appear without a scroll trigger. |
| 19 | Cursor effects | Absent. On sign-in, the handles move only when a visitor adjusts the interval. |
| 20 | Dark contrast | The public projector needed clearer priorities. Its yellow clock, white headings and written status stand out on navy in board.css. |
| 21 | Uneven spacing | Repeated panels crowded the desk and results. Shared gutters and ruled rows now separate controls from records. |
| 22 | Vague actions | The paper queue now distinguishes “Mark received” from “Take next waiting slip”. Closed registration points to results. |
| 23 | Missing demo | A working example existed. The new sign-in number line shows whether 10,080 falls between the chosen bounds. |
| 24 | Claims without proof | Receipt recovery and score freshness need evidence. register.js and workflow.js distinguish pending, stale, frozen and offline states. |
| 25 | Excess fields | Sign-in asks for name and code, registration for one team name, and results for a team number. |
| 26 | Keyboard barriers | The practice graph pairs range controls with typed bounds. Setup links to sections, and scoreboard updates preserve focus. |
| 27 | Broken embeds | /docs and /redoc use local assets. The practice graph uses ordinary HTML controls. |
| 28 | Placeholder business details | None. /privacy and /terms direct requests to the event organizer at the desk. |
| 29 | Missing privacy policy | /privacy covers disclosure, devices, retention and requests. A desktop index links to each section. |
| 30 | Missing terms | /terms covers participation, scoring, staff access and site use with matching section links. |

### 20 functional checks

| # | Check | Finding and page evidence |
|---|---|---|
| 1 | Horizontal scrolling | Long scores strained the original board. app.js pages teams and questions to fit the available space. |
| 2 | Broken links | Setup and the projector avoid offering a phone QR for a loopback address. Verify the selected network at the venue. |
| 3 | Mobile menu | public.js supplies one disclosure across public pages. Staff and the projector keep menus suited to their roles. |
| 4 | Favicon | index.html, register.html and [app/pages.py](app/pages.py) link the local bracket mark. |
| 5 | Titles | app.js distinguishes staff views from the projector. workflow.js adds the selected team to results. |
| 6 | Descriptions | Entry HTML, app.js and app/pages.py supply descriptions, including the API pages. |
| 7 | Footer links | public.js links Privacy and Terms. The projector moves both into Menu to preserve row height. |
| 8 | Custom 404 | app/pages.py pairs a bracketed 404 with links back to the desk, registration, results and board. API failures retain JSON responses. |
| 9 | Copyright year | public.js and app.js use the current year. Information pages also have a server-rendered year. |
| 10 | Image weight | The sign-in graph replaces three photo files. The two event marks use WebP. |
| 11 | Broken actions | Draft replacement asks first. Full registration and empty paper queues suppress unavailable actions. |
| 12 | Success | The desk reads back the saved bounds. The receipt links the assigned number to its results. |
| 13 | Errors | A duplicate team name triggers a message beside the field. Results distinguish invalid numbers, missing teams and network failures. |
| 14 | Placeholder text | Fields retain visible labels. The editable examples on sign-in explicitly identify practice data. |
| 15 | Unused navigation | public.js omits the current destination. Staff navigation limits Setup to organizers. |
| 16 | Mobile overflow | Names and scores can wrap in results.css. queue.css keeps printed numbers and actions together in narrow rows. |
| 17 | Clickable logos | Public marks return home. The staff wordmark returns to grading. |
| 18 | Phone links | No public phone number was supplied. |
| 19 | Email links | No public email address was supplied. |
| 20 | Mobile use | Sign-in links to practice, registration stacks its receipt, results group question details, and Setup jumps to the requested heading. |

## Fixes in priority order

### 1. Protect the work

- **Grading and intake.** Preserve partially entered fields and unresolved saves when switching teams, so one sheet of paper cannot silently overwrite another. The queue counts checked-in paper separately from direct grades because only physical arrivals belong in the waiting tray.
- **Review.** Exact number searches distinguish Team 1 from Team 11. The submission log filters by grader ownership, counting status, misses and corrections. Audit grid shows how many teams answered a selected question, so an organizer can investigate a gap across the room.
- **Setup.** Keep unfinished rule edits across staff views and check them against the latest saved rules. The jump selector puts focus on the requested heading, even with a long answer key.
- **Registration and results.** Recheck an uncertain request before issuing another number. On shared devices, a cleared lookup removes the prior result. Mark frozen or offline scores so teams can tell when to ask the organizer.
- **Board and API.** Keep team links usable as updates arrive. Serve Swagger UI and ReDoc from the contest server following [FastAPI’s local asset guidance](https://fastapi.tiangolo.com/how-to/custom-docs-ui-assets/), since venue Wi-Fi may lack internet access. ReDoc also tries to load an optional vendor logo. The local content policy blocks that request and leaves the text credit in place.

### 2. Establish the reading order

| Page | Visual decision and reason |
|---|---|
| Staff sign-in | A full-bleed yellow graph replaces the staged photograph so a visitor can try the central decision in [Estimathon](https://estimathon.com/how-to-play) before signing in. |
| Practice slip | Drag either bound or type both and compare the interval with the rust marker at 10,080 minutes. The scale stays still while dragging so the answer remains a reliable reference. |
| Registration | The yellow tear-off portion carries the available places and then the assigned team number, giving the organizer one large identifier to match to paper. |
| Team results | A yellow total distinguishes score from rank. Right-aligned penalties and the counting slip appear together so a team can trace a score back to a submission. |
| Grading desk | A yellow writing area distinguishes editable values from the saved bounds below. A personal tally separates the grader’s own progress from the room total. |
| Paper queue | Long writing lines match the printed team and slip numbers. A perforated edge separates intake from the waiting count and next-slip action. |
| Log and audit | Ruled rows keep intervals intact for comparison. A question selector narrows the audit without losing which teams have no answer. |
| Setup | The desktop index becomes a section selector on smaller screens. Yellow highlights the clock so organizers can find it quickly during a round. |
| Staff board | Freeze controls and a link to the projector stay with the preview so staff can manage what the room sees. |
| Projector | The clock reverses to dark digits on yellow when time is short. Team numbers open full results separately so the projected board remains available. |
| Edit, clarification and reset | The dialog dims the current workspace so a grader can recognize the row to return to. Clarification keeps both paper identifiers visible. |
| Privacy and terms | A numbered desktop index links to individual headings. On phones the short sections follow the title directly to save space. |
| Missing page | A bracketed 404 echoes an interval and places the error code beside useful recovery links. |
| API console and reference | The shared header and local fonts connect the documentation to this server. A warning beside the console title explains that requests can change the contest. |

**Grid.** Eight-pixel steps set the spacing between groups, with four-pixel adjustments for type and borders. Flexible gutters and large touch targets keep field labels close to their controls. [USWDS table guidance](https://designsystem.digital.gov/components/table/) and [W3C reflow guidance](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html) informed narrow rows and the 320px review.

**Type.** The shared scale uses 14, 16, 20 and 32px at default zoom. Larger titles, team numbers and projected figures have to work at a distance. Barlow Condensed fits those figures in limited space, IBM Plex Sans carries instructions, and IBM Plex Mono aligns bounds. All three load locally for contest networks. Their licenses are in [fonts](app/static/fonts/). Dense projector cells keep measured Arial digits so the renderer can fit exact totals before painting each row.

**Materials and light.** Navy ink gives a strong edge to the yellow paper. The practice surface has a single faint inset shadow to separate it from sign-in. The only glass effect softens the page behind a modal, with a plain dimming fallback. Green and red accompany words or keyed symbols so color alone never decides a result.

### 3. Choose components and feedback

[Design Reviewed’s Otl Aicher archive](https://designreviewed.com/designer/otl-aicher/) and [Munich ticket coding](https://www.olympic-museum.de/ticket/olympic-games-tickets-1972.php) informed the numbered sections and tear-off receipt. [Art of the Title](https://www.artofthetitle.com/title/napoleon-dynamite/) suggested introducing a subject through its objects. Here the opening object is the interval itself. The tick marks count real units, so a decorative pattern from [Book of Shapes](https://bookofshapes.com/) would duplicate them.

The optional references serve different purposes.

- Fonts In Use, the SVA Milton Glaser Design Study Center, Cooper Hewitt and WePresent suggested looking at type in context. A team number, a long name and a row of bounds are the relevant specimens.
- ColorSpace and Shots were unnecessary because the palette comes from the contest paper and the working screens can be reviewed directly.
- [Bencho](https://bencho.dev/), [BoardUI](https://www.boardui.com/), UIArc and [Transitions](https://transitions.dev/) were relevant to controls and tables. Native inputs, disclosures and links support the same tasks with a keyboard.
- The desk needs stable figures and optional sound. Its short feedback cues work without importing effects from MotionSites, HorizonX, Libraries.dev, beUI, Kobra or EvilCharts.

The view stays fixed while controls respond to input. A flat printed scale needs no procedural noise, normal or roughness maps, ambient occlusion, subsurface scattering, water caustics, reflections, rim lighting, fog, bloom or film tone mapping.

[W3C guidance on reduced motion](https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html) and [status messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html) informed the reduced-motion override and the use of written feedback alongside animation. [Disclosure navigation](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/) informed menu expansion and Escape handling.

| # | Effect | Decision |
|---|---|---|
| 1 | Cursor tilt and glare | Omit. Moving the bounds while someone enters them would make alignment harder. |
| 2 | Staggered digits | Omit. A team number and an exact total need to appear as one value. |
| 3 | Blurred text swaps | Omit. A paused clock needs an immediately readable label. |
| 4 | Button confetti | Omit. A save may also record a missed answer. |
| 5 | Liquid plus | Omit. Intake actions name the task in words. |
| 6 | Animated icon handoff | Omit. Stable labels prevent confusion between starting and ending the round. |
| 7 | Check with adjacent lift | A drawn check and a small lift distinguish a saved receipt or grade. |
| 8 | Avatar spring | Omit. No player portraits are collected. |
| 9 | Card stack shake | Omit. The practice graph needs a fixed scale during input. |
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

The optional 120ms stamp sound uses filtered noise with a quieter return impact. It is off at sign-in, plays only after a confirmed grade and never replaces the written result. Graders can enable it while checking paper without looking up.

## Browser checks

On a disposable contest, the ruler worked with the mouse, arrow keys and typed bounds from 320 to 1440px, including equal endpoints and an upper bound of 999,999. The submission log returned the expected team and slip IDs for every filter. A 60-team audit retained the unanswered teams when a single question was selected. Keyboard activation of a setup link and a reload at the same address both reached the requested section.

The 15 public, staff and reference views passed the automated axe checks for the tested states. The scan covers a subset of accessibility requirements. Long identifiers, real projector distance and the event network still deserve a rehearsal.

## How to verify

Use a disposable contest and the commands in [the test workflow](.github/workflows/tests.yml). Check the practice verdict by typing and dragging, then repeat with reduced motion. Rehearse registration at capacity, an interrupted save, a team switch with an unfinished slip, a paper clarification and a frozen board. At 320px and at projection size, check the longest team name and total. Repeat with a keyboard and verify the QR from a second device on the event network.
