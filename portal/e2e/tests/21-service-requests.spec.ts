import type { Locator, Page } from "@playwright/test";

import { REQUEST_CLIENTS, USERS } from "../support/seed";
import { expect, pageAs, test } from "../support/fixtures";
import { expectToast, main } from "../support/ui";

/** A PNR no other request has: 6 capital letters and digits. */
function uniquePnr(): string {
  return `${Date.now().toString(36).slice(-4)}${Math.floor(Math.random() * 1296).toString(36).padStart(2, "0")}`.toUpperCase();
}

// The e2e stack has no object storage (its endpoint is 127.0.0.1:9). Stand in
// for it, so the payment evidence upload succeeds, and count the uploads: the
// file must go up only when the request is submitted, and only if it is valid.
const uploads: string[] = [];
async function fakeStorage(page: Page) {
  await page.route("http://127.0.0.1:9/**", (route) => {
    if (route.request().method() === "PUT") uploads.push(route.request().url());
    return route.fulfill({
      status: 200,
      headers: {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, PUT",
        "Access-Control-Allow-Headers": "*",
      },
    });
  });
}

const PDF = { name: "receipt.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 e2e receipt") };

function field(scope: Locator, label: string | RegExp) {
  return scope.getByLabel(typeof label === "string" ? new RegExp(`^${label}`) : label);
}

type Ticket = {
  passenger?: string;
  pnr: string;
  selling: string;
  cost: string;
  route?: string;
};

const continueButton = (page: Page) => main(page).getByRole("button", { name: "Continue" });

async function expectStep(page: Page, label: string) {
  await expect(main(page).getByRole("heading", { level: 2, name: label })).toBeVisible();
}

/** Step 1: cash or credit (choosing moves on to the client step). */
async function start(page: Page, type: "Cash" | "Credit") {
  await page.goto("/service-requests/requests/new");
  await main(page).getByRole("radio", { name: new RegExp(`^${type}`) }).click();
  await expectStep(page, "Client");
}

async function chooseClient(page: Page, clientName: string) {
  await main(page).getByRole("textbox", { name: "Search credit clients" }).fill(clientName);
  await main(page).getByRole("button", { name: new RegExp(`^${clientName}`) }).click();
  await expect(main(page).getByRole("button", { name: "Change" })).toBeVisible();
}

/** Steps 3 and 4: passengers and flight, then pricing. */
async function fillFlightAndPricing(page: Page, ticket: Ticket) {
  const body = main(page);
  await expectStep(page, "Passengers & flight");
  await body.getByRole("textbox", { name: "Passenger 1" }).fill(ticket.passenger ?? "OKAFOR/NGOZI MRS");
  await field(body, /^Airline \*/).fill("AIR PEACE");
  await field(body, "PNR").fill(ticket.pnr);
  await field(body, "Departure date").fill("2026-12-20");
  await field(body, "Route").fill(ticket.route ?? "los-abv");
  await field(body, "Vendor").fill("INCEL/KIU");
  await continueButton(page).click();
  await expectStep(page, "Pricing");
  await field(body, "Selling price").fill(ticket.selling);
  await field(body, "Cost price").fill(ticket.cost);
  await continueButton(page).click();
  await expectStep(page, "Payment");
}

async function startCashTicket(page: Page, ticket: Ticket) {
  await fakeStorage(page);
  await start(page, "Cash");
  await field(main(page), "Client name").fill("AFRIWINGS");
  await continueButton(page).click();
  await fillFlightAndPricing(page, ticket);
  await field(main(page), "Amount received").fill(ticket.selling);
  const before = uploads.length;
  await page.locator("#ticket-evidence").setInputFiles(PDF);
  await expect(main(page).getByText("receipt.pdf")).toBeVisible();
  await expect(main(page).getByText(/uploaded when you submit/)).toBeVisible();
  await continueButton(page).click();
  await expectStep(page, "Review & submit");
  expect(uploads.length).toBe(before); // choosing a file uploads nothing
}

async function submitCash(page: Page, ticket: Ticket) {
  await startCashTicket(page, ticket);
  await main(page).getByRole("button", { name: "Submit request" }).click();
  await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
}

/** Submits an over-limit credit request and returns its page's URL. */
async function submitOverLimit(page: Page, pnr: string) {
  await start(page, "Credit");
  await chooseClient(page, REQUEST_CLIENTS.tight.name);
  await continueButton(page).click();
  await fillFlightAndPricing(page, { pnr, selling: "150000", cost: "140000" });
  await expect(main(page).getByText(/over its credit limit/)).toBeVisible();
  await continueButton(page).click();
  await main(page).getByRole("button", { name: "Submit for approval" }).click();
  await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
  await expect(main(page).getByText("Pending first approval")).toBeVisible();
  return page.url();
}

