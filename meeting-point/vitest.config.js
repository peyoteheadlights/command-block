import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [
    cloudflareTest({
      remoteBindings: false,
      wrangler: { configPath: "./wrangler.jsonc" },
      // Made-up values so the tests never touch a real Cloudflare account.
      miniflare: {
        bindings: {
          TURN_KEY_ID: "test-turn-key",
          TURN_KEY_API_TOKEN: "test-turn-token",
          CF_ACCOUNT_ID: "0123456789abcdef0123456789abcdef",
          CF_ANALYTICS_TOKEN: "test-analytics-token",
        },
      },
    }),
  ],
});
