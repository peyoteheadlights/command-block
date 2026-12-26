// Every limit the meeting point uses, in one place.
const GB = 1024 ** 3;

export const LIMITS = {
  // App connections per PC per day (UTC). Each one costs a few of the
  // 100,000 requests a day that Cloudflare's free plan gives the whole project.
  connectionsPerDay: 300,
  // TURN relay traffic per PC per day (UTC), as Cloudflare counts it.
  turnBytesPerDay: 2 * GB,
  // TURN relay traffic for the whole project this month. Cloudflare gives
  // 1,000 GB a month free; stopping short keeps the project off the paid rate.
  turnBytesPerMonth: 900 * GB,
  // TURN relay traffic for the whole project today, so one bad day can't use
  // up the month.
  turnBytesPerDayAll: 30 * GB,
  // The owner hears about it when a PC reaches this share of a limit.
  warnAt: 0.8,
  // How long one set of TURN credentials works. Cloudflare ends the relay
  // when they run out, so this is how far a PC can go past its share before
  // the limits above stop it. The apps connect again for new ones.
  turnTtlSeconds: 900,
  stunUrls: ["stun:stun.cloudflare.com:3478"],
  // One app connection only swaps a few messages before going direct.
  maxMessageBytes: 16 * 1024,
  appMessages: 64,
  appSeconds: 120,
  appSockets: 8,
  // App keys one agent can list: its signed-in apps and moderators, its
  // other PCs, open invites and a pairing code.
  appKeys: 200,
  // New PC ids one address can make in a day (UTC). Each new PC can use TURN,
  // so made-up ones would eat into the project's share.
  newPcsPerIpPerDay: 5,
  // A PC whose agent hasn't connected for this long is forgotten.
  forgetAfterDays: 90,
};