test.describe("service requests for a submitter", () => {
  test.use({ role: "peer" });

  test("shows the Requests and Clients parts, without Approvals", async ({ page }) => {
    await page.goto("/service-requests");
    await expect(page).toHaveURL("/service-requests/requests");
    const nav = main(page).getByRole("navigation", { name: "Service Requests" });
    await expect(nav.getByRole("link")).toHaveText(["Requests", "Clients"]);
    await page.goto("/service-requests/approvals");
    await expect(page).not.toHaveURL(/approvals/);
  });

  test("checks each step before moving on", async ({ page }) => {
    await start(page, "Cash");
    const body = main(page);
    await continueButton(page).click();
    await expect(body.getByText("Client name is required.")).toBeVisible();
    await field(body, "Client name").fill("AFRIWINGS");
    await continueButton(page).click();

    await expectStep(page, "Passengers & flight");
    await continueButton(page).click();
    await expect(body.getByText("Add at least one passenger.")).toBeVisible();
    await expect(body.getByText("Airline is required.")).toBeVisible();
    await body.getByRole("textbox", { name: "Passenger 1" }).fill("OKAFOR/NGOZI MRS");
    await field(body, /^Airline \*/).fill("AIR PEACE");
    await field(body, "PNR").fill("AB");
    await field(body, "Departure date").fill("2026-12-20");
    await field(body, "Route").fill("LOS ABV X");
    await field(body, "Vendor").fill("INCEL/KIU");
    await continueButton(page).click();
    await expect(body.getByText("PNR must be 5 to 8 letters and numbers, e.g. AB3ZKB.")).toBeVisible();
    await expect(body.getByText(/Route must be airport codes separated by hyphens/)).toBeVisible();
    await field(body, "PNR").fill(uniquePnr());
    await field(body, "Route").fill("los-abv");
    await continueButton(page).click();

    await expectStep(page, "Pricing");
    await field(body, "Selling price").fill("100000");
    await field(body, "Cost price").fill("120000");
    await continueButton(page).click();
    await expect(body.getByText("Selling price is below the cost price.")).toBeVisible();
    await field(body, "Cost price").fill("90000");
    await continueButton(page).click();

    await expectStep(page, "Payment");
    await field(body, "Amount received").fill("90000");
    await continueButton(page).click();
    await expect(body.getByText(/Cash requests must be paid in full/)).toBeVisible();
    await expect(body.getByText("Attach the payment evidence (an image or a PDF).").first()).toBeVisible();
  });

  test("goes back a step, by button, by the browser and by the step list, keeping what was typed", async ({ page }) => {
    const pnr = uniquePnr();
    await start(page, "Cash");
    await field(main(page), "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    await expectStep(page, "Passengers & flight");
    await field(main(page), "PNR").fill(pnr);

    await main(page).getByRole("button", { name: "Back" }).click();
    await expectStep(page, "Client");
    await expect(field(main(page), "Client name")).toHaveValue("AFRIWINGS");

    await continueButton(page).click();
    await expect(field(main(page), "PNR")).toHaveValue(pnr);
    await page.goBack();
    await expectStep(page, "Client");
    await page.goForward();
    await expectStep(page, "Passengers & flight");

    const steps = main(page).getByRole("navigation", { name: "Request steps" });
    await steps.getByRole("button", { name: /Payment type/ }).click();
    await expectStep(page, "Payment type");
    await expect(main(page).getByRole("radio", { name: /^Cash/ })).toHaveAttribute("aria-checked", "true");
  });

  test("submits a cash ticket after a review, then marks it completed", async ({ page }) => {
    const pnr = uniquePnr();
    await startCashTicket(page, { pnr, selling: "149300", cost: "146300", passenger: "STELLA CHIZENA ENOCK" });
    const body = main(page);
    await expect(body.getByText(pnr)).toBeVisible();
    await expect(body.getByText("receipt.pdf")).toBeVisible();
    await expect(page.getByRole("complementary", { name: "Request summary" })).toContainText(
      "[TICKET] Client: [AFRIWINGS_STELLA CHIZENA ENOCK | Amount: ₦149,300]",
    );
    // Choosing the file did not upload it; submitting does, once.
    const before = uploads.length;
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    expect(uploads.length).toBe(before + 1);
    expect(uploads[uploads.length - 1]).toContain("/service-request-evidence/");

    await expect(body.getByRole("heading", { level: 1 })).toHaveText(
      "[TICKET] Client: [AFRIWINGS_STELLA CHIZENA ENOCK | Amount: ₦149,300]",
    );
    await expect(body.getByText(/^TKT-\d{4}-\d{5}$/)).toBeVisible();
    await expect(body.getByText("Submitted", { exact: true })).toBeVisible();
    await expect(body.getByText("₦3,000.00")).toBeVisible();
    await expect(body.getByRole("button", { name: "receipt.pdf" })).toBeVisible();
    await expect(body.getByText(`${USERS.peer.name} submitted the request`)).toBeVisible();

    await body.getByRole("button", { name: "Mark ticket issued" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Mark ticket issued" }).click();
    await expectToast(page, "Ticket marked issued.");
    await expect(body.getByText("Completed", { exact: true })).toBeVisible();
    await expect(body.getByRole("button", { name: "Cancel request" })).toHaveCount(0);
  });

  test("sends you back to the step with the problem when the server refuses", async ({ page }) => {
    const pnr = uniquePnr();
    await submitCash(page, { pnr, selling: "50000", cost: "45000" });
    await startCashTicket(page, { pnr, selling: "50000", cost: "45000" });
    const before = uploads.length;
    await main(page).getByRole("button", { name: "Submit request" }).click();
    await expectStep(page, "Passengers & flight");
    // The check failed, so the file was never uploaded.
    expect(uploads.length).toBe(before);
    await expect(main(page).getByText("Another request already uses this PNR.")).toBeVisible();
    await expect(main(page).getByText(/The request was not submitted/)).toBeVisible();
  });

  test("asks to confirm a request with no profit", async ({ page }) => {
    await startCashTicket(page, { pnr: uniquePnr(), selling: "60000", cost: "60000" });
    const body = main(page);
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(body.getByText("Confirm that there is no profit on this transaction.")).toBeVisible();
    await body.getByRole("checkbox").check();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
  });

  test("works out the cost from the discount for an affiliate", async ({ page }) => {
    await start(page, "Cash");
    const body = main(page);
    await body.getByRole("radio", { name: "Affiliate" }).click();
    await expect(body.getByText(/Affiliate tickets need the full discount section/)).toBeVisible();
    await field(body, "Affiliate name").fill("DEGENIUSTRAVELS");
    await continueButton(page).click();
    await body.getByRole("textbox", { name: "Passenger 1" }).fill("AKINWALE/DAMILARE");
    await field(body, /^Airline \*/).fill("ENUGU AIR");
    await field(body, "PNR").fill(uniquePnr());
    await field(body, "Departure date").fill("2026-12-20");
    await field(body, "Route").fill("ABV-LOS");
    await field(body, "Vendor").fill("INCEL/ENUGU PLATFORM");
    await continueButton(page).click();

    await expectStep(page, "Pricing");
    await expect(body.getByText("Required for affiliates")).toBeVisible();
    await continueButton(page).click();
    await expect(body.getByText("Published fare is required.")).toBeVisible();
    await field(body, "Published fare").fill("1000000");
    await field(body, "Net commission").fill("200000");
    await field(body, "Commission given").fill("50000");
    await expect(body.getByText("₦150,000.00").first()).toBeVisible(); // balance commission
    await expect(body.getByText("₦950,000.00").first()).toBeVisible(); // cost price, locked
    await expect(body.getByRole("textbox", { name: /^Cost price/ })).toHaveCount(0);
  });

  test("puts a credit ticket on the client's balance, and gives it back on cancelling", async ({ page }) => {
    await start(page, "Credit");
    await chooseClient(page, REQUEST_CLIENTS.roomy.name);
    await continueButton(page).click();
    await fillFlightAndPricing(page, { pnr: uniquePnr(), selling: "250000", cost: "240000" });
    const body = main(page);
    await expect(body.getByText(/Within the credit limit/)).toBeVisible();
    await continueButton(page).click();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    await expect(body.getByText("The client's credit when the request was submitted.")).toBeVisible();
    await expect(body.getByText("Submitted", { exact: true })).toBeVisible();
    const reference = (await body.getByText(/^TKT-\d{4}-\d{5}$/).textContent()) ?? "";

    await body.getByRole("button", { name: "Cancel request" }).click();
    const dialog = page.getByRole("dialog", { name: "Cancel this request" });
    await expect(dialog.getByText(/the amount goes back to the client's balance/)).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel request" }).click();
    await expect(dialog.getByText("Give a reason.")).toBeVisible();
    await dialog.getByRole("textbox", { name: "Reason" }).fill("Client changed the date");
    await dialog.getByRole("button", { name: "Cancel request" }).click();
    await expect(body.getByText("Cancelled", { exact: true })).toBeVisible();
    await expect(body.getByText("Client changed the date").first()).toBeVisible();

    await body.getByRole("link", { name: "Open the client" }).click();
    await expect(main(page).getByText(`changed its balance: ${reference} cancelled`)).toBeVisible();
    await expect(main(page).getByText(`changed its balance: ${reference} submitted`)).toBeVisible();
  });
});

test.describe("over-limit credit requests", () => {
  test.use({ role: "peer" });

  test("need a first approval and then the ED's", async ({ page, browser }) => {
    const url = await submitOverLimit(page, uniquePnr());

    // A viewer sees it but cannot approve.
    const viewer = await pageAs(browser, "staff");
    await viewer.goto(url);
    await expect(main(viewer).getByText("Waiting for the first approval")).toBeVisible();
    await expect(main(viewer).getByRole("button", { name: /approval/ })).toHaveCount(0);
    await viewer.context().close();

    // The Logistics supervisor finds it under Approvals and gives the first approval.
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto("/service-requests/approvals");
    const nav = main(supervisor).getByRole("navigation", { name: "Service Requests" });
    await expect(nav.getByRole("link", { name: /Approvals/ })).toContainText(/\d/);
    await supervisor.goto(url);
    await main(supervisor).getByRole("button", { name: "Give first approval" }).click();
    const firstDialog = supervisor.getByRole("dialog", { name: "Give the first approval?" });
    await expect(firstDialog).toContainText(REQUEST_CLIENTS.tight.name);
    await firstDialog.getByRole("button", { name: "Give first approval" }).click();
    await expect(main(supervisor).getByText("Waiting for the ED's final approval")).toBeVisible();
    await expect(main(supervisor).getByRole("button", { name: /approval/ })).toHaveCount(0);
    await supervisor.context().close();

    // The ED gives the final approval.
    const director = await pageAs(browser, "director");
    await director.goto(url);
    await main(director).getByRole("button", { name: "Give final approval" }).click();
    const finalDialog = director.getByRole("dialog", { name: "Give the final approval?" });
    // Going back changes nothing.
    await finalDialog.getByRole("button", { name: "Go back" }).click();
    await expect(main(director).getByText("Waiting for the ED's final approval")).toBeVisible();
    await main(director).getByRole("button", { name: "Give final approval" }).click();
    await expect(finalDialog).toContainText("-₦50,000.00");
    await finalDialog.getByRole("button", { name: "Give final approval" }).click();
    await expect(main(director).getByText("Approved", { exact: true }).first()).toBeVisible();
    await director.context().close();

    // The submitter issues the ticket.
    await page.reload();
    await expect(main(page).getByText(`${USERS.director.name} gave the final approval`)).toBeVisible();
    await main(page).getByRole("button", { name: "Mark ticket issued" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Mark ticket issued" }).click();
    await expect(main(page).getByText("Completed", { exact: true })).toBeVisible();
  });

  test("can be rejected, then started again from the rejected one", async ({ page, browser }) => {
    const pnr = uniquePnr();
    const url = await submitOverLimit(page, pnr);

    const manager = await pageAs(browser, "manager");
    await manager.goto(url);
    await main(manager).getByRole("button", { name: "Reject" }).click();
    const dialog = manager.getByRole("dialog", { name: "Reject this request" });
    await dialog.getByRole("textbox", { name: "Reason" }).fill("Client has unpaid invoices");
    await dialog.getByRole("button", { name: "Reject request" }).click();
    await expect(main(manager).getByText("Rejected", { exact: true }).first()).toBeVisible();
    await manager.context().close();

    await page.reload();
    await expect(main(page).getByText("Client has unpaid invoices").first()).toBeVisible();
    await main(page).getByRole("link", { name: "New request from this one" }).click();
    // A copy opens on the review step, with everything filled in.
    await expectStep(page, "Review & submit");
    await expect(main(page).getByText(/^Copied from TKT-\d{4}-\d{5}\./)).toBeVisible();
    await expect(main(page).getByText(pnr)).toBeVisible();
    await expect(main(page).getByText(REQUEST_CLIENTS.tight.name).first()).toBeVisible();
    await main(page).getByRole("button", { name: "Submit for approval" }).click();
    await expect(main(page).getByText("Pending first approval")).toBeVisible();
  });
});

test.describe("approving your own request", () => {
  test.use({ role: "supervisor" });

  test("is not offered", async ({ page }) => {
    await submitOverLimit(page, uniquePnr());
    await expect(main(page).getByRole("button", { name: "Give first approval" })).toHaveCount(0);
    await expect(main(page).getByRole("button", { name: "Cancel request" })).toBeVisible();
  });
});

test.describe("service requests for an executive", () => {
  test.use({ role: "director" });

  test("shows every part and cannot submit", async ({ page }) => {
    await page.goto("/service-requests/requests");
    const nav = main(page).getByRole("navigation", { name: "Service Requests" });
    await expect(nav.getByRole("link")).toHaveText([/^Requests/, /^Approvals/, /^Clients/]);
    await expect(main(page).getByRole("link", { name: "New request" })).toHaveCount(0);
    await page.goto("/service-requests/requests/new");
    await expect(page).toHaveURL("/service-requests/requests");
  });
});
