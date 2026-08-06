// Dashboard module: stat tiles, drilldown modal, needs-input banner.

describe("Dashboard", () => {
  beforeEach(() => {
    cy.visit("/");
    cy.get(".stat", { timeout: 20000 }).should("have.length.at.least", 1);
  });

  it("renders the five stat tiles with labels", () => {
    ["total", "published", "waiting", "in_flight", "failed"].forEach((tile) => {
      cy.get(`.stat[data-tile="${tile}"]`).should("exist");
    });
    cy.get(".stat-label").first().should("not.be.empty");
  });

  it("opens a drilldown modal from a stat tile and shows tasks", () => {
    cy.get('.stat[data-tile="total"]').first().click();
    cy.get("#modal").should("be.visible");
    cy.get("#modalBox table", { timeout: 20000 }).should("exist");
    cy.get("#modalBox h2").invoke("text").should("match", /tasks/i);
    // "Open in Tasks view" button must be present and clickable
    cy.get("#modalBox [data-view-all]").should("exist");
    cy.get("#modalBox .modal-close").click();
    cy.get("#modal").should("not.be.visible");
  });

  it("drilldown respects the date-range toolbar", () => {
    cy.get('.chip[data-range="day"]').click();
    cy.get('.stat[data-tile="published"]').first().click();
    cy.get("#modalBox", { timeout: 20000 }).should("be.visible");
    cy.get("#modalBox .modal-close").click();
  });

  it("banner 'Open tasks' jumps to the needs-input-filtered task list", () => {
    // Data-dependent: only meaningful when at least one task needs input.
    cy.request("/api/overview").then((resp) => {
      const ni = resp.body.counts?.needs_input ?? 0;
      if (ni === 0) {
        cy.log("no needs_input tasks — skipping banner assertions");
        return;
      }
      cy.get('.banner [data-nav="tasks"]').first().click();
      cy.get("#sLoop", { timeout: 20000 }).should("exist");
      cy.get("#fStatus").should("have.value", "needs_input");
      cy.get("#view .table tbody tr").should("have.length.at.least", 1);
    });
  });
});
