// Models module: consolidated loop cards, model registry and providers.

describe("Models", () => {
  beforeEach(() => {
    cy.visit("/");
    cy.get(".stat", { timeout: 20000 }).should("have.length.at.least", 1);
    cy.get('.nav-item[data-view="models"]').click();
  });

  it("renders the three consolidated sections", () => {
    // Section titles are uppercased by CSS; the DOM text is title-case, so
    // match case-insensitively.
    cy.get("#view", { timeout: 20000 }).within(() => {
      cy.contains(/execution loops/i).should("exist");
      cy.contains(/model registry/i).should("exist");
      cy.contains(/providers/i).should("exist");
    });
  });

  it("lists the five execution loops", () => {
    cy.get("#view").should("contain.text", "linear");
    cy.get("#view").should("contain.text", "plan_review");
    cy.get("#view").should("contain.text", "swarm");
    cy.get("#view").should("contain.text", "supervisor");
    cy.get("#view").should("contain.text", "progressive");
  });
});
