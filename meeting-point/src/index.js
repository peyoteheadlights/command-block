// The meeting point. The agent on each PC keeps one WebSocket open here, and
// an app that wants to reach that PC opens another. The meeting point passes
// their WebRTC offer, answer and candidates between them, hands out TURN
// credentials, and counts each PC's connections for the day. After that the
// app and the PC talk to each other directly (or through TURN), not through here.
//
// Each PC id gets its own Durable Object (a PcRoom). It stores only the hash
// of the PC's secret, the hashes of the app keys its agent accepts, and
// today's count: never IP addresses, offers or candidates.
//
// An app sends its app key (made from its sign-in, see agent/meetingpoint.py)
// and is only let in when the PC's agent listed that key, so nobody who just
// knows a PC id can use up its connections or get TURN logins.
import { DurableObject } from "cloudflare:workers";
import { LIMITS } from "./config.js";
import { iceServersFor } from "./turn.js";

const ROUTE = /^\/v1\/pc\/([^/]+)\/(agent|app)$/;
const PC_ID = /^[a-z2-7]{26}$/; // 128 random bits in base32
const SECRET = /^[A-Za-z0-9_-]{43}$/; // 256 random bits in base64url
const SESSION = /^[0-9a-f]{32}$/;
const APP_KEY = /^[0-9a-f]{64}$/; // an HMAC-SHA256 in hex, and its SHA-256 in the "keys" list
const APP_SENDS = new Set(["offer", "candidate", "bye"]);
const AGENT_SENDS = new Set(["answer", "candidate", "bye", "keys"]);
const DAY_MS = 86_400_000;

const text = (status, body) => new Response(body, { status });

export default {
  async fetch(request, env) {
    const match = new URL(request.url).pathname.match(ROUTE);
    if (!match) return text(404, "Not found");
    const [, pcId, role] = match;
    if (!PC_ID.test(pcId)) return text(400, "Bad PC id");
    if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket") return text(426, "WebSocket only");

    // Used for these checks and then dropped: never stored. NewPcs keeps a
    // count per address in memory for the day, to slow down made-up PCs.
    const ip = request.headers.get("CF-Connecting-IP") ?? "unknown";
    // Agents connect rarely, and a first connect stores a new PC, so they get a lower limit.
    const checks = [env.PER_IP.limit({ key: ip }), env.PER_PC.limit({ key: `${role}:${pcId}` })];
    if (role === "agent") checks.push(env.AGENT_PER_IP.limit({ key: ip }));
    const results = await Promise.all(checks);
    if (results.some((r) => !r.success)) return text(429, "Too many requests, try again in a minute");

    const bearer = request.headers.get("Authorization")?.match(/^Bearer (\S+)$/)?.[1];
    if (role === "agent" && !(bearer && SECRET.test(bearer))) return text(401, "Bad PC secret");
    if (role === "app" && !(bearer && APP_KEY.test(bearer))) return text(401, "Bad app key");
    const headers = new Headers({ Upgrade: "websocket", Authorization: `Bearer ${bearer}` });
    const room = env.PC.get(env.PC.idFromName(pcId));
    const url = `https://room/${role}?pc=${pcId}`;
    const res = await room.fetch(url, { headers });
    if (res.status !== 409) return res;
    // A PC id seen for the first time: only a few new PCs per address a day.
    if (!(await env.NEW_PCS.get(env.NEW_PCS.idFromName("all")).claim(ip))) {
      return text(429, "Too many new PCs from this address today");
    }
    headers.set("New-PC", "yes");
    return room.fetch(url, { headers });
  },
};

const utcDay = (ms) => new Date(ms).toISOString().slice(0, 10);
const nextReset = (ms) => new Date((Math.floor(ms / DAY_MS) + 1) * DAY_MS).toISOString();

function levelOf(used, limit) {
  if (used >= limit) return "paused";
  return used >= Math.ceil(limit * LIMITS.warnAt) ? "warn" : "ok";
}

async function sha256Hex(value) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function sameHash(a, b) {
  const enc = new TextEncoder();
  return a.length === b.length && crypto.subtle.timingSafeEqual(enc.encode(a), enc.encode(b));
}

