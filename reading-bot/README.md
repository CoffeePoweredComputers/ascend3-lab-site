# ReadBot

The reading tracker's Discord bot (`tools/reading/`). It runs on ascend3 as a
systemd `--user` service and reads the tool's bot API over loopback.

- **Tag notifications.** When someone tags a labmate on a paper, ReadBot posts
  in the reading channel (`#useful-papers`), @mentioning them, with links to
  the paper and to the tagger's reflection. People who haven't put their
  Discord ID in the tracker's Settings are named instead of pinged.
- **Queries** (replies are visible to the channel):

  | Command | Answer |
  | --- | --- |
  | `/reading board [This week \| All time]` | the leaderboard |
  | `/reading me [person]` | altitude, peak, streak, goal, for you or someone else |
  | `/reading tagged` | papers you've been tagged on and haven't read |
  | `/reading mustreads` | the lab's must-reads |

It polls every 30 seconds and remembers the last event it handled in
`~/.local/state/ascend-tools/reading-bot.cursor`, so a restart never posts
twice. On its very first start it skips everything already in the log.

## Settings

`~/.config/ascend-tools/reading-bot.env`, `chmod 600`, never committed:

```
DISCORD_TOKEN=
READING_BOT_GUILD_ID=1367567616381550752
READING_BOT_CHANNEL=useful-papers
```

`READING_BOT_CHANNEL` is a channel name or id. The API token is read from the
reading tool's own `tools/reading.env` (`READING_BOT_TOKEN`).

## One-time setup

1. In the Discord developer portal, create an application (ReadBot), open
   **Bot**, and reset/copy its token into `DISCORD_TOKEN`. No privileged
   intents are needed.
2. Invite it: `https://discord.com/oauth2/authorize?client_id=<application id>&scope=bot+applications.commands&permissions=19456`
   (View Channels, Send Messages, Embed Links). Give it the server's **Bots**
   role.
3. Install and start it with the commands at the top of
   `deploy/ascend-reading-bot.service`.

## Tests

`python3 -m unittest discover -s reading-bot/tests` covers the message text.
No Discord and no network.
