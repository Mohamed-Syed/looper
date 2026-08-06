// Monitor module: stat blocks and ApexCharts visualizations.

describe("Monitor", () => {
  beforeEach(() => {
    cy.visit("/");
    cy.get(".stat", { timeout: 20000 }).should("have.length.at.least", 1);
    cy.get('.nav-item[data-view="monitor"]').click();
  });

  it("renders the summary stats and at least one chart", () => {
    // Stat labels are uppercased by CSS; the DOM text is title-case.
    // ApexCharts 3.45 renders SVG (not canvas) — assert the chart wrapper.
    cy.get("#view", { timeout: 20000 }).should("contain.text", "Total tasks");
    cy.get("#view .apexcharts-canvas", { timeout: 25000 })
      .should("have.length.at.least", 1)
      .and("be.visible");
  });

  it("shows the live-agents section", () => {
    cy.get("#view").should("contain.text", "Live agents");
    cy.get("#view").should("contain.text", "Task distribution");
  });
});
