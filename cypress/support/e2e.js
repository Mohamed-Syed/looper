// Cypress support — global cleanup + sign-in.
//
// The console is now fronted by the sign-in page. Every spec signs in once
// through the real login endpoint (fast, sets the session cookie), so the
// specs exercise the app; the dedicated auth.cy.js spec drives the actual
// login PAGE (redirect, wrong credentials, sign-out) end-to-end.
// Test-only credentials. The console under test must be started with values
// that match these fallbacks (e.g. LOOPER_USERNAME=admin
// LOOPER_PASSWORD=looper-e2e-test when launching `python -m webapp`).
// Deliberately NOT real credentials — never reuse a production password here.
const CREDS = {
  username: Cypress.env("LOOPER_USERNAME") || "admin",
  password: Cypress.env("LOOPER_PASSWORD") || "looper-e2e-test",
};

function signInViaApi() {
  cy.request({
    method: "POST",
    url: "/api/auth/login",
    body: CREDS,
    headers: { "Content-Type": "application/json" },
  }).then((res) => {
    expect(res.status).to.eq(200);
  });
}

beforeEach(() => {
  cy.clearLocalStorage();
  cy.clearCookies();
  signInViaApi();
});

// Suppress expected noise: the console logs WS reconnect + favicon 404s.
Cypress.on("uncaught:exception", (err) => {
  // The WS onclose path schedules a reconnect — never a test failure.
  if (String(err.message).match(/WebSocket|ws down|reconnect/i)) return false;
  return true;
});
