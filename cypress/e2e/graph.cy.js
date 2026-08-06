// Knowledge Graph module: vis.js canvas renders the knowledge base.

describe("Knowledge Graph", () => {
  beforeEach(() => {
    cy.visit("/");
    cy.get(".stat", { timeout: 20000 }).should("have.length.at.least", 1);
    cy.get('.nav-item[data-view="graph"]').click();
    cy.get("#kgCanvas", { timeout: 20000 }).should("exist");
  });

  it("renders a vis.js canvas without the empty state", () => {
    cy.get("#kgCanvas canvas", { timeout: 25000 }).should("have.length.at.least", 1);
    cy.get("#kgCanvas").should("not.contain.text", "Nothing in the brain");
  });
});
