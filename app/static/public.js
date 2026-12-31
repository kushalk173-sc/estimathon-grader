'use strict';

function publicHeader() {
  const destinations = [
    ['/register','Register a team'], ['/team-results','Team results'],
    ['/scoreboard','Scoreboard'], ['/','Grading desk']
  ];
  const links = destinations.filter(([path])=>path !== location.pathname)
    .map(([path,text])=>`<a href="${path}">${text}</a>`).join('');
  return `<header class="site-header">
    <a class="site-brand" href="/" aria-label="Estimathon home">
      <img src="/static/favicon.svg" alt="" width="36" height="36">Estimathon
    </a>
    <button type="button" id="contest-menu" aria-controls="contest-links" aria-expanded="false">Menu</button>
    <nav id="contest-links" aria-label="Contest">${links}</nav>
  </header>`;
}

function siteFooter() {
  return `<footer class="site-footer"><span>© ${new Date().getFullYear()} Apex Fund</span>
    <a class="partners" href="/" aria-label="Estimathon and Apex Fund home">
      <img src="/static/branding/estimathon.webp" alt="Estimathon">
      <img src="/static/branding/apex-fund.webp" alt="Apex Fund">
    </a>
    <a href="/privacy">Privacy</a><a href="/terms">Terms</a></footer>`;
}

for (const node of document.querySelectorAll('[data-public-header]')) node.outerHTML = publicHeader();
for (const node of document.querySelectorAll('[data-public-footer]')) node.outerHTML = siteFooter();

document.addEventListener('click', event => {
  const menu = document.getElementById('contest-menu');
  if (menu?.contains(event.target)) {
    menu.setAttribute('aria-expanded',String(menu.getAttribute('aria-expanded') !== 'true'));
  } else if (menu && !event.target.closest('#contest-links')) menu.setAttribute('aria-expanded','false');
  if (!event.target.closest('.sidebar')) document.getElementById('menu-toggle')?.setAttribute('aria-expanded','false');
});

document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  const menu = document.querySelector('#contest-menu[aria-expanded="true"]');
  if (menu) {
    menu.setAttribute('aria-expanded','false');
    menu.focus();
  }
});
