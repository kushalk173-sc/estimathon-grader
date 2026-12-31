"""Read-only event information, also available when JavaScript is disabled."""

from datetime import date
import re

from fastapi.openapi.docs import get_swagger_ui_oauth2_redirect_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles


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
    if key == "missing":
        body = f'<div class="missing-number" aria-hidden="true"><span>[404]</span></div><article class="missing"><h1>{title}</h1>{content}</article>'
    else:
        links = []
        for i, section in enumerate(re.findall(r"<h2>(.*?)</h2>", content), start=1):
            anchor = f"section-{i}"
            links.append(f'<li><a href="#{anchor}"><b>{i:02}</b>{section}</a></li>')
            content = content.replace(f"<h2>{section}", f'<h2 tabindex="-1" id="{anchor}">{section}')
        body = (f'<div class="index"><h1>{title}</h1><nav aria-label="On this page">'
                f'<ol>{"".join(links)}</ol></nav></div><article>{content}</article>')
    return page(title, description, body, status=status)


def page(title, description, content, *, status=200, style="", body_class="info-page"):
    response = HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#142637">
  <title>{title} · Estimathon</title>
  <meta name="description" content="{description}">
  <link rel="icon" href="/static/favicon.svg">
  <link rel="stylesheet" href="/static/common.css">
  {style}
  <script src="/static/public.js" defer></script>
</head>
<body class="{body_class}">
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header" data-public-header>
    <a class="site-brand" href="/" aria-label="Estimathon home">
      <img src="/static/favicon.svg" alt="" width="36" height="36">Estimathon
    </a>
    <a href="/">Grading desk</a>
  </header>
  <main id="main" tabindex="-1">{content}</main>
  <footer class="site-footer" data-public-footer><span>© {date.today().year} Apex Fund</span>
    <a href="/privacy">Privacy</a><a href="/terms">Terms</a>
  </footer>
</body>
</html>""", status_code=status)
    if body_class == "reference-page":
        # Prevent optional remote attribution artwork on a local contest network.
        response.headers["Content-Security-Policy"] = "img-src 'self' data: blob:"
    return response


def install_reference_pages(app):
    """Keep the API console and reference usable on an offline contest network."""
    app.mount("/reference-assets", StaticFiles(packages=[("fastapi_offline", "static")]), name="reference-assets")

    @app.get("/docs", include_in_schema=False)
    def console():
        return page(
            "API console", "Inspect requests and try the Estimathon grading API on this server.",
            """
            <div class="reference-heading">
              <h1>API console</h1>
              <p>Requests run against this contest. Changes affect the grading desk.</p>
              <a href="/redoc">Read the API reference</a> · <a href="/openapi.json">OpenAPI schema</a>
            </div>
            <div id="swagger-ui"></div>
            <script src="/reference-assets/swagger-ui-bundle.js" defer></script>
            <script src="/static/reference.js" defer></script>
            """,
            style='<link rel="stylesheet" href="/reference-assets/swagger-ui.css"><link rel="stylesheet" href="/static/reference.css">',
            body_class="reference-page",
        )

    @app.get("/redoc", include_in_schema=False)
    def reference():
        return page(
            "API reference", "Browse Estimathon endpoints, request fields and server responses.",
            """
            <div class="reference-heading">
              <h1>API reference</h1>
              <a href="/docs">Open the API console</a> · <a href="/openapi.json">OpenAPI schema</a>
            </div>
            <div id="reference"></div>
            <script src="/reference-assets/redoc.standalone.js" defer></script>
            <script src="/static/reference.js" defer></script>
            """,
            style='<link rel="stylesheet" href="/static/reference.css">',
            body_class="reference-page",
        )

    @app.get("/docs/oauth2-redirect", include_in_schema=False)
    def oauth_redirect():
        # Preserve FastAPI's machine callback. A direct visit should return to the console.
        html = get_swagger_ui_oauth2_redirect_html().body.decode("utf-8")
        return HTMLResponse(html.replace("<head>", """<head>
          <meta name="viewport" content="width=device-width, initial-scale=1">
          <meta name="description" content="Return to the Estimathon API console.">
          <link rel="icon" href="/static/favicon.svg">
          <script>if (!window.opener) location.replace("/docs");</script>"""))
