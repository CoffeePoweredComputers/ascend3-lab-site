"""ReadBot: the reading tracker's Discord bot.

Runs on ascend3 next to the reading tool and talks to it over loopback
(the tool's /api/v1, past nginx and the gate, with READING_BOT_TOKEN).

- Every 30 s it reads new events and posts each `member.tagged` one in the
  reading channel, @mentioning the tagged person with a link to the paper.
- /reading slash commands answer queries: board, me, tagged, mustreads.

Settings, in ~/.config/ascend-tools/reading-bot.env (chmod 600):
    DISCORD_TOKEN=...            the bot's token from the Discord developer portal
    READING_BOT_GUILD_ID=...     the server, so slash commands appear at once
    READING_BOT_CHANNEL=useful-papers   channel name or id to post in
The API token is read from the reading tool's own env file, so it lives in
one place. The tool's port is read from the lab-tools runner's status.json.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks

import messages

HOME = Path.home()
BOT_ENV = HOME / ".config/ascend-tools/reading-bot.env"
TOOL_ENV = HOME / ".config/ascend-tools/tools/reading.env"
STATUS = HOME / ".local/state/ascend-tools/status.json"
CURSOR = HOME / ".local/state/ascend-tools/reading-bot.cursor"

log = logging.getLogger("readbot")


def read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


class Api:
    """The reading tool's bot API on loopback."""

    def __init__(self, session: aiohttp.ClientSession, token: str):
        self.session, self.token = session, token

    def base(self) -> str:
        # Read every call: the runner keeps a tool's port, but this costs nothing.
        port = json.loads(STATUS.read_text())["tools"]["reading"]["port"]
        return f"http://127.0.0.1:{port}/api/v1"

    async def get(self, path: str, **params) -> dict:
        async with self.session.get(self.base() + path, params=params, headers={"Authorization": f"Bearer {self.token}"}, timeout=aiohttp.ClientTimeout(total=10)) as r:
            r.raise_for_status()
            return await r.json()


def load_cursor() -> Optional[int]:
    try:
        return int(CURSOR.read_text().strip())
    except (FileNotFoundError, ValueError):
        return None


def save_cursor(value: int) -> None:
    CURSOR.parent.mkdir(parents=True, exist_ok=True)
    tmp = CURSOR.with_suffix(".tmp")
    tmp.write_text(str(value))
    tmp.replace(CURSOR)


class ReadBot(discord.Client):
    def __init__(self, guild_id: int, channel: str, api_token: str):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.guild = discord.Object(id=guild_id)
        self.channel_ref = channel
        self.api_token = api_token
        self.api: Optional[Api] = None

    async def setup_hook(self) -> None:
        self.api = Api(aiohttp.ClientSession(), self.api_token)
        self.tree.add_command(reading, guild=self.guild)
        await self.tree.sync(guild=self.guild)
        self.poll.start()

    def channel(self) -> Optional[discord.TextChannel]:
        g = self.get_guild(self.guild.id)
        if not g:
            return None
        ref = self.channel_ref.lstrip("#")
        return g.get_channel(int(ref)) if ref.isdigit() else discord.utils.get(g.text_channels, name=ref)

    @tasks.loop(seconds=30)
    async def poll(self) -> None:
        try:
            cursor = load_cursor()
            if cursor is None:
                # First start: begin from now, don't replay the history.
                latest = await self.api.get("/events", after=0, limit=500)
                while latest["events"]:
                    latest = await self.api.get("/events", after=latest["next"], limit=500)
                save_cursor(latest["next"])
                log.info("starting at event %s", latest["next"])
                return
            got = await self.api.get("/events", after=cursor, limit=100)
            channel = self.channel()
            for event in got["events"]:
                if event["type"] == "member.tagged":
                    if not channel:
                        log.error("channel %r not found; leaving events queued", self.channel_ref)
                        return
                    await channel.send(messages.tagged(event), allowed_mentions=discord.AllowedMentions(users=True, everyone=False, roles=False))
                save_cursor(event["id"])  # after each one, so a crash never posts twice
        except Exception:
            log.exception("poll failed; will retry")

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.wait_until_ready()


reading = app_commands.Group(name="reading", description="The lab reading tracker")


async def _answer(interaction: discord.Interaction, make) -> None:
    await interaction.response.defer(thinking=True)
    try:
        text = await make(interaction.client.api)
    except Exception:
        log.exception("query failed")
        text = "The reading tracker didn't answer. Try again in a minute."
    await interaction.followup.send(text, allowed_mentions=discord.AllowedMentions.none())


@reading.command(name="board", description="The leaderboard")
@app_commands.choices(period=[app_commands.Choice(name="This week", value="week"), app_commands.Choice(name="All time", value="all")])
async def board(interaction: discord.Interaction, period: str = "week"):
    await _answer(interaction, lambda api: _board(api, period))


async def _board(api: Api, period: str) -> str:
    return messages.board(await api.get("/leaderboard", period=period))


async def _member(api: Api, discord_id: int) -> Optional[dict]:
    found = messages.find_member((await api.get("/members"))["members"], discord_id)
    return await api.get(f"/members/{found['id']}") if found else None


@reading.command(name="me", description="Altitude, streak and goal: yours, or someone else's")
@app_commands.describe(person="Someone else to look up")
async def me(interaction: discord.Interaction, person: Optional[discord.Member] = None):
    async def make(api):
        m = await _member(api, (person or interaction.user).id)
        return messages.stats(m) if m else messages.NOT_LINKED
    await _answer(interaction, make)


@reading.command(name="tagged", description="Papers you've been tagged on and haven't read yet")
async def tagged(interaction: discord.Interaction):
    async def make(api):
        m = await _member(api, interaction.user.id)
        return messages.waiting(m) if m else messages.NOT_LINKED
    await _answer(interaction, make)


@reading.command(name="mustreads", description="The lab's must-read papers")
async def mustreads(interaction: discord.Interaction):
    await _answer(interaction, lambda api: _mustreads(api))


async def _mustreads(api: Api) -> str:
    return messages.mustreads(await api.get("/mustreads"))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    env = read_env(BOT_ENV)
    api_token = read_env(TOOL_ENV).get("READING_BOT_TOKEN", "")
    missing = [k for k in ("DISCORD_TOKEN", "READING_BOT_GUILD_ID", "READING_BOT_CHANNEL") if not env.get(k)] + ([] if api_token else ["READING_BOT_TOKEN (in tools/reading.env)"])
    if missing:
        raise SystemExit(f"Not set: {', '.join(missing)}. See reading-bot/README.md.")
    bot = ReadBot(int(env["READING_BOT_GUILD_ID"]), env["READING_BOT_CHANNEL"], api_token)
    bot.run(env["DISCORD_TOKEN"], log_handler=None)


if __name__ == "__main__":
    main()
