from unittest.mock import AsyncMock, MagicMock, call

import discord
import pytest

import report


@pytest.fixture
def interaction() -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = discord.Object(id=1)
    interaction.channel = MagicMock(spec=discord.DMChannel)
    interaction.channel.recipient = discord.Object(id=1)
    interaction.message = MagicMock(spec=discord.Message)
    interaction.message.author = discord.Object(id=2)
    interaction.client = MagicMock(spec=discord.Client, user=discord.Object(id=2))
    interaction.response = MagicMock(spec=discord.InteractionResponse)
    interaction.followup = MagicMock(spec=discord.Webhook)
    return interaction


@pytest.mark.asyncio
async def test_error_view_retains_update_and_persistent_delete_when_created() -> None:
    view = report.ErrorReportView()

    components = view.to_components()

    assert view.is_persistent()
    assert [(button["custom_id"], button["label"]) for button in components[0]["components"]] == [
        ("update_report", "업데이트"),
        ("delete_error_report", "삭제"),
    ]


@pytest.mark.asyncio
async def test_delete_acknowledges_and_removes_only_clicked_message_when_scraping_is_broken(
    monkeypatch: pytest.MonkeyPatch, interaction: MagicMock
) -> None:
    scrape = AsyncMock(side_effect=report.EcampusScrapeError)
    session = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(report, "get_upcoming_events", scrape)
    monkeypatch.setattr(report, "get_session", session)
    operations = MagicMock()
    operations.attach_mock(interaction.response.defer, "defer")
    operations.attach_mock(interaction.message.delete, "delete")
    view = report.ErrorReportView()

    await view.delete_button.callback(interaction)

    assert operations.mock_calls == [call.defer(), call.delete()]
    interaction.channel.history.assert_not_called()
    interaction.channel.send.assert_not_awaited()
    scrape.assert_not_awaited()
    session.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("author_id", [2, 3])
async def test_delete_checks_author_when_real_dm_has_no_recipient(
    interaction: MagicMock, author_id: int
) -> None:
    async with discord.Client(intents=discord.Intents.none()) as client:
        bot_user = discord.ClientUser(
            state=client._connection,
            data={"id": "2", "username": "bot", "discriminator": "0000", "avatar": None},
        )
        interaction.channel = discord.DMChannel(
            me=bot_user, state=client._connection, data={"id": "10", "type": 1}
        )
        interaction.message.author = discord.Object(id=author_id)
        assert interaction.channel.recipient is None
        view = report.ErrorReportView()

        await view.delete_button.callback(interaction)

        assert interaction.message.delete.await_count == int(author_id == 2)
        assert interaction.response.defer.await_count == int(author_id == 2)
        assert interaction.response.send_message.await_count == int(author_id != 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("channel_type", [discord.TextChannel, discord.GroupChannel])
async def test_delete_rejects_channel_when_it_is_not_one_to_one_dm(
    interaction: MagicMock, channel_type: type[discord.TextChannel | discord.GroupChannel]
) -> None:
    interaction.channel = MagicMock(spec=channel_type)
    view = report.ErrorReportView()

    await view.delete_button.callback(interaction)

    interaction.message.delete.assert_not_awaited()
    interaction.response.defer.assert_not_awaited()
    interaction.response.send_message.assert_awaited_once()
    assert interaction.response.send_message.call_args.kwargs["ephemeral"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("recipient_id", "author_id"), [(3, 2), (1, 3)])
async def test_delete_rejects_message_when_recipient_or_author_is_unauthorized(
    interaction: MagicMock, recipient_id: int, author_id: int
) -> None:
    interaction.channel.recipient = discord.Object(id=recipient_id)
    interaction.message.author = discord.Object(id=author_id)
    view = report.ErrorReportView()

    await view.delete_button.callback(interaction)

    interaction.message.delete.assert_not_awaited()
    interaction.response.defer.assert_not_awaited()
    interaction.response.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_reports_already_gone_when_discord_returns_not_found(interaction: MagicMock) -> None:
    interaction.message.delete.side_effect = discord.NotFound(
        MagicMock(status=404, reason="Not Found"), "Unknown Message"
    )
    view = report.ErrorReportView()

    await view.delete_button.callback(interaction)

    interaction.response.defer.assert_awaited_once_with()
    interaction.followup.send.assert_awaited_once()
    assert "이미 삭제" in interaction.followup.send.call_args.args[0]
    assert interaction.followup.send.call_args.kwargs["ephemeral"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [discord.Forbidden, discord.HTTPException])
async def test_delete_reports_failure_when_discord_cannot_delete(
    interaction: MagicMock, failure: type[discord.HTTPException]
) -> None:
    interaction.message.delete.side_effect = failure(MagicMock(status=403, reason="Forbidden"), "Cannot delete")
    view = report.ErrorReportView()

    await view.delete_button.callback(interaction)

    interaction.response.defer.assert_awaited_once_with()
    interaction.followup.send.assert_awaited_once()
    assert "삭제하지 못" in interaction.followup.send.call_args.args[0]
    assert interaction.followup.send.call_args.kwargs["ephemeral"] is True
