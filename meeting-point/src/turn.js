// Talks to Cloudflare: TURN use from its analytics, and new TURN credentials.
import { LIMITS } from "./config.js";

const GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql";
const ACCOUNT_ID = /^[0-9a-f]{32}$/;

function isSetUp(env) {
  return Boolean(env.TURN_KEY_ID && env.TURN_KEY_API_TOKEN && env.CF_ANALYTICS_TOKEN && ACCOUNT_ID.test(env.CF_ACCOUNT_ID ?? ""));
}

async function call(url, token, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`Cloudflare answered ${res.status}`);
  return res.json();
}

// Cloudflare allows only a few hundred analytics queries every 5 minutes, so
// the answer is shared by every app connect in this isolate for a minute.
const CACHE_MS = 60_000;
const TOP_PCS = 100;
let cached = null;

export function forgetCachedUsage() {
  cached = null;
}

// TURN bytes sent by the whole project this month and today, and today's
// biggest users by PC id. The account id was checked against a strict pattern
// and today is made by the Worker, so they are safe to put into the query.
async function accountUsage(env, today) {
  if (cached?.today === today && Date.now() - cached.at < CACHE_MS) return cached.usage;
  const month = `${today.slice(0, 8)}01`;
  const sum = "{ sum { egressBytes } }";
  const query = `{ viewer { accounts(filter: { accountTag: "${env.CF_ACCOUNT_ID}" }) {
    month: callsTurnUsageAdaptiveGroups(limit: 1, filter: { date_geq: "${month}", date_leq: "${today}" }) ${sum}
    day: callsTurnUsageAdaptiveGroups(limit: 1, filter: { date_geq: "${today}", date_leq: "${today}" }) ${sum}
    top: callsTurnUsageAdaptiveGroups(limit: ${TOP_PCS}, filter: { date_geq: "${today}", date_leq: "${today}" }, orderBy: [sum_egressBytes_DESC]) { dimensions { customIdentifier } sum { egressBytes } }
  } } }`;
  const { data, errors } = await call(GRAPHQL_URL, env.CF_ANALYTICS_TOKEN, { query });
  const account = data?.viewer?.accounts?.[0];
  if (errors?.length || !account) throw new Error("No TURN usage in Cloudflare's answer");
  const bytes = (row) => Number(row?.sum?.egressBytes ?? 0);
  const top = account.top ?? [];
  const usage = {
    month: bytes(account.month?.[0]),
    day: bytes(account.day?.[0]),
    byPc: new Map(top.map((row) => [row.dimensions?.customIdentifier, bytes(row)])),
    // A PC missing from a full list used at most as much as the last one in it.
    notListed: top.length >= TOP_PCS ? bytes(top.at(-1)) : 0,
  };
  cached = { today, at: Date.now(), usage };
  return usage;
}

async function mint(env, pcId) {
  const url = `https://rtc.live.cloudflare.com/v1/turn/keys/${encodeURIComponent(env.TURN_KEY_ID)}/credentials/generate-ice-servers`;
  const { iceServers } = await call(url, env.TURN_KEY_API_TOKEN, { ttl: LIMITS.turnTtlSeconds, customIdentifier: pcId });
  if (!Array.isArray(iceServers)) throw new Error("No ICE servers in Cloudflare's answer");
  return iceServers;
}

// The ICE servers for one app session, and this PC's TURN use (null when unknown).
// Anything unclear gives STUN only, so the project never pays for TURN by mistake.
export async function iceServersFor(env, pcId, today) {
  const stunOnly = [{ urls: LIMITS.stunUrls }];
  if (!isSetUp(env)) return { iceServers: stunOnly, turnBytes: null };
  try {
    const used = await accountUsage(env, today);
    const pcBytes = used.byPc.get(pcId) ?? used.notListed;
    if (pcBytes >= LIMITS.turnBytesPerDay || used.day >= LIMITS.turnBytesPerDayAll || used.month >= LIMITS.turnBytesPerMonth) {
      return { iceServers: stunOnly, turnBytes: pcBytes };
    }
    return { iceServers: await mint(env, pcId), turnBytes: pcBytes };
  } catch {
    return { iceServers: stunOnly, turnBytes: null };
  }
}
