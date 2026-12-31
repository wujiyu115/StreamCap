"""Read the signed-in user's collections through Douyin's web page, one page at a time."""

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlencode, urlsplit

from ..upload.providers.douyin import has_login_cookie, parse_cookie_string
from .douyin_following import LOGIN_STATUS_CODES, WEB_DEVICE_PARAMS
from .douyin_login import REAL_UA

COLLECTION_PATH = '/aweme/v1/web/aweme/listcollection/'
COLLECTION_URL = f'https://www.douyin.com{COLLECTION_PATH}?{urlencode(WEB_DEVICE_PARAMS)}'


class CollectionPausedError(Exception):
    def __init__(self, reason, detail=''):
        super().__init__(reason)
        self.detail = detail


def check_status(status):
    if status in (403, 429, 444):
        raise CollectionPausedError('rate_limited')
    if status == 401:
        raise CollectionPausedError('login_required')
    if status != 200:
        raise CollectionPausedError('network', f'HTTP {status}')


def parse_page(status, text, cursor):
    check_status(status)
    try:
        data = json.loads(text)
    except ValueError:
        raise CollectionPausedError('rate_limited') from None
    if not isinstance(data, dict):
        raise CollectionPausedError('invalid_response')
    if data.get('status_code') in LOGIN_STATUS_CODES:
        raise CollectionPausedError('login_required')
    if data.get('status_code') not in (0, '0') or data.get('verify_ticket'):
        raise CollectionPausedError('rate_limited')
    items, more = data.get('aweme_list'), data.get('has_more')
    owner = str(data.get('uid') or '')
    if not owner or owner == '0':
        raise CollectionPausedError('login_required')
    if items is None and more == 0:
        items = []
    if not isinstance(items, list) or more not in (0, 1):
        raise CollectionPausedError('invalid_response')
    next_cursor = str(data.get('cursor') or 0) if more else None
    # Collection cursors are descending timestamps. Never loop on a repeated page.
    if more and (not next_cursor.isdecimal() or int(next_cursor) <= 0
                 or (cursor != '0' and int(next_cursor) >= int(cursor))):
        raise CollectionPausedError('invalid_response')
    return owner, items, next_cursor


@asynccontextmanager
async def collection_pages(cookie, proxy):
    cookies = parse_cookie_string(cookie)
    if not has_login_cookie(cookies):
        raise CollectionPausedError('login_required')
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError:
        raise CollectionPausedError('unavailable') from None

    try:
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(
                args=['--no-sandbox', '--disable-dev-shm-usage'],
                proxy={'server': proxy} if proxy else None,
            )
            try:
                context = await browser.new_context(user_agent=REAL_UA)
                await context.add_cookies(cookies)
                page = await context.new_page()
                first = None

                async def fetch(cursor):
                    nonlocal first
                    if first is None:
                        async with page.expect_response(
                            lambda r: urlsplit(r.url).path == COLLECTION_PATH, timeout=60000
                        ) as response:
                            landing = await page.goto('https://www.douyin.com/user/self?showTab=favorite_collection',
                                                      wait_until='domcontentloaded', timeout=60000)
                            if landing and landing.status in (401, 403, 429, 444):
                                check_status(landing.status)
                        response = await response.value
                        check_status(response.status)
                        parsed = parse_page(response.status, await response.text(), '0')
                        first = response
                        if cursor == '0':
                            return parsed
                        await asyncio.sleep(5)
                    # Pass the cursor as text so JavaScript never rounds a large integer.
                    status, body = await page.evaluate('''async ([url, cursor]) => {
                        const res = await fetch(url, {method: 'POST', signal: AbortSignal.timeout(30000),
                            body: new URLSearchParams({count: '20', cursor})})
                        return [res.status, await res.text()]
                    }''', [COLLECTION_URL, cursor])
                    return parse_page(status, body, cursor)

                async def fetch_page(cursor):
                    # Translate Playwright failures before the caller leaves the browser context.
                    try:
                        return await fetch(cursor)
                    except Error as exc:
                        # A challenge can prevent the collection request from firing at all.
                        with suppress(Error):
                            if await page.locator('#captcha_container:visible, #uc-second-verify:visible, '
                                                  ':text("请完成下列验证后继续"):visible').first.is_visible():
                                raise CollectionPausedError('rate_limited') from None
                        raise CollectionPausedError('network', type(exc).__name__) from None

                yield fetch_page
            finally:
                await browser.close()
    except Error as exc:
        raise CollectionPausedError('unavailable' if 'Executable' in str(exc) else 'network') from None


def media_urls(item):
    images = item.get('images') or []
    nodes = images or [(item.get('video') or {}).get('play_addr') or {}]
    urls = []
    for node in nodes:
        for url in (node or {}).get('url_list') or []:
            parsed = urlsplit(url)
            host = parsed.hostname or ''
            hosts = ('douyinvod.com', 'douyinpic.com', 'byteimg.com', 'douyinstatic.com')
            if parsed.scheme in ('https', 'http') and any(host == h or host.endswith('.' + h) for h in hosts):
                urls.append(parsed._replace(scheme='https').geturl())
                break
        else:
            return []
    return urls
