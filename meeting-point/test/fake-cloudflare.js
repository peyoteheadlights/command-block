import { vi } from "vitest";
import { forgetCachedUsage } from "../src/turn.js";

export const GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql";
export const MINT_URL =
  "https://rtc.live.cloudflare.com/v1/turn/keys/test-turn-key/credentials/generate-ice-servers";

export const TURN_SERVERS = [
  { urls: ["stun:stun.cloudflare.com:3478"] },
  { urls: ["turn:turn.cloudflare.com:3478?transport=udp"], username: "user-1", credential: "pass-1" },
];

// Stands in for Cloudflare's TURN and analytics APIs, so tests never go online.
export const fake = {};

export function stubCloudflare() {
  forgetCachedUsage();
  Object.assign(fake, {
    byPc: {}, // TURN bytes per PC id today
    dayBytes: 0, // the whole account today
    monthBytes: 0, // the whole account this month
    down: false, // every Cloudflare call fails
    mintDown: false, // only making credentials fails
    graphqlErrors: null, // analytics answers 200 with these errors
    wait: null, // a promise every Cloudflare call waits for, to keep apps connecting
    minted: [],
    queries: [],
  });
  const realFetch = globalThis.fetch;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const request = new Request(input, init);
    const url = request.url;
    // Anything that isn't a Cloudflare API call (like the test calling the Worker) goes through.
    if (url !== GRAPHQL_URL && !url.startsWith("https://rtc.live.cloudflare.com/")) return realFetch(input, init);
    await fake.wait;
    const auth = request.headers.get("Authorization");
    const body = request.method === "POST" ? await request.text() : "";
    if (fake.down) return new Response("unavailable", { status: 503 });
    if (url === GRAPHQL_URL) {
      fake.queries.push({ auth, query: JSON.parse(body).query });
      const row = (bytes) => [{ sum: { egressBytes: bytes } }];
      const top = Object.entries(fake.byPc)
        .sort(([, a], [, b]) => b - a)
        .map(([customIdentifier, bytes]) => ({ dimensions: { customIdentifier }, sum: { egressBytes: bytes } }));
      return Response.json({
        data: { viewer: { accounts: [{ month: row(fake.monthBytes), day: row(fake.dayBytes), top }] } },
        errors: fake.graphqlErrors,
      });
    }
    if (url === MINT_URL && request.method === "POST") {
      if (fake.mintDown) return new Response("unavailable", { status: 503 });
      fake.minted.push({ auth, body: JSON.parse(body) });
      return Response.json({ iceServers: TURN_SERVERS }, { status: 201 });
    }
    throw new Error(`Unexpected request to ${url}`);
  });
}
