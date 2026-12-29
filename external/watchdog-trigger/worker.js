// Starts the content watchdog from outside GitHub, so a morning on which GitHub's
// scheduler is hours late still gets a brew. Runs as a Cloudflare Worker on Cron
// Triggers. Setup, and how to tell it is alive: docs/MONITORING.md, layer 3.
//
// Needs one secret on the Worker: GH_DISPATCH_TOKEN, a fine-grained GitHub token
// for this repository only, with Actions: read and write.

const DISPATCH_URL =
  "https://api.github.com/repos/goodvibes413/boston-dans-hub/actions/workflows/content_watchdog.yml/dispatches";
const DISPATCH_BODY = { ref: "main" };

// Boston wall-clock times. Cloudflare crons are UTC only, so wrangler.toml fires at
// both the EST and the EDT hour of each slot and the off-season one stops here.
const ET_SLOTS = ["07:30", "09:00", "11:00"];

function etClock(ms) {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(new Date(ms));
}

export default {
  async scheduled(controller, env) {
    const clock = etClock(controller.scheduledTime);
    if (!ET_SLOTS.includes(clock)) {
      console.log(`${clock} ET is not a slot, nothing sent`);
      return;
    }
    if (!env.GH_DISPATCH_TOKEN) throw new Error("GH_DISPATCH_TOKEN is not set on this Worker");
    const res = await fetch(DISPATCH_URL, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "watchdog-trigger", // GitHub rejects API calls without one
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify(DISPATCH_BODY),
    });
    // Throwing is what marks the run as failed in Cloudflare's Cron Events.
    if (!res.ok) throw new Error(`GitHub answered ${res.status}: ${await res.text()}`);
    console.log(`${clock} ET: watchdog dispatched (${res.status})`);
  },
};
