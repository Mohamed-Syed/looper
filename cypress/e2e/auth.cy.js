// End-to-end coverage of the sign-in page itself: the redirect from /, the
// branded login UI, wrong-credential handling, a real sign-in, the user row,
// and sign-out.
describe("Sign-in page", () => {
  it("bounces unauthenticated visits to /login and shows the branded page", () => {
    cy.clearCookies();
    cy.visit("/");
    cy.url().should("include", "/login");
    cy.contains("Looper").should("be.visible");
    cy.contains("AUTONOMOUS ENGINEERING").should("be.visible");
    cy.get("#username").should("be.visible");
    cy.get("#password").should("be.visible");
  });

  it("rejects wrong credentials with a clear error", () => {
    cy.clearCookies();
    cy.visit("/login");
    cy.get("#username").type("admin");
    cy.get("#password").type("definitely-wrong");
    cy.get("#submit").click();
    cy.get("#err").should("be.visible").and("not.be.empty");
    cy.url().should("include", "/login"); // still on the sign-in page
  });

  it("signs in with correct credentials and lands on the dashboard", () => {
    cy.clearCookies();
    cy.visit("/login");
    cy.get("#username").type(Cypress.env("LOOPER_USERNAME") || "admin");
    cy.get("#password").type(Cypress.env("LOOPER_PASSWORD") || "looper-e2e-test");
    cy.get("#submit").click();
    cy.url().should("not.include", "/login");
    cy.title().should("contain", "Looper");
    // the console shell loaded: brand + dashboard view
    cy.get(".brand-name").should("contain", "Looper");
    cy.get("#viewTitle").should("contain", "Dashboard");
    // the sidebar shows the signed-in operator
    cy.get("#userRow").should("be.visible");
    cy.get("#userName").should("not.be.empty");
  });

  it("signs out back to the login page", () => {
    cy.visit("/"); // already signed in via the global hook
    cy.get("#signOut").click();
    cy.url().should("include", "/login");
  });
});
