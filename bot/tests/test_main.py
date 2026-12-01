from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import report


@pytest.fixture(autouse=True)
def stub_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discord.Client, "run", MagicMock())


@pytest.fixture
def interaction() -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = discord.Object(id=1)
    interaction.channel = MagicMock(spec=discord.DMChannel)
    interaction.channel.recipient = discord.Object(id=1)
    interaction.response = MagicMock(spec=discord.InteractionResponse)
    interaction.followup = MagicMock(spec=discord.Webhook)
    return interaction


@pytest.mark.asyncio
async def test_ready_registers_report_views_when_bot_restarts(monkeypatch: pytest.MonkeyPatch) -> None:
    import main

    monkeypatch.setattr(main, "_ready_fired", True)
    monkeypatch.setattr(main.tree, "sync", MagicMock(spec=main.tree.sync))

    await main.on_ready()

    views = main.client.persistent_views
    assert any(type(view) is report.UpdateReportView for view in views)
    assert any(isinstance(view, report.ErrorReportView) for view in views)
    assert all(view.is_persistent() for view in views)


@pytest.mark.asyncio
async def test_clear_removes_all_bot_history_when_one_message_is_concurrently_deleted(
    monkeypatch: pytest.MonkeyPatch, interaction: MagicMock
) -> None:
    import main

    bot_messages = [MagicMock(spec=discord.Message) for _ in range(report.bot_settings.dm_history_limit + 1)]
    for message in bot_messages:
        message.author = discord.Object(id=2)
    bot_messages[0].delete.side_effect = discord.NotFound(
        MagicMock(status=404, reason="Not Found"), "Unknown Message"
    )
    user_message = MagicMock(spec=discord.Message, author=discord.Object(id=1))
    other_bot = MagicMock(spec=discord.Message, author=discord.Object(id=3))
    messages = [bot_messages[0], user_message, other_bot, *bot_messages[1:]]

    async def history(*, limit: int | None) -> AsyncIterator[MagicMock]:
        for message in messages[:limit]:
            yield message

    interaction.channel.history.side_effect = history
    monkeypatch.setattr(main, "client", MagicMock(spec=discord.Client, user=discord.Object(id=2)))
    monkeypatch.setattr(report.bot_settings, "dm_delete_delay_seconds", 0)
    scrape = MagicMock(side_effect=AssertionError)
    session = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(report, "get_upcoming_events", scrape)
    monkeypatch.setattr(main, "get_session", session)
    monkeypatch.setattr(report, "get_session", session)

    await main.cmd_clear.callback(interaction)

    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    interaction.channel.history.assert_called_once_with(limit=None)
    assert all(message.delete.await_count == 1 for message in bot_messages)
    user_message.delete.assert_not_awaited()
    other_bot.delete.assert_not_awaited()
    interaction.followup.send.assert_awaited_once()
    assert "모두 삭제" in interaction.followup.send.call_args.args[0]
    scrape.assert_not_called()
    session.assert_not_called()


@pytest.mark.asyncio
async def test_clear_accepts_real_dm_when_recipient_metadata_is_missing(
    monkeypatch: pytest.MonkeyPatch, interaction: MagicMock
) -> None:
    import main

    clear = AsyncMock()
    monkeypatch.setattr(report, "clear_dm", clear)
    monkeypatch.setattr(main, "client", MagicMock(spec=discord.Client, user=discord.Object(id=2)))
    async with discord.Client(intents=discord.Intents.none()) as client:
        bot_user = discord.ClientUser(
            state=client._connection,
            data={"id": "2", "username": "bot", "discriminator": "0000", "avatar": None},
        )
        channel = discord.DMChannel(
            me=bot_user, state=client._connection, data={"id": "10", "type": 1}
        )
        interaction.channel = channel
        assert channel.recipient is None

        await main.cmd_clear.callback(interaction)

        interaction.response.defer.assert_awaited_once_with(ephemeral=True)
        clear.assert_awaited_once_with(channel, 2, full_history=True)
        interaction.followup.send.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_on_delete", [True, False])
async def test_clear_reports_incomplete_when_history_or_deletion_fails(
    monkeypatch: pytest.MonkeyPatch, interaction: MagicMock, fail_on_delete: bool
) -> None:
    import main

    failure = discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Cannot clear")
    message = MagicMock(spec=discord.Message, author=discord.Object(id=2))
    interaction.channel.history.return_value.__aiter__.return_value = [message]
    if fail_on_delete:
        message.delete.side_effect = failure
    else:
        interaction.channel.history.side_effect = failure
    monkeypatch.setattr(main, "client", MagicMock(spec=discord.Client, user=discord.Object(id=2)))

    await main.cmd_clear.callback(interaction)

    interaction.followup.send.assert_awaited_once()
    assert "완료하지 못" in interaction.followup.send.call_args.args[0]
    assert interaction.followup.send.call_args.kwargs["ephemeral"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("channel_type", [discord.TextChannel, discord.GroupChannel])
async def test_clear_rejects_non_dm_channel_when_invoked_outside_dm(
    monkeypatch: pytest.MonkeyPatch, interaction: MagicMock, channel_type: type[discord.TextChannel | discord.GroupChannel]
) -> None:
    import main

    interaction.channel = MagicMock(spec=channel_type)
    monkeypatch.setattr(main, "client", MagicMock(spec=discord.Client, user=discord.Object(id=2)))

    await main.cmd_clear.callback(interaction)

    interaction.channel.history.assert_not_called()
    interaction.response.send_message.assert_awaited_once()
    assert interaction.response.send_message.call_args.kwargs["ephemeral"] is True


@pytest.mark.asyncio
async def test_clear_rejects_dm_when_known_recipient_differs_from_interaction_user(interaction: MagicMock) -> None:
    import main

    interaction.channel.recipient = discord.Object(id=3)

    await main.cmd_clear.callback(interaction)

    interaction.channel.history.assert_not_called()
    interaction.response.defer.assert_not_awaited()
    interaction.response.send_message.assert_awaited_once()
