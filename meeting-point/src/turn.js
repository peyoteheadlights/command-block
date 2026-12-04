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

// TURN bytes sent today by this PC, and this month by the whole project.
// pcId and the account id were checked against strict patterns, so they are
// safe to put straight into the query.
async function turnUsage(env, pcId, today) {
  const month = `${today.slice(0, 8)}01`;
  const sum = "{ sum { egressBytes } }";
  const query = `{ viewer { accounts(filter: { accountTag: "${env.CF_ACCOUNT_ID}" }) {
    pc: callsTurnUsageAdaptiveGroups(limit: 1, filter: { date_geq: "${today}", date_leq: "${today}", customIdentifier: "${pcId}" }) ${sum}
    month: callsTurnUsageAdaptiveGroups(limit: 1, filter: { date_geq: "${month}", date_leq: "${today}" }) ${sum}
  } } }`;
  const { data, errors } = await call(GRAPHQL_URL, env.CF_ANALYTICS_TOKEN, { query });
  const account = data?.viewer?.accounts?.[0];
  if (errors?.length || !account) throw new Error("No TURN usage in Cloudflare's answer");
  const bytes = (rows) => Number(rows?.[0]?.sum?.egressBytes ?? 0);
  return { pc: bytes(account.pc), month: bytes(account.month) };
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
    const used = await turnUsage(env, pcId, today);
    if (used.pc >= LIMITS.turnBytesPerDay || used.month >= LIMITS.turnBytesPerMonth) {
      return { iceServers: stunOnly, turnBytes: used.pc };
    }
    return { iceServers: await mint(env, pcId), turnBytes: used.pc };
  } catch {
    return { iceServers: stunOnly, turnBytes: null };
  }
}
