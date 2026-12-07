import { env, exports } from "cloudflare:workers";
import { runDurableObjectAlarm, runInDurableObject } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import wranglerConfig from "../wrangler.jsonc?raw";
import indexSource from "../src/index.js?raw";
import turnSource from "../src/turn.js?raw";
import configSource from "../src/config.js?raw";
import { LIMITS } from "../src/config.js";
import { stubCloudflare } from "./fake-cloudflare.js";
import { agentPath, APP_KEY, connect, connectApp, connectAgent, newPc, settle, sha256 } from "./helpers.js";

beforeEach(() => stubCloudflare());
afterEach(() => vi.useRealTimers() && vi.restoreAllMocks());

const room = (pcId) => env.PC.get(env.PC.idFromName(pcId));

describe("keeps no IP addresses", () => {
  it("stores only the secret's hash and today's count after a full session", async () => {
    const pc = newPc();
    const agent = await connect(agentPath(pc.pcId), {
      Authorization: `Bearer ${pc.secret}`,
      "CF-Connecting-IP": "203.0.113.45",
      "X-Forwarded-For": "203.0.113.45",
    });
    await agent.next();
    agent.send({ type: "keys", hashes: [await sha256(APP_KEY)] });
    await settle();
    const app = await connectApp(pc.pcId, { "CF-Connecting-IP": "198.51.100.77" });
    const { session } = await app.next();
    app.send({ type: "offer", sdp: "c=IN IP4 198.51.100.77" });
    app.send({ type: "candidate", candidate: "candidate:1 1 udp 1 198.51.100.77 5000 typ srflx" });
    agent.send({ type: "answer", session, sdp: "c=IN IP4 203.0.113.45" });
    agent.send({ type: "candidate", session, candidate: "candidate:1 1 udp 1 203.0.113.45 6000 typ srflx" });
    await app.next();
    app.send({ type: "bye" });
    await settle();

    const saved = await runInDurableObject(room(pc.pcId), (_, s) => s.storage.list());
    expect([...saved.keys()].sort()).toEqual(["hash", "keys", "usage"]);
    const all = JSON.stringify([...saved]);
    for (const ip of ["203.0.113.45", "198.51.100.77"]) expect(all).not.toContain(ip);
  });

  it("doesn't hand the IP address on to the PC's room", async () => {
    const pc = newPc();
    let seen;
    const original = env.PC.get.bind(env.PC);
    vi.spyOn(env.PC, "get").mockImplementation((id) => {
      const stub = original(id);
      return { fetch: (req, init) => ((seen = new Headers(init?.headers ?? req.headers)), stub.fetch(req, init)) };
    });
    await exports.default.fetch(`https://meeting-point.test${agentPath(pc.pcId)}`, {
      headers: { Upgrade: "websocket", Authorization: `Bearer ${pc.secret}`, "CF-Connecting-IP": "203.0.113.9" },
    });
    // New-PC is only "yes", once the per-address count for new PCs allowed it.
    expect([...seen.keys()].sort()).toEqual(["authorization", "new-pc", "upgrade"]);
    expect(seen.get("new-pc")).toBe("yes");
  });

  it("counts new PCs per address in memory only", async () => {
    await connectAgent(newPc());
    const stored = await runInDurableObject(env.NEW_PCS.get(env.NEW_PCS.idFromName("all")), (_, s) => s.storage.list());
    expect(stored.size).toBe(0);
  });

  it("has logs turned off and logs nothing itself", () => {
    expect(wranglerConfig).toMatch(/"observability": \{ "enabled": false, "logs": \{ "enabled": false/);
    expect(wranglerConfig).toMatch(/"logpush": false/);
    for (const source of [indexSource, turnSource, configSource]) expect(source).not.toMatch(/console\./);
  });
});

describe("forgets a PC that stopped coming", () => {
  it("deletes everything for a PC not seen for the set number of days", async () => {
    const pc = newPc();
    const agent = await connectAgent(pc);
    await connectApp(pc.pcId);
    agent.ws.close();
    await settle();
    const alarmAt = await runInDurableObject(room(pc.pcId), (_, s) => s.storage.getAlarm());
    expect(alarmAt).toBeGreaterThanOrEqual(Date.now() + (LIMITS.forgetAfterDays * 86400 - 60) * 1000);
    expect(await runDurableObjectAlarm(room(pc.pcId))).toBe(true);
    const left = await runInDurableObject(room(pc.pcId), (_, s) => s.storage.list());
    expect(left.size).toBe(0);
    // A new agent with a different secret can now take the id: it was forgotten.
    expect((await connectAgent({ pcId: pc.pcId, secret: newPc().secret })).res.status).toBe(101);
  });

  it("counts the days from when the agent left, not when it connected", async () => {
    const pc = newPc();
    const agent = await connectAgent(pc);
    await runInDurableObject(room(pc.pcId), (_, s) => s.storage.setAlarm(Date.now() + 1000));
    agent.ws.close();
    await settle();
    const alarmAt = await runInDurableObject(room(pc.pcId), (_, s) => s.storage.getAlarm());
    expect(alarmAt).toBeGreaterThanOrEqual(Date.now() + (LIMITS.forgetAfterDays - 1) * 86400 * 1000);
  });

  it("keeps a PC whose agent is connected and checks again later", async () => {
    const pc = newPc();
    await connectAgent(pc);
    expect(await runDurableObjectAlarm(room(pc.pcId))).toBe(true);
    const kept = await runInDurableObject(room(pc.pcId), async (_, s) => [await s.storage.get("hash"), await s.storage.getAlarm()]);
    expect(kept[0]).toMatch(/^[0-9a-f]{64}$/);
    expect(kept[1]).toBeGreaterThan(Date.now());
  });
});
