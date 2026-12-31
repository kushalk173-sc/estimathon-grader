"""Read-only event information, also available when JavaScript is disabled."""

from datetime import date

from fastapi.responses import HTMLResponse


PAGES = {
    "privacy": (
        "Privacy policy",
        "How the Estimathon grading desk stores and displays contest information.",
        """
        <h2>Team information</h2>
        <p>The event organizer runs this grading desk. When you register, the desk saves your team name and assigns a number. Use a name you are comfortable displaying in public. Anyone with the event link can see team names, numbers, standings and scores. Team lookup can also show question results and the progress of individual slips.</p>
        <h2>Staff and contest records</h2>
        <p>The server stores staff names and sign-in sessions, the roster, answer key, submissions, paper records, corrections and times. Staff use these records to grade slips and resolve disputes. Organizers can export contest data and make database backups, which include access information.</p>
        <h2>On this device</h2>
        <p>The app uses browser storage for your registration receipt or pending request, staff session, preferences, drafts and recovery information. On a shared device, sign out after grading. Resolve any pending save before clearing site data. Clearing this browser will not erase a registration on the server.</p>
        <h2>Retention and requests</h2>
        <p>The organizer controls the server, exports and backup copies. A contest reset creates a backup and does not erase earlier copies. The server or hosting provider may also keep request logs. This interface loads its assets locally and includes no advertising trackers.</p>
        <p>Ask the organizer at the grading desk about retention or to review, correct or remove information. Give them the contest name and your team number. Keep staff codes private.</p>
        """,
    ),
    "terms": (
        "Terms and conditions",
        "How participants and staff use this event’s registration, results and grading tools.",
        """
        <h2>Participating teams</h2>
        <p>Register once per team using a name suitable for public display. Keep your assigned number and use the matching paper slips. Give those slips to event staff. Looking up results does not submit or change an answer.</p>
        <h2>Grading and results</h2>
        <p>Follow the rules and deadlines announced by the organizer. The public board can be frozen, delayed or offline while staff continue grading. The organizer confirms final results and handles disputes. For a correction, bring your team and slip numbers to the grading desk.</p>
        <h2>Staff access</h2>
        <p>Only authorized staff may use the grading and setup tools. Use your own name, protect access codes and backups, and sign out on shared devices. Check the paper before entering or correcting a result. Report an uncertain save to the organizer before submitting it again.</p>
        <h2>Using the site</h2>
        <p>Do not impersonate another team, interfere with the event or attempt to access restricted records. The <a href="/privacy">privacy policy</a> explains how the event uses contest information. Direct questions about these terms to the event organizer.</p>
        """,
    ),
    "missing": (
        "Page not found",
        "Find your way back to the Estimathon grading desk or team results.",
        """
        <p>Error 404. Check the link or ask the organizer for the current event address.</p>
        <p><a href="/">Open grading desk</a></p>
        <p><a href="/register">Register your team</a> · <a href="/team-results">Check results</a> · <a href="/scoreboard">View scoreboard</a></p>
        """,
    ),
}


def information_page(key, status=200):
    title, description, content = PAGES[key]
    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} · Estimathon</title>
  <meta name="description" content="{description}">
  <link rel="icon" href="/static/favicon.svg">
  <link rel="stylesheet" href="/static/common.css">
</head>
<body class="info-page">
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header">
    <a class="site-brand" href="/" aria-label="Estimathon home">
      <img class="estimathon-logo" src="/static/branding/estimathon.webp" alt="Estimathon">
      <img class="apex-logo" src="/static/branding/apex-fund.webp" alt="Apex Fund">
    </a>
    <a href="/">Grading desk</a>
  </header>
  <main id="main" tabindex="-1"><h1>{title}</h1>{content}</main>
  <footer class="site-footer"><span>© {date.today().year} Apex Fund</span>
    <a href="/privacy">Privacy</a><a href="/terms">Terms</a>
  </footer>
</body>
</html>""", status_code=status)
