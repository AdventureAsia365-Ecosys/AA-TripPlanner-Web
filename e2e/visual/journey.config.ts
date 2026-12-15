// AA-1264 — Playwright config of the J1 journey (journey.spec.ts): the visual run's two viewports (1440 x 900 desktop,
// 390 x 844 touch phone). BASE_URL = the deployment to walk (the public host). The trip calls are mocked by the spec;
// the catalog pages are the deployment's own.
import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  testMatch: "journey.spec.ts",
  outputDir: "results/journey-output",
  fullyParallel: true,
  workers: 2,
  retries: 0,
  timeout: 180_000,
  reporter: [["list"]],
  use: {
    baseURL: process.env.BASE_URL,
    // Headless Chromium hides scrollbars, so a row that just fits here scrolls on a real screen (lesson S239).
    launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] },
    reducedMotion: "reduce",
    trace: "retain-on-failure",
    video: "off",
  },
  projects: [
    { name: "1440", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    {
      name: "390",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 390, height: 844 },
        deviceScaleFactor: 2,
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
});
