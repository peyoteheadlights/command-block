import { exports } from "cloudflare:workers";

const BASE32 = "abcdefghijklmnopqrstuvwxyz234567";
let ipCounter = 0;

// A fresh random PC id and secret, in the same shape the agent makes them.
export function newPc() {
  const bytes = crypto.getRandomValues(new Uint8Array(26));
  const pcId = [...bytes].map((b) => BASE32[b % 32]).join("");
  const raw = crypto.getRandomValues(new Uint8Array(32));
  const secret = btoa(String.fromCharCode(...raw)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return { pcId, secret };
}

// Each call looks like it comes from a different IP, so the per-IP limit
// doesn't get in the way of tests that are about something else.
export function nextIp() {
  ipCounter += 1;
  return `198.51.100.${ipCounter % 250}`;
}

export async function connect(path, headers = {}) {
  const res = await exports.default.fetch(`https://meeting-point.test${path}`, {
    headers: { Upgrade: "websocket", "CF-Connecting-IP": nextIp(), ...headers },
  });
  if (!res.webSocket) return { res };
  const ws = res.webSocket;
  const inbox = [];
  let wake = null;
  let closed;
  const closedPromise = new Promise((resolve) => {
    ws.addEventListener("close", (e) => {
      closed = { code: e.code, reason: e.reason };
      resolve(closed);
      wake?.();
    });
  });
  ws.addEventListener("message", (e) => {
    inbox.push(JSON.parse(e.data));
    wake?.();
  });
  ws.accept();
  return {
    res,
    ws,
    send: (msg) => ws.send(typeof msg === "string" ? msg : JSON.stringify(msg)),
    // The next message, or null if the socket closed first.
    async next() {
      while (inbox.length === 0 && !closed) await new Promise((r) => (wake = r));
      return inbox.shift() ?? null;
    },
    closed: () => closedPromise,
    pending: () => inbox.length,
  };
}

export const agentPath = (pcId) => `/v1/pc/${pcId}/agent`;
export const appPath = (pcId) => `/v1/pc/${pcId}/app`;

const hex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
export const sha256 = async (value) => hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));

// The app key every test app uses, and that every test agent lists.
export const APP_KEY = hex(crypto.getRandomValues(new Uint8Array(32)));

export const connectApp = (pcId, headers = {}) =>
  connect(appPath(pcId), { Authorization: `Bearer ${APP_KEY}`, ...headers });

export async function connectAgent({ pcId, secret }, keys = [APP_KEY]) {
  const agent = await connect(agentPath(pcId), { Authorization: `Bearer ${secret}` });
  if (agent.ws) {
    await agent.next(); // the usage message every agent gets first
    agent.send({ type: "keys", hashes: await Promise.all(keys.map(sha256)) });
    await settle();
  }
  return agent;
}

// Lets queued socket events run.
export const settle = () => new Promise((r) => setTimeout(r, 20));
