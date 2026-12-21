// The portal end to end, signing in through Keycloak like a person (ADR 21). It runs in the
// sandbox image, which has Playwright and its browser: `npm run e2e` (needs the API, the
// portal and Keycloak running, and SFAI_KEYCLOAK_DEMO_PASSWORD).
const config = {
  testDir: ".",
  timeout: 60_000,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.PORTAL_URL ?? "http://localhost:13100",
    headless: true,
    screenshot: "only-on-failure",
  },
  outputDir: "/tmp/e2e-results",
};

export default config;
