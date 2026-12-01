from collections.abc import AsyncIterator

import anyio
import pytest
import pytest_asyncio
from playwright.async_api import Page, Route, async_playwright

import scraper
from ecampus import ecampus_url
from ecampus_errors import EcampusScrapeError

_USERNAME = "fixture-user"
_PASSWORD = "fixture-password"
_LOGIN_FORM = """
<form action="/my/" method="post">
  <input name="username">
  <input name="password" type="password">
  <input name="loginbutton" type="submit" value="">
</form>
"""


@pytest_asyncio.fixture
async def page() -> AsyncIterator[Page]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            yield await browser.new_page()
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_login_fails_promptly_when_service_returns_503_without_inputs(
    page: Page,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Given
    async def service_unavailable(route: Route) -> None:
        await route.fulfill(
            status=503,
            content_type="text/html; charset=utf-8",
            body="<h1>error</h1><p>서버와 교신 중 오류 발생</p>",
        )

    monkeypatch.setattr(scraper, "_route_ecampus_navigation", service_unavailable)

    # When
    with pytest.raises(EcampusScrapeError), anyio.fail_after(3):
        _ = await scraper._collect_upcoming_events(page, _USERNAME, _PASSWORD)

    # Then
    assert "503" in caplog.text
    assert _USERNAME not in caplog.text
    assert _PASSWORD not in caplog.text
    assert "<h1>" not in caplog.text
    assert "서버와 교신 중 오류 발생" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 503])
async def test_credentials_stay_empty_when_http_error_contains_login_inputs(
    page: Page,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    # Given
    async def http_error(route: Route) -> None:
        await route.fulfill(
            status=status,
            content_type="text/html",
            body=_LOGIN_FORM,
        )

    monkeypatch.setattr(scraper, "_route_ecampus_navigation", http_error)

    # When
    with pytest.raises(EcampusScrapeError), anyio.fail_after(3):
        _ = await scraper._collect_upcoming_events(page, _USERNAME, _PASSWORD)

    # Then
    assert await page.locator('[name="username"]').input_value() == ""
    assert await page.locator('[name="password"]').input_value() == ""


@pytest.mark.asyncio
async def test_credentials_stay_empty_when_login_redirects_to_untrusted_origin(
    page: Page,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given
    async def redirect_login(route: Route) -> None:
        if route.request.url == ecampus_url("/login/index.php"):
            await route.fulfill(
                content_type="text/html",
                body='<script>location.replace("https://untrusted.invalid/login")</script>',
            )
        else:
            await route.fulfill(content_type="text/html", body=_LOGIN_FORM)

    monkeypatch.setattr(scraper, "_route_ecampus_navigation", redirect_login)

    # When
    with pytest.raises(EcampusScrapeError), anyio.fail_after(3):
        _ = await scraper._collect_upcoming_events(page, _USERNAME, _PASSWORD)

    # Then
    assert page.url == "https://untrusted.invalid/login"
    assert await page.locator('[name="username"]').input_value() == ""
    assert await page.locator('[name="password"]').input_value() == ""


@pytest.mark.asyncio
async def test_collection_reaches_calendar_when_login_response_is_healthy(
    page: Page,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given
    submissions: list[str | None] = []
    visited: list[str] = []

    async def healthy_site(route: Route) -> None:
        url = route.request.url
        visited.append(url)
        body = "<p>Logged in</p>"
        if url == ecampus_url("/login/index.php"):
            body = _LOGIN_FORM
        elif url == ecampus_url("/my/"):
            submissions.append(route.request.post_data)
        elif url == ecampus_url("/dashboard.php"):
            body = '<div class="course-box"></div>'
        elif url == ecampus_url("/calendar/view.php?view=upcoming"):
            body = '<select class="cal_courses_flt"></select>'
        await route.fulfill(content_type="text/html", body=body)

    monkeypatch.setattr(scraper, "_route_ecampus_navigation", healthy_site)

    # When
    with anyio.fail_after(8):
        result = await scraper._collect_upcoming_events(page, _USERNAME, _PASSWORD)

    # Then
    assert submissions == [f"username={_USERNAME}&password={_PASSWORD}&loginbutton="]
    assert ecampus_url("/calendar/view.php?view=upcoming") in visited
    assert all(not events for events in result.values())
