import { env, exports } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { stubCloudflare } from "./fake-cloudflare.js";
import { agentPath, connect, connectAgent, newPc, settle } from "./helpers.js";

beforeEach(() => stubCloudflare());
afterEach(() => vi.restoreAllMocks());

const room = (pcId) => env.PC.get(env.PC.idFromName(pcId));

describe("agent connect", () => {
  it("refuses paths it doesn't know", async () => {
    const res = await exports.default.fetch("https://meeting-point.test/");
    expect(res.status).toBe(404);
  });

  it("refuses a PC id in the wrong shape", async () => {
    for (const bad of ["short", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxy1", "a".repeat(27)]) {
      const { res } = await connect(agentPath(bad), { Authorization: `Bearer ${newPc().secret}` });
      expect(res.status, bad).toBe(400);
    }
  });

  it("needs a WebSocket upgrade", async () => {
    const pc = newPc();
    const res = await exports.default.fetch(`https://meeting-point.test${agentPath(pc.pcId)}`, {
      headers: { Authorization: `Bearer ${pc.secret}` },
    });
    expect(res.status).toBe(426);
  });

  it("refuses a missing or badly shaped secret", async () => {
    const { pcId } = newPc();
    for (const auth of [undefined, "Bearer", "Bearer short", "Basic " + "a".repeat(43), "Bearer " + "!".repeat(43)]) {
      const { res } = await connect(agentPath(pcId), auth ? { Authorization: auth } : {});
      expect(res.status, String(auth)).toBe(401);
    }
  });

  it("registers a new PC on first connect and keeps only a hash of its secret", async () => {
    const pc = newPc();
    const agent = await connect(agentPath(pc.pcId), { Authorization: `Bearer ${pc.secret}` });
    expect(agent.res.status).toBe(101);
    expect(await agent.next()).toMatchObject({ type: "usage", connections: { used: 0 } });
    const saved = await runInDurableObject(room(pc.pcId), (_, state) => state.storage.list());
    expect([...saved.keys()]).toEqual(["hash"]);
    expect(saved.get("hash")).toMatch(/^[0-9a-f]{64}$/);
    expect(JSON.stringify([...saved])).not.toContain(pc.secret);
  });

  it("lets the same PC back in and refuses a wrong secret", async () => {
    const pc = newPc();
    (await connectAgent(pc)).ws.close();
    const again = await connectAgent(pc);
    expect(again.res.status).toBe(101);
    const wrong = await connect(agentPath(pc.pcId), { Authorization: `Bearer ${newPc().secret}` });
    expect(wrong.res.status).toBe(401);
    expect(wrong.ws).toBeUndefined();
  });

  it("replaces the old agent socket when the agent connects again", async () => {
    const pc = newPc();
    const first = await connectAgent(pc);
    const second = await connectAgent(pc);
    expect(await first.closed()).toMatchObject({ code: 4000 });
    await settle();
    const left = await runInDurableObject(room(pc.pcId), (_, state) => state.getWebSockets("agent").length);
    expect(left).toBe(1);
    second.ws.close();
  });
});
