import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { stubCloudflare } from "./fake-cloudflare.js";
import { agentPath, appPath, connect, newPc } from "./helpers.js";

beforeEach(() => stubCloudflare());
afterEach(() => vi.restoreAllMocks());

// Matches "ratelimits" in wrangler.jsonc.
const PER_IP = 30;
const PER_PC = 20;
const AGENT_PER_IP = 10;

describe("rate limits", () => {
  it("slows down one IP address making many requests", async () => {
    const statuses = [];
    for (let i = 0; i <= PER_IP; i++) {
      const { res } = await connect(appPath(newPc().pcId), { "CF-Connecting-IP": "192.0.2.200" });
      statuses.push(res.status);
    }
    expect(statuses.slice(0, PER_IP).every((s) => s === 101)).toBe(true);
    expect(statuses.at(-1)).toBe(429);
  });

  it("slows down one IP address connecting many agents sooner", async () => {
    const statuses = [];
    for (let i = 0; i <= AGENT_PER_IP; i++) {
      const { pcId, secret } = newPc();
      const { res } = await connect(agentPath(pcId), { Authorization: `Bearer ${secret}`, "CF-Connecting-IP": "192.0.2.201" });
      statuses.push(res.status);
    }
    expect(statuses.slice(0, AGENT_PER_IP).every((s) => s === 101)).toBe(true);
    expect(statuses.at(-1)).toBe(429);
  });

  it("slows down many requests for one PC id", async () => {
    const { pcId } = newPc();
    const statuses = [];
    for (let i = 0; i <= PER_PC; i++) statuses.push((await connect(appPath(pcId))).res.status);
    expect(statuses.slice(0, PER_PC).every((s) => s === 101)).toBe(true);
    expect(statuses.at(-1)).toBe(429);
  });
});
