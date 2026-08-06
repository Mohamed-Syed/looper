// Cypress support — global cleanup. The app persists an auth token in
// localStorage only when WEB_AUTH_TOKEN is set server-side; clear it so
// every spec starts from the same state.
beforeEach(() => {
  cy.clearLocalStorage();
});

// Suppress expected noise: the console logs WS reconnect + favicon 404s.
Cypress.on("uncaught:exception", (err) => {
  // The WS onclose path schedules a reconnect — never a test failure.
  if (String(err.message).match(/WebSocket|ws down|reconnect/i)) return false;
  return true;
});
