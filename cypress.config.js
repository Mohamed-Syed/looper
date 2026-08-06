const { defineConfig } = require("cypress");

module.exports = defineConfig({
  e2e: {
    baseUrl: "http://127.0.0.1:8080",
    supportFile: "cypress/support/e2e.js",
    specPattern: "cypress/e2e/**/*.cy.js",
    // The console is an async SPA over a local FastAPI server; give the
    // first paint and the WS-driven re-renders room to breathe.
    defaultCommandTimeout: 15000,
    pageLoadTimeout: 30000,
    requestTimeout: 20000,
    video: false,
    screenshotOnRunFailure: true,
    retries: { runMode: 1, openMode: 0 },
  },
});
