import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "../src/config.js";
import { fake, stubCloudflare, TURN_SERVERS } from "./fake-cloudflare.js";
import { appPath, connect, connectApp, connectAgent, newPc, settle } from "./helpers.js";

beforeEach(() => stubCloudflare());
afterEach(() => vi.useRealTimers() && vi.restoreAllMocks());

async function pcWithAgent() {
  const pc = newPc();
  return { ...pc, agent: await connectAgent(pc) };
}

async function openApp(pcId) {
  const app = await connectApp(pcId);
  const welcome = await app.next();
  return { app, welcome };
}

describe("offer swap", () => {
  it("refuses an app key the PC never listed", async () => {
    const app = await connectApp(newPc().pcId);
    expect(await app.next()).toEqual({ type: "unknown_app" });
    expect(await app.closed()).toMatchObject({ code: 4003 });
  });

  it("refuses an app key the agent took off its list", async () => {
    const pc = await pcWithAgent();
    pc.agent.send({ type: "keys", hashes: [] });
    await settle();
    const app = await connectApp(pc.pcId);
    expect(await app.next()).toEqual({ type: "unknown_app" });
    expect(fake.minted).toEqual([]);
  });

  it("lets in an app key the agent listed, and only that one", async () => {
    const other = "a".repeat(64);
    const pc = newPc();
    const agent = await connectAgent(pc, [other]);
    const app = await connectApp(pc.pcId, { Authorization: `Bearer ${other}` });
    expect((await app.next()).type).toBe("welcome");
    expect(await (await connectApp(pc.pcId)).next()).toEqual({ type: "unknown_app" });
    agent.ws.close();
  });

  it("refuses an app with no key or a badly shaped one before its room", async () => {
    const { pcId } = newPc();
    for (const auth of [undefined, "Bearer short", "Bearer " + "A".repeat(64), "Basic " + "a".repeat(64)]) {
      const { res } = await connect(appPath(pcId), auth ? { Authorization: auth } : {});
      expect(res.status, String(auth)).toBe(401);
    }
  });

  it("closes an agent that sends a bad key list", async () => {
    for (const hashes of ["x", ["short"], Array(LIMITS.appKeys + 1).fill("a".repeat(64))]) {
      const pc = await pcWithAgent();
      pc.agent.send({ type: "keys", hashes });
      expect(await pc.agent.closed(), JSON.stringify(hashes).slice(0, 20)).toMatchObject({ code: 1008 });
    }
  });

  it("tells the app when the PC isn't connected", async () => {
    const pc = await pcWithAgent();
    pc.agent.ws.close();
    await settle();
    const app = await connectApp(pc.pcId);
    expect(await app.next()).toEqual({ type: "offline" });
    expect(await app.closed()).toMatchObject({ code: 4004 });
  });

  it("tells the app when its agent has gone", async () => {
    const pc = await pcWithAgent();
    pc.agent.ws.close();
    await settle();
    const app = await connectApp(pc.pcId);
    expect(await app.next()).toEqual({ type: "offline" });
  });

  it("welcomes the app with a session and ICE servers", async () => {
    const pc = await pcWithAgent();
    const { welcome } = await openApp(pc.pcId);
    expect(welcome.type).toBe("welcome");
    expect(welcome.session).toMatch(/^[0-9a-f]{32}$/);
    expect(welcome.iceServers).toEqual(TURN_SERVERS);
  });

  it("passes the offer to the agent and the answer back to the right app only", async () => {
    const pc = await pcWithAgent();
    const one = await openApp(pc.pcId);
    const two = await openApp(pc.pcId);

    one.app.send({ type: "offer", sdp: "v=0 offer", session: "spoofed", iceServers: [] });
    const offer = await pc.agent.next();
    expect(offer).toEqual({
      type: "offer",
      sdp: "v=0 offer",
      session: one.welcome.session,
      iceServers: TURN_SERVERS,
    });

    pc.agent.send({ type: "answer", session: one.welcome.session, sdp: "v=0 answer", signature: "sig" });
    expect(await one.app.next()).toEqual({
      type: "answer",
      session: one.welcome.session,
      sdp: "v=0 answer",
      signature: "sig",
    });
    one.app.send({ type: "candidate", candidate: "candidate:1 1 udp 1 192.0.2.7 50000 typ srflx", iceServers: [] });
    const candidate = await pc.agent.next();
    expect(candidate).toMatchObject({ type: "candidate", session: one.welcome.session });
    expect(candidate).not.toHaveProperty("iceServers");
    await settle();
    expect(two.app.pending()).toBe(0);
  });

  it("drops agent messages for a session that is gone or made up", async () => {
    const pc = await pcWithAgent();
    pc.agent.send({ type: "answer", session: "f".repeat(32), sdp: "x" });
    pc.agent.send({ type: "answer", session: "not-a-session", sdp: "x" });
    await settle();
    const { app } = await openApp(pc.pcId);
    expect(app.pending()).toBe(0);
  });

  it("closes an app that sends a type it doesn't allow, bad JSON or too much", async () => {
    const pc = await pcWithAgent();
    for (const [bad, code] of [
      [{ type: "answer", sdp: "x" }, 1008],
      [{ type: "usage" }, 1008],
      ["not json", 1008],
      ["[1,2]", 1008],
      [JSON.stringify({ type: "offer", sdp: "x".repeat(LIMITS.maxMessageBytes) }), 1009],
      // Fewer characters than the limit, but more bytes.
      [JSON.stringify({ type: "offer", sdp: "€".repeat(LIMITS.maxMessageBytes / 2) }), 1009],
    ]) {
      const { app } = await openApp(pc.pcId);
      app.send(bad);
      expect(await app.closed(), JSON.stringify(bad).slice(0, 40)).toMatchObject({ code });
    }
    const { app } = await openApp(pc.pcId);
    app.ws.send(new Uint8Array([1, 2, 3]));
    expect(await app.closed()).toMatchObject({ code: 1008 });
  });

  it("closes the agent if it sends a type it doesn't allow", async () => {
    const pc = await pcWithAgent();
    pc.agent.send({ type: "offer", session: "a".repeat(32), sdp: "x" });
    expect(await pc.agent.closed()).toMatchObject({ code: 1008 });
  });

  it("closes an app after too many messages", async () => {
    const pc = await pcWithAgent();
    const { app } = await openApp(pc.pcId);
    for (let i = 0; i <= LIMITS.appMessages; i++) app.send({ type: "candidate", candidate: `c${i}` });
    expect(await app.closed()).toMatchObject({ code: 4008 });
    let forwarded = 0;
    while ((await pc.agent.next())?.type === "candidate") forwarded++;
    expect(forwarded).toBe(LIMITS.appMessages);
  });

  it("closes an app socket that is too old", async () => {
    const pc = await pcWithAgent();
    const { app } = await openApp(pc.pcId);
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.now() + (LIMITS.appSeconds + 1) * 1000);
    app.send({ type: "candidate", candidate: "late" });
    expect(await app.closed()).toMatchObject({ code: 4008 });
  });

  it("closes old app sockets when a new app connects", async () => {
    const pc = await pcWithAgent();
    const { app: old } = await openApp(pc.pcId);
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.now() + (LIMITS.appSeconds + 1) * 1000);
    const { welcome } = await openApp(pc.pcId);
    expect(welcome.type).toBe("welcome");
    expect(await old.closed()).toMatchObject({ code: 4008 });
  });

  it("says busy when too many apps are connecting at once", async () => {
    const pc = await pcWithAgent();
    for (let i = 0; i < LIMITS.appSockets; i++) expect((await openApp(pc.pcId)).welcome.type).toBe("welcome");
    const extra = await connectApp(pc.pcId);
    expect(await extra.next()).toEqual({ type: "busy" });
    expect(await extra.closed()).toMatchObject({ code: 4009 });
  });

  it("counts and limits apps that connect at the same moment", async () => {
    const pc = await pcWithAgent();
    let release;
    fake.wait = new Promise((r) => (release = r));
    const tries = Array.from({ length: LIMITS.appSockets + 2 }, () => openApp(pc.pcId));
    await settle();
    release();
    const types = (await Promise.all(tries)).map((t) => t.welcome.type);
    expect(types.filter((t) => t === "welcome")).toHaveLength(LIMITS.appSockets);
    expect(types.filter((t) => t === "busy")).toHaveLength(2);
    const usage = await runInDurableObject(env.PC.get(env.PC.idFromName(pc.pcId)), (_, s) => s.storage.get("usage"));
    expect(usage.connections).toBe(LIMITS.appSockets);
  });

  it("passes bye both ways and ends the session", async () => {
    const pc = await pcWithAgent();
    const a = await openApp(pc.pcId);
    a.app.send({ type: "bye" });
    expect(await pc.agent.next()).toEqual({ type: "bye", session: a.welcome.session });
    expect(await a.app.closed()).toMatchObject({ code: 1000 });

    const b = await openApp(pc.pcId);
    pc.agent.send({ type: "bye", session: b.welcome.session });
    expect(await b.app.next()).toEqual({ type: "bye", session: b.welcome.session });
    expect(await b.app.closed()).toMatchObject({ code: 1000 });
    await settle();
    expect(pc.agent.pending()).toBe(0); // each session ends with one bye only
  });

  it("tells the agent when an app goes away", async () => {
    const pc = await pcWithAgent();
    const a = await openApp(pc.pcId);
    a.app.ws.close(1000);
    expect(await pc.agent.next()).toEqual({ type: "bye", session: a.welcome.session });
    expect(await a.app.closed()).toMatchObject({ code: 1000 });
  });

  it("tells the apps when the agent goes away", async () => {
    const pc = await pcWithAgent();
    const a = await openApp(pc.pcId);
    pc.agent.ws.close(1000);
    expect(await a.app.next()).toEqual({ type: "offline" });
    expect(await a.app.closed()).toMatchObject({ code: 4004 });
  });

  it("keeps the apps when the agent socket is only replaced", async () => {
    const pc = await pcWithAgent();
    const a = await openApp(pc.pcId);
    await connectAgent(pc);
    await settle();
    const open = await runInDurableObject(env.PC.get(env.PC.idFromName(pc.pcId)), (_, s) => s.getWebSockets("app").length);
    expect(open).toBe(1);
    expect(a.app.pending()).toBe(0);
  });
});
