// The meeting point. The agent on each PC keeps one WebSocket open here, and
// an app that wants to reach that PC opens another. The meeting point passes
// their WebRTC offer, answer and candidates between them, hands out TURN
// credentials, and counts each PC's connections for the day. After that the
// app and the PC talk to each other directly (or through TURN), not through here.
//
// Each PC id gets its own Durable Object (a PcRoom). It stores only the hash
// of the PC's secret and today's count: never IP addresses, offers or candidates.
import { DurableObject } from "cloudflare:workers";
import { LIMITS } from "./config.js";
import { iceServersFor } from "./turn.js";

const ROUTE = /^\/v1\/pc\/([^/]+)\/(agent|app)$/;
const PC_ID = /^[a-z2-7]{26}$/; // 128 random bits in base32
const SECRET = /^[A-Za-z0-9_-]{43}$/; // 256 random bits in base64url
const SESSION = /^[0-9a-f]{32}$/;
const APP_SENDS = new Set(["offer", "candidate", "bye"]);
const AGENT_SENDS = new Set(["answer", "candidate", "bye"]);
const DAY_MS = 86_400_000;

const text = (status, body) => new Response(body, { status });

export default {
  async fetch(request, env) {
    const match = new URL(request.url).pathname.match(ROUTE);
    if (!match) return text(404, "Not found");
    const [, pcId, role] = match;
    if (!PC_ID.test(pcId)) return text(400, "Bad PC id");
    if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket") return text(426, "WebSocket only");

    // Used for this one check and then dropped: never passed on or stored.
    const ip = request.headers.get("CF-Connecting-IP") ?? "unknown";
    const [byIp, byPc] = await Promise.all([
      env.PER_IP.limit({ key: ip }),
      env.PER_PC.limit({ key: `${role}:${pcId}` }),
    ]);
    if (!byIp.success || !byPc.success) return text(429, "Too many requests, try again in a minute");

    const headers = new Headers({ Upgrade: "websocket" });
    if (role === "agent") {
      const secret = request.headers.get("Authorization")?.match(/^Bearer (\S+)$/)?.[1];
      if (!secret || !SECRET.test(secret)) return text(401, "Bad PC secret");
      headers.set("Authorization", `Bearer ${secret}`);
    }
    const room = env.PC.get(env.PC.idFromName(pcId));
    return room.fetch(`https://room/${role}?pc=${pcId}`, { headers });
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
function refuse(message, code, reason) {
  const [client, server] = Object.values(new WebSocketPair());
  server.accept();
  server.send(JSON.stringify(message));
  server.close(code, reason);
  return new Response(null, { status: 101, webSocket: client });
}

export class PcRoom extends DurableObject {
  async fetch(request) {
    const url = new URL(request.url);
    const pcId = url.searchParams.get("pc");
    return url.pathname === "/agent" ? this.agentJoins(request, pcId) : this.appJoins(pcId);
  }

  agent() {
    return this.ctx.getWebSockets("agent").find((ws) => ws.readyState === WebSocket.OPEN);
  }

  async agentJoins(request, pcId) {
    const secret = request.headers.get("Authorization").slice("Bearer ".length);
    const hash = await sha256Hex(secret);
    const saved = await this.ctx.storage.get("hash");
    if (saved === undefined) {
      // First time this PC id is seen: it belongs to whoever holds this secret.
      await this.ctx.storage.put("hash", hash);
    } else if (!sameHash(saved, hash)) {
      return text(401, "Wrong PC secret");
    }

    const [client, server] = Object.values(new WebSocketPair());
    const old = this.ctx.getWebSockets("agent");
    this.ctx.acceptWebSocket(server, ["agent"]);
    for (const ws of old) ws.close(4000, "Replaced by a newer connection");
    await this.ctx.storage.setAlarm(Date.now() + LIMITS.forgetAfterDays * DAY_MS);

    const usage = await this.todaysUsage();
    server.send(JSON.stringify(this.usageMessage(usage, null)));
    return new Response(null, { status: 101, webSocket: client });
  }

  async appJoins(pcId) {
    const agent = this.agent();
    if (!agent) return refuse({ type: "offline" }, 4004, "PC not connected");

    const usage = await this.todaysUsage();
    if (usage.connections >= LIMITS.connectionsPerDay) {
      return refuse({ type: "paused", until: nextReset(Date.now()) }, 4029, "Daily limit reached");
    }
    const apps = this.ctx.getWebSockets("app").filter((ws) => {
      if (!this.tooOld(ws)) return true;
      this.endApp(ws, 4008, "Took too long");
      return false;
    });
    if (apps.length >= LIMITS.appSockets) return refuse({ type: "busy" }, 4009, "Too many apps connecting");

    // Counted and saved before waiting on Cloudflare, so two apps connecting
    // at the same moment can't both be counted as one.
    usage.connections += 1;
    await this.ctx.storage.put("usage", usage);

    const { iceServers, turnBytes } = await iceServersFor(this.env, pcId, usage.day);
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
    return { day, connections: 0, sent: { connections: "ok", turn: "ok" } };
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

  endApp(ws, code, reason) {
    const { session } = ws.deserializeAttachment();
    ws.close(code, reason);
    this.agent()?.send(JSON.stringify({ type: "bye", session }));
  }

  async webSocketMessage(ws, data) {
    const isAgent = this.ctx.getTags(ws).includes("agent");
    if (typeof data !== "string" || data.length > LIMITS.maxMessageBytes) {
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
    return isAgent ? this.fromAgent(message, data) : this.fromApp(ws, message);
  }

  fromAgent(message, data) {
    if (typeof message.session !== "string" || !SESSION.test(message.session)) return;
    const app = this.ctx.getWebSockets(`s:${message.session}`)[0];
    if (!app || app.readyState !== WebSocket.OPEN) return; // that app has gone already
    app.send(data);
    if (message.type === "bye") app.close(1000, "Bye");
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
    if (message.type === "bye") ws.close(1000, "Bye");
  }

  async webSocketClose(ws) {
    if (this.ctx.getTags(ws).includes("agent")) {
      if (this.agent()) return; // only replaced by a newer agent connection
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
