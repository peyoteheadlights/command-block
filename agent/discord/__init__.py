"""The Discord bot built into the agent.

client.py talks to Discord (our own small client, ADR 0003) and is only
imported once a bot token is set. bot.py is the bot itself and holds one
object for each part of its work: answers.py (commands and buttons),
chat.py (the chat bridge), posts.py (messages kept up to date) and roles.py
(roles it gives). commands.py lists every command and button; the
...commands.py files beside it do the work. links.py has the Linked
accounts; layout.py, the Discord servers' channels, roles and Discord role
grants. Only client.py imports httpx or websockets for Discord.
"""
