"""Contracts for browser routes, their public metadata and recovery links."""
from datetime import date
from html.parser import HTMLParser

import pytest


class HeadAndLinks(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = set()
        self.description = None
        self.icon = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta' and attrs.get('name') == 'description':
            self.description = attrs['content']
        if tag == 'link' and attrs.get('rel') == 'icon':
            self.icon = attrs['href']
        for key in ('href', 'src'):
            if attrs.get(key, '').startswith('/'):
                self.links.add(attrs[key])


@pytest.mark.parametrize('path,title', [
    ('/', 'Staff sign-in'),
    ('/register', 'Team registration'),
    ('/scoreboard', 'Scoreboard'),
    ('/team-results', 'Team results'),
    ('/privacy', 'Privacy policy'),
    ('/terms', 'Terms and conditions'),
    ('/bad-link', 'Page not found'),
])
def test_public_pages(contest, path, title):
    client = contest['client']
    response = client.get(path)
    assert response.status_code == (404 if path == '/bad-link' else 200)
    assert response.headers['content-type'].startswith('text/html')
    assert f'<title>{title}' in response.text
    page = HeadAndLinks(response.text)
    assert page.description and page.icon == '/static/favicon.svg'
    assert all(client.get(href).status_code == 200 for href in page.links)
    if path in ('/privacy', '/terms', '/bad-link'):
        assert {'/', '/privacy', '/terms'} <= page.links
        assert str(date.today().year) in response.text


def test_missing_api_routes_still_return_json(contest):
    response = contest['client'].get('/api/not-a-route', headers={'Accept': 'text/html'})
    assert response.status_code == 404
    assert 'detail' in response.json()
