import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "../src/config.js";
import { forgetCachedUsage } from "../src/turn.js";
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

  it("reads the account's TURN use this month and today, and today's biggest PCs", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-04T10:00:00Z"));
    const pc = newPc();
    await connectAgent(pc);
    await welcomeFor(pc);
    vi.useRealTimers();
    const [{ auth, query }] = fake.queries;
    expect(auth).toBe("Bearer test-analytics-token");
    expect(query).toContain('accountTag: "0123456789abcdef0123456789abcdef"');
    expect(query).toContain("dimensions { customIdentifier }");
    expect(query).toContain("orderBy: [sum_egressBytes_DESC]");
    expect(query).toContain('date_geq: "2026-12-04"');
    expect(query).toContain('date_geq: "2026-12-01"');
  });

  it("gives only STUN once the PC used its TURN share for the day", async () => {
    const pc = newPc();
    const agent = await connectAgent(pc);
    fake.byPc[pc.pcId] = LIMITS.turnBytesPerDay;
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
    fake.byPc[pc.pcId] = Math.ceil(LIMITS.turnBytesPerDay * LIMITS.warnAt) - 1;
    await welcomeFor(pc);
    expect(agent.pending()).toBe(0);
    fake.byPc[pc.pcId] += 1;
    forgetCachedUsage();
    expect((await welcomeFor(pc)).iceServers).toEqual(TURN_SERVERS);
    expect(await agent.next()).toMatchObject({ type: "usage", turn: { level: "warn" } });
    forgetCachedUsage();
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

  it("gives only STUN once the whole account used its TURN share for the day", async () => {
    const pc = newPc();
    await connectAgent(pc);
    fake.dayBytes = LIMITS.turnBytesPerDayAll;
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
    expect(fake.minted).toEqual([]);
  });

  it("counts a PC missing from a full top list as using as much as the last one", async () => {
    const pc = newPc();
    await connectAgent(pc);
    for (let i = 0; i < 100; i += 1) fake.byPc[`other${i}`] = LIMITS.turnBytesPerDay;
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
  });

  it("asks Cloudflare for usage at most once a minute", async () => {
    const pc = newPc();
    await connectAgent(pc);
    await welcomeFor(pc);
    await welcomeFor(pc);
    expect(fake.queries).toHaveLength(1);
    expect(fake.minted).toHaveLength(2);
  });

  it("gives only STUN when the usage answer has errors", async () => {
    const pc = newPc();
    await connectAgent(pc);
    fake.graphqlErrors = [{ message: "not allowed" }];
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
    expect(fake.minted).toEqual([]);
  });

  it("gives only STUN when making credentials fails", async () => {
    const pc = newPc();
    await connectAgent(pc);
    fake.mintDown = true;
    expect((await welcomeFor(pc)).iceServers).toEqual(STUN_ONLY);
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
