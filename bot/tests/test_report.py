from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import report


@dataclass(frozen=True, slots=True)
class SentMessage:
    content: str | None
    embed: discord.Embed | None
    view: discord.ui.View | None


class FakeChannel:
    def __init__(self) -> None:
        self.sent: list[SentMessage] = []

    async def send(
        self,
        content: str | None = None,
        *,
        embed: discord.Embed | None = None,
        view: discord.ui.View | None = None,
    ) -> None:
        self.sent.append(SentMessage(content=content, embed=embed, view=view))


@pytest.mark.asyncio
async def test_clear_and_send_shows_no_events_when_calendar_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    user = MagicMock(status="approved", ecampus_pw_enc="encrypted", ecampus_id="student")
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = user
    channel = FakeChannel()

    async def empty_calendar(ecampus_id: str, ecampus_pw: str) -> dict[str, list[dict[str, str]]]:
        return {
            "assignments": [],
            "quizzes": [],
            "videos": [],
            "completed_assignments": [],
            "completed_quizzes": [],
            "completed_videos": [],
        }

    async def skip_clear(channel: FakeChannel, bot_user_id: int) -> None:
        return None

    monkeypatch.setattr(report, "get_session", lambda: session)
    monkeypatch.setattr(report, "decrypt", lambda token: "password")
    monkeypatch.setattr(report, "get_upcoming_events", empty_calendar)
    monkeypatch.setattr(report, "clear_dm", skip_clear)

    await report.clear_and_send(channel, discord_id=1, bot_user_id=2)

    assert len(channel.sent) == 1
    assert channel.sent[0].content is None
    assert channel.sent[0].embed is not None
    assert [field.name for field in channel.sent[0].embed.fields[:3]] == [
        "과제",
        "퀴즈",
        "동영상",
    ]


@pytest.mark.asyncio
async def test_clear_and_send_shows_login_error_only_for_login_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    user = MagicMock(status="approved", ecampus_pw_enc="encrypted", ecampus_id="student")
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = user
    channel = FakeChannel()

    async def login_failure(ecampus_id: str, ecampus_pw: str) -> dict[str, list[dict[str, str]]]:
        raise report.EcampusLoginError

    async def skip_clear(channel: FakeChannel, bot_user_id: int) -> None:
        return None

    monkeypatch.setattr(report, "get_session", lambda: session)
    monkeypatch.setattr(report, "decrypt", lambda token: "password")
    monkeypatch.setattr(report, "get_upcoming_events", login_failure)
    monkeypatch.setattr(report, "clear_dm", skip_clear)

    await report.clear_and_send(channel, discord_id=1, bot_user_id=2)

    assert len(channel.sent) == 1
    assert channel.sent[0].content is not None
    assert "로그인에 실패" in channel.sent[0].content
    assert "/비밀번호" in channel.sent[0].content


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [report.EcampusLoginError, report.EcampusScrapeError, RuntimeError])
async def test_clear_and_send_keeps_report_and_attaches_error_view_when_collection_fails(
    monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    user = MagicMock(status="approved", ecampus_pw_enc="encrypted", ecampus_id="student")
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = user
    channel = FakeChannel()
    clear = AsyncMock()
    monkeypatch.setattr(report, "get_session", lambda: session)
    monkeypatch.setattr(report, "decrypt", lambda token: "password")
    monkeypatch.setattr(report, "get_upcoming_events", AsyncMock(side_effect=failure))
    monkeypatch.setattr(report, "clear_dm", clear)

    await report.clear_and_send(channel, discord_id=1, bot_user_id=2)

    clear.assert_not_awaited()
    assert len(channel.sent) == 1
    assert isinstance(channel.sent[0].view, report.ErrorReportView)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [report.EcampusLoginError, report.EcampusScrapeError, RuntimeError])
async def test_update_button_keeps_report_and_attaches_error_view_when_collection_fails(
    monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    user = MagicMock(status="approved", ecampus_pw_enc="encrypted", ecampus_id="student")
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = user
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = discord.Object(id=1)
    interaction.channel = FakeChannel()
    interaction.response = MagicMock(spec=discord.InteractionResponse)
    clear = AsyncMock()
    monkeypatch.setattr(report, "get_session", lambda: session)
    monkeypatch.setattr(report, "decrypt", lambda token: "password")
    monkeypatch.setattr(report, "get_upcoming_events", AsyncMock(side_effect=failure))
    monkeypatch.setattr(report, "clear_dm", clear)
    view = report.UpdateReportView()

    await view.update_button.callback(interaction)

    clear.assert_not_awaited()
    assert len(interaction.channel.sent) == 1
    assert isinstance(interaction.channel.sent[0].view, report.ErrorReportView)


@pytest.mark.asyncio
async def test_clear_dm_skips_other_authors_and_continues_when_message_is_already_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gone, user_message, other_bot, remaining = [MagicMock(spec=discord.Message) for _ in range(4)]
    for message, author_id in zip((gone, user_message, other_bot, remaining), (2, 1, 3, 2), strict=True):
        message.author = discord.Object(id=author_id)
    gone.delete.side_effect = discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Message")
    channel = MagicMock(spec=discord.DMChannel)
    channel.history.return_value.__aiter__.return_value = [gone, user_message, other_bot, remaining]
    monkeypatch.setattr(report.bot_settings, "dm_delete_delay_seconds", 0)

    await report.clear_dm(channel, bot_user_id=2)

    channel.history.assert_called_once_with(limit=report.bot_settings.dm_history_limit)
    gone.delete.assert_awaited_once_with()
    remaining.delete.assert_awaited_once_with()
    user_message.delete.assert_not_awaited()
    other_bot.delete.assert_not_awaited()
