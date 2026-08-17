// CEO Agent module: UI renders, voice controls present, and a real chat
// round-trip gets a reply (this is the user-reported failure that was fixed:
// the CEO must answer, not hang).
//
// The chat round-trip needs a LIVE model/gateway. CI has no API keys by
// design, so it runs with --env E2E_LIVE_MODEL=0 and this spec is skipped
// there; locally it runs against your configured gateway (default: enabled).
// String() because Cypress coerces --env numeric strings to numbers.
const _liveModel = String(Cypress.env("E2E_LIVE_MODEL")) !== "0";
(_liveModel ? describe : describe.skip)("CEO Agent", () => {
  beforeEach(() => {
    cy.visit("/");
    cy.get(".stat", { timeout: 20000 }).should("have.length.at.least", 1);
    cy.get('.nav-item[data-view="ceo"]').click();
    cy.get("#cInput", { timeout: 20000 }).should("exist");
  });

  it("renders the chat UI with voice controls", () => {
    cy.get("#cSend").should("exist");
    cy.get("#ceoMic").should("exist").and("contain.text", "Speak");
    cy.get("#ceoVoice").should("exist");
    cy.get("#cThread").should("exist");
  });

  it("the CEO replies to a chat message (gateway round-trip)", () => {
    // Count existing assistant messages first — history persists across
    // sessions, so the test must observe an INCREASE, not mere presence
    // (the user's own message is also a .chat-msg, which would make a
    // naive presence assertion pass even if the CEO hung).
    cy.get("#cThread").then(($thread) => {
      const before = $thread.find(".chat-assistant").length;
      cy.get("#cInput").type("Say hi in one short line.");
      cy.get("#cSend").click();
      cy.get("#cThread .chat-assistant", { timeout: 120000 }).should(
        "have.length.greaterThan",
        before
      );
      // A failure would surface as .chat-error (friendly message).
      cy.get("#cThread .chat-error").should("not.exist");
      cy.get("#cThread .chat-assistant").last().invoke("text").should("not.be.empty");
    });
  });
});
