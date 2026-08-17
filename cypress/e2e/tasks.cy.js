// Tasks module: New Task card, execution-loop selector + animated diagrams,
// task-row modal and published-files collapse.

const LOOPS = {
  linear: { text: "Demand", hide: false },
  plan_review: { text: "Review Gate", hide: false },
  swarm: { text: "Worker", hide: false },
  supervisor: { text: "Supervise", hide: false },
  progressive: { text: "Milestone 1", hide: false },
};

describe("Tasks", () => {
  beforeEach(() => {
    cy.visit("/");
    cy.get(".stat", { timeout: 20000 }).should("have.length.at.least", 1);
    cy.get('.nav-item[data-view="tasks"]').click();
    cy.get("#sLoop", { timeout: 20000 }).should("exist");
  });

  it("New Task card renders with project, loop, description and submit", () => {
    cy.get("#sProject").should("exist");
    cy.get("#sDesc").should("exist");
    cy.get("#sSubmit").should("exist");
    cy.get("#sLoop option").first().invoke("text").should("match", /choose/i);
  });

  it("loop selector reveals the right animated diagram for every loop", () => {
    Object.entries(LOOPS).forEach(([id, { text }]) => {
      cy.get("#sLoop").select(id);
      cy.get("#loopDiagram")
        .should("be.visible")
        .invoke("text")
        .should("contain", text);
      cy.get("#loopDiagram .flow-stage").should("have.length.at.least", 2);
    });
    // "Please choose…" hides the panel again
    cy.get("#sLoop").select("");
    cy.get("#loopDiagram").should("not.be.visible");
  });

  it("opens the task modal from a row and toggles the published-files collapse", () => {
    // Data-dependent: the modal needs at least one task row. CI has no tasks
    // (the engine never runs there), so skip with a log instead of failing.
    // Locally, with real task data, this exercises the full modal.
    cy.get("body").then(($body) => {
      if ($body.find("#view [data-open]").length === 0) {
        cy.log("no task rows — skipping modal test (needs task data)");
        return;
      }
      cy.get("#view [data-open]").first().click();
      cy.get("#modal", { timeout: 25000 }).should("be.visible");
      cy.get("#modalBox h2").invoke("text").should("match", /^Task #/);
      // Published-files collapse is data-dependent (only when outputs exist).
      cy.get("#modalBox [data-collapse]").then(($head) => {
        if ($head.length === 0) {
          cy.log("no published files for this task — skipping collapse toggle");
          return;
        }
        // The body starts COLLAPSED (class hidden) — one click opens it.
        cy.wrap($head).click();
        cy.wrap($head).next().should("not.have.class", "hidden");
        cy.wrap($head).click();
        cy.wrap($head).next().should("have.class", "hidden");
      });
      cy.get("#modalBox .modal-close").click();
    });
  });

  it("status filter dropdown includes needs_input, checkout and publishing", () => {
    cy.get("#fStatus").select("needs_input");
    cy.get("#fStatus").should("have.value", "needs_input");
    cy.get("#fStatus").select("checkout");
    cy.get("#fStatus").should("have.value", "checkout");
    cy.get("#fStatus").select("publishing");
    cy.get("#fStatus").should("have.value", "publishing");
  });
});
