"""Join protection (Technical help: the join flood guard), for Java servers.

In plain words: with Join protection on, the server is started on
127.0.0.1 with a private port (``--port``), and the guard takes the
server's own port. Every player connects to the guard first. It reads only
the first packets (the handshake, a server list ping or Login Start, never
anything after) and then passes the bytes straight through.

Before passing a player on, it checks:

  * limits per address (IPv6 counted per /64): open connections, pings a
    second, one login every 4 seconds, 5 seconds to say hello. 5 limit
    breaks in 10 minutes block the address for 1 hour, doubling to 24
    hours. Blocks the owner adds stay until removed.
  * a burst of names it has never seen: "known players only" for 5
    minutes, or in a server's first 7 days and in Launch mode, Slow mode,
    where new names get in at a set rate through the Join queue.
  * optionally, only addresses from the home network and Tailscale.

The real player address reaches the server by PROXY protocol v2, only once
the type's add-on and its setting are seen on disk (``proxy_addon``).
Without it the server sees 127.0.0.1 for everyone, so ``prevent-proxy-
connections`` is turned off for the run and "ban-ip" goes to the guard.

It fails open: a check that throws lets that player through, a guard that
stops is started again within seconds, a port it can't take means the
server starts direct. Each sends an alert. The same listener answers for a
slept server when "Start when someone joins" is on.

``rules.py`` is the plain logic, ``packets.py`` reads the bytes,
``listener.py`` is one server's port, ``server.py`` is what the guard reads
and changes on a server, and ``guard.py`` owns the guard's thread and talks
to the rest of the agent. The rest of the agent imports from here only.
"""

from .guard import GuardHub
from .packets import varint
from .rules import LIMIT_KEYS, PRESETS, address_key
from .server import set_up

__all__ = ["LIMIT_KEYS", "PRESETS", "GuardHub", "address_key", "set_up", "varint"]
