import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "../src/config.js";
import { fake, stubCloudflare, TURN_SERVERS } from "./fake-cloudflare.js";
import { appPath, connect, connectAgent, newPc } from "./helpers.js";

const STUN_ONLY = [{ urls: LIMITS.stunUrls }];

beforeEach(() => stubCloudflare());
afterEach(() => vi.restoreAllMocks());

async function welcomeFor(pc) {
  const app = await connect(appPath(pc.pcId));
  return app.next();
}

describe("TURN credentials", () => {
  it("asks Cloudflare for short-lived credentials tagged with the PC id", async () => {
    const pc = newPc();
    await connectAgent(pc);
    expect((await welcomeFor(pc)).iceServers).toEqual(TURN_SERVERS);
    expect(fake.minted).toEqual([
      {
        auth: "Bearer test-turn-token",
        body: { ttl: LIMITS.turnTtlSeconds, customIdentifier: pc.pcId },
      },
    ]);
  });

  it("reads this PC's TURN use for today and the account's use this month", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-04T10:00:00Z"));
    const pc = newPc();
    await connectAgent(pc);
    await welcomeFor(pc);
    vi.useRealTimers();
    const [{ auth, query }] = fake.queries;
    expect(auth).toBe("Bearer test-analytics-token");
    expect(query).toContain('accountTag: "0123456789abcdef0123456789abcdef"');
    expect(query).toContain(`customIdentifier: "${pc.pcId}"`);
    expect(query).toContain('date_geq: "2026-12-04"');
    expect(query).toContain('date_geq: "2026-12-01"');
  });

  it("gives only STUN once the PC used its TURN share for the day", async () => {
    const pc = newPc();
    const agent = await connectAgent(pc);
    fake.pcBytes = LIMITS.turnBytesPerDay;
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
    expect(fake.minted).toEqual([]);
    expect(await agent.next()).toMatchObject({
      type: "usage",
      turn: { level: "paused", usedBytes: LIMITS.turnBytesPerDay, limitBytes: LIMITS.turnBytesPerDay },
    });
  });

  it("warns the agent once at 80% of the TURN share", async () => {
    const pc = newPc();
    const agent = await connectAgent(pc);
    fake.pcBytes = Math.ceil(LIMITS.turnBytesPerDay * LIMITS.warnAt) - 1;
    await welcomeFor(pc);
    fake.pcBytes += 1;
    expect((await welcomeFor(pc)).iceServers).toEqual(TURN_SERVERS);
    expect(await agent.next()).toMatchObject({ type: "usage", turn: { level: "warn" } });
    await welcomeFor(pc);
    expect(agent.pending()).toBe(0);
  });

  it("gives only STUN once the whole account is near Cloudflare's free month", async () => {
    const pc = newPc();
    await connectAgent(pc);
    fake.monthBytes = LIMITS.turnBytesPerMonth;
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
    expect(fake.minted).toEqual([]);
  });

  it("gives only STUN when Cloudflare doesn't answer", async () => {
    const pc = newPc();
    await connectAgent(pc);
    fake.down = true;
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
  });

  it("gives only STUN when TURN isn't set up", async () => {
    const pc = newPc();
    await connectAgent(pc);
    await runInDurableObject(env.PC.get(env.PC.idFromName(pc.pcId)), (room) => {
      room.env = { ...room.env, TURN_KEY_API_TOKEN: undefined };
    });
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
    expect(fake.queries).toEqual([]);
  });
});