function randomHex(bytes) {
  return [...crypto.getRandomValues(new Uint8Array(bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// Accepts a socket only to say one thing and close it.
function refuse(ctx, message, code, reason) {
  const [client, server] = Object.values(new WebSocketPair());
  ctx.acceptWebSocket(server, ["refused"]);
  server.send(JSON.stringify(message));
  server.close(code, reason);
  return new Response(null, { status: 101, webSocket: client });
}

export class PcRoom extends DurableObject {
  // Apps that passed the checks and are waiting on Cloudflare for ICE servers.
  joining = 0;

  async fetch(request) {
    const url = new URL(request.url);
    const pcId = url.searchParams.get("pc");
    return url.pathname === "/agent" ? this.agentJoins(request, pcId) : this.appJoins(request, pcId);
  }

  agent() {
    return this.ctx.getWebSockets("agent").find((ws) => ws.readyState === WebSocket.OPEN);
  }

  async agentJoins(request, pcId) {
    const secret = request.headers.get("Authorization").slice("Bearer ".length);
    const hash = await sha256Hex(secret);
    const saved = await this.ctx.storage.get("hash");
    if (saved === undefined) {
      // First time this PC id is seen: it belongs to whoever holds this
      // secret, once the Worker has counted it as a new PC.
      if (request.headers.get("New-PC") !== "yes") return text(409, "New PC");
      await this.ctx.storage.put("hash", hash);
    } else if (!sameHash(saved, hash)) {
      return text(401, "Wrong PC secret");
    }

    const [client, server] = Object.values(new WebSocketPair());
    const old = this.ctx.getWebSockets("agent");
    this.ctx.acceptWebSocket(server, ["agent"]);
    for (const ws of old) ws.close(4000, "Replaced by a newer connection");
    await this.forgetLater();

    const usage = await this.todaysUsage();
    server.send(JSON.stringify(this.usageMessage(usage, null)));
    return new Response(null, { status: 101, webSocket: client });
  }

  async appJoins(request, pcId) {
    const key = request.headers.get("Authorization").slice("Bearer ".length);
    const keys = (await this.ctx.storage.get("keys")) ?? [];
    if (!keys.includes(await sha256Hex(key))) {
      return refuse(this.ctx, { type: "unknown_app" }, 4003, "This PC doesn't know this app");
    }
    const agent = this.agent();
    if (!agent) return refuse(this.ctx, { type: "offline" }, 4004, "PC not connected");

    let usage = await this.todaysUsage();
    if (usage.connections >= LIMITS.connectionsPerDay) {
      return refuse(this.ctx, { type: "paused", until: nextReset(Date.now()) }, 4029, "Daily limit reached");
    }
    const apps = this.ctx.getWebSockets("app").filter((ws) => {
      if (!this.tooOld(ws)) return true;
      this.endApp(ws, 4008, "Took too long");
      return false;
    });
    if (apps.length + this.joining >= LIMITS.appSockets) {
      return refuse(this.ctx, { type: "busy" }, 4009, "Too many apps connecting");
    }

    // Counted before waiting on Cloudflare: other apps can connect during the wait.
    usage.connections += 1;
    await this.ctx.storage.put("usage", usage);
    this.joining += 1;
    let ice;
    try {
      ice = await iceServersFor(this.env, pcId, usage.day);
    } finally {
      this.joining -= 1;
    }
    const { iceServers, turnBytes } = ice;
    if (!this.agent()) return refuse(this.ctx, { type: "offline" }, 4004, "PC not connected");

    // Read again: apps that connected during the wait changed the count.
    usage = await this.todaysUsage();
    const message = this.usageMessage(usage, turnBytes);
    const changed = message.connections.level !== usage.sent.connections ||
      (message.turn && message.turn.level !== usage.sent.turn);
    if (changed) {
      usage.sent = { connections: message.connections.level, turn: message.turn?.level ?? usage.sent.turn };
      await this.ctx.storage.put("usage", usage);
      this.agent()?.send(JSON.stringify(message));
    }

    const session = randomHex(16);
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, ["app", `s:${session}`]);
    server.serializeAttachment({ session, since: Date.now(), messages: 0, iceServers });
    server.send(JSON.stringify({ type: "welcome", session, iceServers }));
    return new Response(null, { status: 101, webSocket: client });
  }

  async todaysUsage() {
    const day = utcDay(Date.now());
    const saved = await this.ctx.storage.get("usage");
    if (saved?.day === day) return saved;
    // Yesterday's levels are kept, so the agent hears when a pause is over.
    return { day, connections: 0, sent: saved?.sent ?? { connections: "ok", turn: "ok" } };
  }

  // Sets the alarm that forgets this PC, unless it is already about that far away.
  async forgetLater() {
    const at = Date.now() + LIMITS.forgetAfterDays * DAY_MS;
    const set = await this.ctx.storage.getAlarm();
    if (set === null || set < at - DAY_MS) await this.ctx.storage.setAlarm(at);
  }

  usageMessage(usage, turnBytes) {
    const used = usage.connections;
    const limit = LIMITS.connectionsPerDay;
    const turnLimit = LIMITS.turnBytesPerDay;
    return {
      type: "usage",
      connections: { level: levelOf(used, limit), used, limit },
      turn: turnBytes === null ? null : { level: levelOf(turnBytes, turnLimit), usedBytes: turnBytes, limitBytes: turnLimit },
      resetAt: nextReset(Date.now()),
    };
  }

  tooOld(ws) {
    return Date.now() - ws.deserializeAttachment().since > LIMITS.appSeconds * 1000;
  }

  // Closes an app socket from this side. The agent hears bye only from here,
  // not again when the socket finishes closing.
  endApp(ws, code, reason, tellAgent = true) {
    const state = ws.deserializeAttachment();
    ws.serializeAttachment({ ...state, session: null });
    ws.close(code, reason);
    if (tellAgent) this.agent()?.send(JSON.stringify({ type: "bye", session: state.session }));
  }

  async webSocketMessage(ws, data) {
    const tags = this.ctx.getTags(ws);
    if (tags.includes("refused")) return;
    const isAgent = tags.includes("agent");
    if (typeof data !== "string") {
      return isAgent ? ws.close(1008, "Text only") : this.endApp(ws, 1008, "Text only");
    }
    if (new TextEncoder().encode(data).length > LIMITS.maxMessageBytes) {
      return isAgent ? ws.close(1009, "Message too big") : this.endApp(ws, 1009, "Message too big");
    }
    let message;
    try {
      message = JSON.parse(data);
    } catch {
      message = null;
    }
    const allowed = isAgent ? AGENT_SENDS : APP_SENDS;
    if (!message || typeof message !== "object" || Array.isArray(message) || !allowed.has(message.type)) {
      return isAgent ? ws.close(1008, "Message not allowed") : this.endApp(ws, 1008, "Message not allowed");
    }
    return isAgent ? this.fromAgent(ws, message, data) : this.fromApp(ws, message);
  }

  async fromAgent(ws, message, data) {
    if (message.type === "keys") {
      const { hashes } = message;
      if (!Array.isArray(hashes) || hashes.length > LIMITS.appKeys || !hashes.every((h) => typeof h === "string" && APP_KEY.test(h))) {
        return ws.close(1008, "Bad keys");
      }
      return this.ctx.storage.put("keys", hashes);
    }
    if (typeof message.session !== "string" || !SESSION.test(message.session)) return;
    const app = this.ctx.getWebSockets(`s:${message.session}`)[0];
    if (!app || app.readyState !== WebSocket.OPEN) return; // that app has gone already
    app.send(data);
    if (message.type === "bye") this.endApp(app, 1000, "Bye", false);
  }

  fromApp(ws, message) {
    const state = ws.deserializeAttachment();
    if (state.messages >= LIMITS.appMessages || this.tooOld(ws)) return this.endApp(ws, 4008, "Took too long");
    state.messages += 1;
    ws.serializeAttachment(state);

    const agent = this.agent();
    if (!agent) {
      ws.send(JSON.stringify({ type: "offline" }));
      return ws.close(4004, "PC not connected");
    }
    // The meeting point sets the session (and the agent's ICE servers), never the app.
    const out = { ...message, session: state.session };
    if (message.type === "offer") out.iceServers = state.iceServers;
    else delete out.iceServers;
    agent.send(JSON.stringify(out));
    if (message.type === "bye") this.endApp(ws, 1000, "Bye", false);
  }

  async webSocketClose(ws) {
    // Answers the close, so the other side sees it finish.
    if (ws.readyState !== WebSocket.CLOSED) ws.close(1000);
    const tags = this.ctx.getTags(ws);
    if (tags.includes("refused")) return;
    if (tags.includes("agent")) {
      if (this.agent()) return; // only replaced by a newer agent connection
      await this.forgetLater();
      for (const app of this.ctx.getWebSockets("app")) {
        if (app.readyState !== WebSocket.OPEN) continue;
        app.send(JSON.stringify({ type: "offline" }));
        app.close(4004, "PC not connected");
      }
      return;
    }
    const { session } = ws.deserializeAttachment() ?? {};
    if (session) this.agent()?.send(JSON.stringify({ type: "bye", session }));
  }

  async webSocketError(ws) {
    await this.webSocketClose(ws);
  }

  async alarm() {
    if (this.agent()) {
      await this.ctx.storage.setAlarm(Date.now() + LIMITS.forgetAfterDays * DAY_MS);
    } else {
      await this.ctx.storage.deleteAll();
    }
  }
}

// Counts new PC ids per address for today, in memory only: never written to
// storage, and gone when Cloudflare unloads it, which only makes it more lenient.
export class NewPcs extends DurableObject {
  day = "";
  counts = new Map();

  claim(ip) {
    const today = utcDay(Date.now());
    if (today !== this.day || this.counts.size >= 100_000) {
      this.day = today;
      this.counts.clear();
    }
    const used = this.counts.get(ip) ?? 0;
    if (used >= LIMITS.newPcsPerIpPerDay) return false;
    this.counts.set(ip, used + 1);
    return true;
  }
}
