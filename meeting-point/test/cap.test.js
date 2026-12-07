import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "../src/config.js";
import { stubCloudflare } from "./fake-cloudflare.js";
import { appPath, connect, connectAgent, newPc } from "./helpers.js";

const LIMIT = LIMITS.connectionsPerDay;
const WARN = Math.ceil(LIMIT * LIMITS.warnAt);

beforeEach(() => {
  stubCloudflare();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-04T21:30:00Z"));
});
afterEach(() => vi.useRealTimers() && vi.restoreAllMocks());

const room = (pcId) => env.PC.get(env.PC.idFromName(pcId));

// Starts the day as if `used` app connections already happened.
async function pcUsed(used, day = "2026-12-04") {
  const pc = newPc();
  await connectAgent(pc);
  await runInDurableObject(room(pc.pcId), (_, s) =>
    s.storage.put("usage", { day, connections: used, sent: { connections: "ok", turn: "ok" } }),
  );
  return { ...pc, agent: await connectAgent(pc) };
}

async function appConnect(pcId) {
  const app = await connect(appPath(pcId));
  const first = await app.next();
  app.ws.close();
  return first;
}

describe("daily connection cap", () => {
  it("doesn't warn below 80%", async () => {
    const pc = await pcUsed(WARN - 2);
    expect((await appConnect(pc.pcId)).type).toBe("welcome");
    expect((await pc.agent.next()).type).toBe("bye");
  });

  it("warns the agent once when 80% is reached", async () => {
    const pc = await pcUsed(WARN - 1);
    expect((await appConnect(pc.pcId)).type).toBe("welcome");
    expect(await pc.agent.next()).toEqual({
      type: "usage",
      connections: { level: "warn", used: WARN, limit: LIMIT },
      turn: { level: "ok", usedBytes: 0, limitBytes: LIMITS.turnBytesPerDay },
      resetAt: "2026-12-05T00:00:00.000Z",
    });
    expect((await pc.agent.next()).type).toBe("bye");
    await appConnect(pc.pcId);
    expect((await pc.agent.next()).type).toBe("bye");
  });

  it("pauses new app connections at 100% until the next 00:00 UTC", async () => {
    const pc = await pcUsed(LIMIT - 1);
    expect((await appConnect(pc.pcId)).type).toBe("welcome");
    expect(await pc.agent.next()).toMatchObject({
      type: "usage",
      connections: { level: "paused", used: LIMIT },
    });
    const app = await connect(appPath(pc.pcId));
    expect(await app.next()).toEqual({ type: "paused", until: "2026-12-05T00:00:00.000Z" });
    expect(await app.closed()).toMatchObject({ code: 4029 });
  });

  it("starts again the next day", async () => {
    const pc = await pcUsed(LIMIT, "2026-12-03");
    expect((await appConnect(pc.pcId)).type).toBe("welcome");
    const usage = await runInDurableObject(room(pc.pcId), (_, s) => s.storage.get("usage"));
    expect(usage).toMatchObject({ day: "2026-12-04", connections: 1 });
  });

  it("tells a connected agent when yesterday's pause is over", async () => {
    const pc = await pcUsed(0);
    await runInDurableObject(room(pc.pcId), (_, s) =>
      s.storage.put("usage", { day: "2026-12-03", connections: LIMIT, sent: { connections: "paused", turn: "ok" } }),
    );
    expect((await appConnect(pc.pcId)).type).toBe("welcome");
    expect(await pc.agent.next()).toMatchObject({ type: "usage", connections: { level: "ok", used: 1 } });
  });

  it("tells a connecting agent where it stands", async () => {
    const pc = newPc();
    await connectAgent(pc);
    await runInDurableObject(room(pc.pcId), (_, s) =>
      s.storage.put("usage", { day: "2026-12-04", connections: LIMIT, sent: { connections: "paused", turn: "ok" } }),
    );
    const agent = await connect(`/v1/pc/${pc.pcId}/agent`, { Authorization: `Bearer ${pc.secret}` });
    expect(await agent.next()).toEqual({
      type: "usage",
      connections: { level: "paused", used: LIMIT, limit: LIMIT },
      turn: null,
      resetAt: "2026-12-05T00:00:00.000Z",
    });
  });
});
