import type { Browser, Locator, Page } from "@playwright/test";

import { REQUEST_CLIENTS, USERS } from "../support/seed";
import { expect, pageAs, test } from "../support/fixtures";
import { choose, expectToast, main } from "../support/ui";

/** Today in Lagos (YYYY-MM-DD), as the server counts days. */
function lagosToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lagos" }).format(new Date());
}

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
const PDF_2 = { name: "paid.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 e2e payment") };

function field(scope: Locator, label: string | RegExp) {
  return scope.getByLabel(typeof label === "string" ? new RegExp(`^${label}`) : label);
}

type Ticket = {
  passenger?: string;
  pnr: string;
  selling: string;
  cost: string;
  route?: string;
  /** Cash received; the selling price when left out. */
  paid?: string;
};

const continueButton = (page: Page) => main(page).getByRole("button", { name: "Continue" });

async function expectStep(page: Page, label: string) {
  await expect(main(page).getByRole("heading", { level: 2, name: label })).toBeVisible();
}

/** Step 1: cash or credit (choosing moves on to the client step). */
const SERVICE_LABEL: Record<string, string> = {
  ticket: "Ticket",
  visa: "Visa",
  hotel: "Hotel booking",
  other_service: "Other service",
  travel_package: "Travel package",
};

/** Steps 1 and 2: the service, then cash or credit (each choice moves on). */
async function start(page: Page, type: "Cash" | "Credit", service = "ticket") {
  await page.goto("/service-requests/requests/new");
  await expectStep(page, "Service");
  await main(page).getByRole("radio", { name: new RegExp(`^${SERVICE_LABEL[service]}`) }).click();
  await expectStep(page, "Payment type");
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
  // Typed key by key, it is grouped in thousands as it goes (2026-12-22).
  await field(body, "Selling price").pressSequentially(ticket.selling);
  await expect(field(body, "Selling price")).toHaveValue(ticket.selling.replace(/\B(?=(\d{3})+(?!\d))/g, ","));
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
  await field(main(page), "Amount received").fill(ticket.paid ?? ticket.selling);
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
  await expect(main(page).getByText("Pending review")).toBeVisible();
  return page.url();
}

/** Reviewed by the head of Operations (unless it is already), then Tourism Accounts confirms its payment. */
async function reviewAndConfirm(browser: Browser, url: string, review = true) {
  if (review) {
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto(url);
    await main(supervisor).getByRole("button", { name: "Mark reviewed" }).click();
    await expectToast(supervisor, "Marked reviewed.");
    await supervisor.close();
  }
  const accounts = await pageAs(browser, "warehouse");
  await accounts.goto(url);
  await main(accounts).getByRole("button", { name: "Confirm payment received" }).click();
  await expectToast(accounts, "Payment confirmed. The submitter is told.");
  await expect(main(accounts).getByText("Did this payment arrive?")).toHaveCount(0);
  await accounts.close();
}

/** Mary, the line manager: whoever reviewed it cannot give the first approval (2026-12-21). */
async function giveFirstApproval(browser: Browser, url: string, client = "") {
  const manager = await pageAs(browser, "manager");
  await manager.goto(url);
  await main(manager).getByRole("button", { name: "Give first approval" }).click();
  const dialog = manager.getByRole("dialog", { name: "Give the first approval?" });
  await expect(dialog).toContainText(client);
  await dialog.getByRole("button", { name: "Give first approval" }).click();
  await expect(dialog).toHaveCount(0);
  await manager.context().close();
}

/** The head of Operations reviews it before the approvals and sends it on (2026-12-18), with an optional comment. */
async function sendForApproval(page: Page, comment = "") {
  await main(page).getByRole("button", { name: "Send for approval" }).click();
  const dialog = page.getByRole("dialog", { name: "Send it for approval?" });
  await expect(dialog).toContainText("The first approvers are then asked");
  if (comment) await dialog.getByRole("textbox", { name: "Comment (optional)" }).fill(comment);
  await dialog.getByRole("button", { name: "Send for approval" }).click();
  await expectToast(page, "Sent for approval.");
}

test.describe("service requests for a submitter", () => {
  test.use({ role: "peer" });

  test("shows the Requests, Daily review and Clients parts, without Approvals", async ({ page }) => {
    await page.goto("/service-requests");
    await expect(page).toHaveURL("/service-requests/requests");
    const nav = main(page).getByRole("navigation", { name: "Service Requests" });
    // Operations exports the reviewed transactions, so it sees the daily review too (service_requests 0023).
    await expect(nav.getByRole("link")).toHaveText(["Requests", "Daily review", "Clients"]);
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
    await expect(body.getByText("Selling price is below the cost price.", { exact: true })).toBeVisible();
    await field(body, "Cost price").fill("90000");
    // Priced in another currency: the currency and its rate are needed.
    await body.getByRole("switch", { name: "Priced in another currency" }).click();
    await continueButton(page).click();
    await expect(body.getByText("Choose the currency.")).toBeVisible();
    await expect(body.getByText("Exchange rate is required.")).toBeVisible();
    await body.getByRole("switch", { name: "Priced in another currency" }).click();
    await continueButton(page).click();

    await expectStep(page, "Payment");
    await field(body, "Amount received").fill("90000");
    await continueButton(page).click();
    await expect(body.getByText("Say why the client paid less than the selling price.")).toBeVisible();
    await expect(body.getByText("Attach the payment evidence (an image or a PDF).").first()).toBeVisible();
  });

  test("prices a ticket in USD from a USD discount, paid in Naira", async ({ page }) => {
    await fakeStorage(page);
    // The last USD rate used, so the rate warning has something to compare with.
    await page.route("**/service-requests/last-rates", (route) =>
      route.fulfill({ json: { rates: { USD: { rate: "1500", at: "2026-12-09T09:00:00+01:00" } } } }),
    );
    await start(page, "Cash");
    const body = main(page);
    await field(body, "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    await expectStep(page, "Passengers & flight");
    await body.getByRole("textbox", { name: "Passenger 1" }).fill("OKAFOR/NGOZI MRS");
    await field(body, /^Airline \*/).fill("EMIRATES");
    await field(body, "PNR").fill(uniquePnr());
    await field(body, "Departure date").fill("2026-12-20");
    await field(body, "Route").fill("los-dxb");
    await field(body, "Vendor").fill("INCEL/KIU");
    await continueButton(page).click();

    await expectStep(page, "Pricing");
    await body.getByRole("switch", { name: "Airline commission" }).click();
    await body.getByRole("switch", { name: "Discount in another currency" }).click();
    await choose(page, page.locator("#ticket-discount_currency"), "USD");
    // A rate far from the last one is flagged, never blocked (audit I-2).
    await page.locator("#ticket-discount_rate").fill("15000");
    await expect(body.getByText("The last USD rate used was ₦1,500")).toBeVisible();
    await page.locator("#ticket-discount_rate").fill("1500");
    await expect(body.getByText("The last USD rate used was ₦1,500")).toHaveCount(0);
    await field(body, "Published fare").fill("1000");
    await field(body, "Net commission").fill("100");
    await field(body, "Commission given").fill("40");
    await expect(body.getByText("= ₦1,500,000.00")).toBeVisible();
    // The prices follow the discount's currency, at its rate: one rate per currency.
    await expect(body.getByRole("switch", { name: "Priced in another currency" })).toHaveAttribute("aria-checked", "true");
    await expect(page.locator("#ticket-pricing_currency")).toContainText("USD");
    await expect(body.getByText("USD already has this rate on this transaction.")).toBeVisible();
    await expect(body.getByText("US$900.00").first()).toBeVisible(); // cost = fare − net commission
    await field(body, "Selling price").fill("950");
    await expect(body.getByText("= ₦1,425,000.00")).toBeVisible();
    await continueButton(page).click();

    await expectStep(page, "Payment");
    await field(body, "Amount received").fill("1400000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expect(body.getByText("Say why the client paid less than the selling price.")).toBeVisible();
    await field(body, "Amount received").fill("1425000");
    await continueButton(page).click();

    await expectStep(page, "Review & submit");
    await expect(page.getByRole("complementary", { name: "Request summary" })).toContainText("Amount: ₦1,425,000]");
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    await expect(body.getByRole("heading", { level: 1 })).toContainText("Amount: ₦1,425,000]");
    await expect(body.getByText("Priced in USD at ₦1,500 per USD.")).toBeVisible();
    await expect(body.getByText("US$950.00", { exact: true })).toBeVisible();
    await expect(body.getByText("US$1,000.00 · ₦1,500,000.00")).toBeVisible(); // published fare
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

  test("submits a cash ticket after a review; it then waits for the daily review", async ({ page }) => {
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
    // The reference can be copied.
    const reference = ((await body.getByText(/^TKT-\d{4}-\d{5}$/).textContent()) ?? "").trim();
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await body.getByRole("button", { name: `Copy ${reference}` }).click();
    await expectToast(page, `${reference} copied.`);
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(reference);
    await expect(body.getByText("Submitted", { exact: true })).toBeVisible();
    await expect(body.getByText("₦3,000.00")).toBeVisible();
    await expect(body.getByRole("button", { name: "receipt.pdf" })).toBeVisible();
    await expect(body.getByText(`${USERS.peer.name} submitted the request`)).toBeVisible();

    // Submitted means done: there is no completion step, only the daily review.
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();
    await expect(body.getByRole("button", { name: /^Mark .* (issued|completed)$/ })).toHaveCount(0);
    await expect(body.getByRole("button", { name: "Cancel request" })).toBeVisible();
  });

  test("takes a return date only for a return, and several flights each with a route and date", async ({ page }) => {
    const pnr = uniquePnr();
    await fakeStorage(page);
    await start(page, "Cash");
    const body = main(page);
    await field(body, "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    await expectStep(page, "Passengers & flight");
    await body.getByRole("textbox", { name: "Passenger 1" }).fill("OKAFOR/NGOZI MRS");
    await field(body, /^Airline \*/).fill("EMIRATES");
    await field(body, "PNR").fill(pnr);
    await field(body, "Vendor").fill("INCEL/KIU");
    // One way: no return date. Return: it is required.
    await expect(field(body, "Return date")).toHaveCount(0);
    await field(body, "Departure date").fill("2027-01-10");
    await field(body, "Route").fill("los-dxb");
    await body.getByRole("radio", { name: "Return" }).click();
    await continueButton(page).click();
    await expect(body.getByText("Return date is required.")).toBeVisible();

    // The first flight starts from what was typed.
    await body.getByRole("radio", { name: "Multiple flights" }).click();
    await expect(body.getByLabel("Flight 1 route")).toHaveValue("los-dxb");
    await expect(body.getByLabel("Flight 1 date")).toHaveValue("2027-01-10");
    await body.getByLabel("Flight 2 route").fill("dxb-lhr");
    await body.getByLabel("Flight 2 date").fill("2027-01-09");
    await body.getByRole("button", { name: "Add flight" }).click();
    await continueButton(page).click();
    await expect(body.getByText("This date is before flight 1.")).toBeVisible();
    await expect(body.getByText("Route is required.")).toBeVisible();
    await body.getByLabel("Flight 2 date").fill("2027-01-15");
    await body.getByLabel("Flight 3 route").fill("lhr-los");
    await body.getByLabel("Flight 3 date").fill("2027-01-28");
    await continueButton(page).click();
    await expectStep(page, "Pricing");
    await field(body, "Selling price").fill("150000");
    await field(body, "Cost price").fill("140000");
    await continueButton(page).click();
    await field(body, "Amount received").fill("150000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await expect(body.getByText("DXB-LHR, 15 Jan 2027")).toBeVisible();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    const flights = body.getByRole("list", { name: "Flights" }).getByRole("listitem");
    await expect(flights).toHaveCount(3);
    await expect(flights.nth(2)).toContainText("28 Jan 2027");
    await expect(body.getByText("one way")).toHaveCount(0);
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
    await expect(body.getByText("Confirm that there is no profit on OKAFOR/NGOZI MRS.")).toBeVisible();
    await body.getByRole("checkbox").check();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
  });

  test("takes up to five receipts, uploads them only on submit, and opens each", async ({ page }) => {
    await fakeStorage(page);
    await start(page, "Cash");
    await field(main(page), "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    await fillFlightAndPricing(page, { pnr: uniquePnr(), selling: "90000", cost: "80000" });
    const body = main(page);
    await field(body, "Amount received").fill("90000");
    const receipt = (name: string) => ({ ...PDF, name });
    await page.locator("#ticket-evidence").setInputFiles([receipt("transfer-1.pdf"), receipt("transfer-2.pdf")]);
    await expect(body.getByText("2 of 5 files")).toBeVisible();
    // Four more is one too many: the last one (d.pdf) is not added.
    await page
      .locator("#ticket-evidence")
      .setInputFiles([receipt("a.pdf"), receipt("b.pdf"), receipt("c.pdf"), receipt("d.pdf")]);
    await expect(body.getByText("5 of 5 files")).toBeVisible();
    await expect(body.getByText("At most 5 files: 1 not added.")).toBeVisible();
    await expect(body.getByRole("button", { name: "Add another file" })).toHaveCount(0);
    await body.getByRole("button", { name: "Remove c.pdf" }).click();
    await body.getByRole("button", { name: "Remove b.pdf" }).click();
    await expect(body.getByText("3 of 5 files")).toBeVisible();
    const before = uploads.length;
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await expect(body.getByText("transfer-1.pdf, transfer-2.pdf, a.pdf")).toBeVisible();
    expect(uploads.length).toBe(before);
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    expect(uploads.length).toBe(before + 3);
    // Each file has its own button.
    await expect(body.getByRole("button", { name: /Payment evidence · 1 of 3\s*transfer-1\.pdf/ })).toBeVisible();
    await expect(body.getByRole("button", { name: /Payment evidence · 3 of 3\s*a\.pdf/ })).toBeVisible();
  });

  test("prices each passenger on their own, and totals them", async ({ page }) => {
    await fakeStorage(page);
    await start(page, "Cash");
    await field(main(page), "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    const body = main(page);
    await expectStep(page, "Passengers & flight");
    await body.getByRole("textbox", { name: "Passenger 1" }).fill("OKAFOR/NGOZI MRS");
    await body.getByRole("button", { name: "Add passenger" }).click();
    await body.getByRole("textbox", { name: "Passenger 2" }).fill("OKAFOR/CHIDI MSTR");
    await field(body, /^Airline \*/).fill("AIR PEACE");
    await field(body, "PNR").fill(uniquePnr());
    await field(body, "Departure date").fill("2026-12-20");
    await field(body, "Route").fill("los-abv");
    await field(body, "Vendor").fill("INCEL/KIU");
    await continueButton(page).click();
    await expectStep(page, "Pricing");

    // Each passenger has their own prices under their name, checked on their own.
    const ngozi = body.getByRole("group", { name: /OKAFOR\/NGOZI MRS/ });
    const chidi = body.getByRole("group", { name: /OKAFOR\/CHIDI MSTR/ });
    await ngozi.getByLabel(/^Selling price/).fill("150000");
    await ngozi.getByLabel(/^Cost price/).fill("140000");
    await continueButton(page).click();
    await expect(chidi.getByText("Selling price is required.")).toBeVisible();
    await chidi.getByLabel(/^Selling price/).fill("90000");
    await chidi.getByLabel(/^Cost price/).fill("100000");
    await continueButton(page).click();
    await expect(chidi.getByText("Selling price is below the cost price.")).toBeVisible();
    await chidi.getByLabel(/^Selling price/).fill("105000");
    // The totals: on the step and in the summary.
    await expect(body.getByRole("definition").filter({ hasText: "₦255,000.00" })).toBeVisible();
    const summary = page.getByRole("complementary", { name: "Request summary" });
    await expect(summary).toContainText("₦255,000");
    await summary.getByText("View breakdown").click();
    await expect(summary.getByText("OKAFOR/CHIDI MSTR")).toBeVisible();
    await continueButton(page).click();

    await field(body, "Amount received").fill("255000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await expect(body.getByText("Selling ₦105,000.00 · Cost ₦100,000.00 · Revenue ₦5,000.00")).toBeVisible();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);

    // The request's prices are the totals; each passenger's are listed under them.
    await expect(body.getByRole("heading", { level: 1 })).toContainText("Amount: ₦255,000");
    const table = body.getByRole("table", { name: "Prices per person" });
    await expect(table.getByRole("row", { name: /OKAFOR\/NGOZI MRS/ })).toContainText("₦10,000.00");
    await expect(table.getByRole("row", { name: /OKAFOR\/CHIDI MSTR/ })).toContainText("₦105,000.00");
    // Only the page's content scrolls, never the window behind it.
    const window_ = await page.evaluate(() => ({ height: document.documentElement.scrollHeight, view: window.innerHeight }));
    expect(window_.height).toBeLessThanOrEqual(window_.view);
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
    // Cost price = published fare − net commission.
    await expect(body.getByText("₦800,000.00").first()).toBeVisible(); // cost price, locked
    await expect(body.getByRole("textbox", { name: /^Cost price/ })).toHaveCount(0);
  });

  test("puts a credit ticket on the client's balance, and gives it back on cancelling", async ({ page }) => {
    await start(page, "Credit");
    await chooseClient(page, REQUEST_CLIENTS.roomy.name);
    // A credit request takes the client's relationship manager and referrer.
    await expect(main(page).getByText(USERS.warehouse.name)).toBeVisible();
    await expect(main(page).getByText(USERS.manager.name)).toBeVisible();
    await continueButton(page).click();
    await fillFlightAndPricing(page, { pnr: uniquePnr(), selling: "250000", cost: "240000" });
    const body = main(page);
    await expect(body.getByText(/Within the credit limit/)).toBeVisible();
    await continueButton(page).click();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    await expect(body.getByText("The client's credit when the request was submitted.")).toBeVisible();
    await expect(body.getByText("Copied from the credit client when the request was submitted.")).toBeVisible();
    await expect(body.getByText(USERS.warehouse.name, { exact: true })).toBeVisible();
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
    // The request is the subject; the person is named for what they did to it.
    const activity = main(page).getByRole("listitem");
    await expect(activity.filter({ hasText: `Credit given back for ${reference}, cancelled by` })).toHaveCount(1);
    await expect(activity.filter({ hasText: `Credit charged for ${reference}, submitted by` })).toHaveCount(1);
  });
});

test.describe("comments, same-day voids and overpayments", () => {
  test.use({ role: "peer" });

  test("labels an overpayment, takes comments from anyone who can see it, then the submitter voids it", async ({ page, browser }) => {
    const pnr = uniquePnr();
    await submitCash(page, { pnr, selling: "50000", cost: "45000", paid: "51000" });
    const body = main(page);
    const url = page.url();
    await expect(body.getByText("Overpaid", { exact: true })).toBeVisible();
    await expect(body.getByText("₦1,000.00 more than the selling price.")).toBeVisible();

    // A comment needs text; then it shows in the activity, newest first.
    await body.getByRole("button", { name: "Comment" }).click();
    await expect(body.getByText("Write a comment first.")).toBeVisible();
    await body.getByRole("textbox", { name: "Add a comment" }).fill("Client sent ₦1,000 too much; keeping it as credit.");
    // Unticked: told in the portal only, no email and no label.
    await body.getByRole("checkbox", { name: /Urgent/ }).uncheck();
    await body.getByRole("button", { name: "Comment" }).click();
    await expect(body.getByText(`${USERS.peer.name} commented`)).toBeVisible();
    await expect(body.getByText("Client sent ₦1,000 too much; keeping it as credit.")).toBeVisible();
    await expect(body.getByRole("textbox", { name: "Add a comment" })).toHaveValue("");
    await expect(body.getByText("Urgent", { exact: true })).toHaveCount(0);

    // The reviewer comments too; the submitter sees it. The reviewer cannot void it.
    const reviewer = await pageAs(browser, "supervisor");
    await reviewer.goto(url);
    await expect(main(reviewer).getByRole("button", { name: "Void" })).toHaveCount(0);
    await main(reviewer).getByRole("textbox", { name: "Add a comment" }).fill("Noted.");
    // Urgent by default: emailed too, and labelled in the activity.
    await expect(main(reviewer).getByRole("checkbox", { name: /Urgent/ })).toBeChecked();
    await main(reviewer).getByRole("button", { name: "Comment" }).click();
    await expect(main(reviewer).getByText(`${USERS.supervisor.name} commented`)).toBeVisible();
    await expect(main(reviewer).getByText("Urgent", { exact: true })).toBeVisible();
    await expect(main(reviewer).getByRole("checkbox", { name: /Urgent/ })).toBeChecked();
    await reviewer.close();
    await page.reload();
    await expect(body.getByText(`${USERS.supervisor.name} commented`)).toBeVisible();

    // Void is its own action, separate from Cancel.
    await expect(body.getByRole("button", { name: "Cancel request" })).toBeVisible();
    await body.getByRole("button", { name: "Void" }).click();
    const dialog = page.getByRole("dialog", { name: "Void this transaction" });
    await expect(dialog.getByText(/After today, a refund is the way back/)).toBeVisible();
    await dialog.getByRole("button", { name: "Void" }).click();
    await expect(dialog.getByText("Give a reason.")).toBeVisible();
    await dialog.getByRole("textbox", { name: "Reason" }).fill("Airline voided the booking the same day");
    await dialog.getByRole("button", { name: "Void" }).click();
    await expect(body.getByText("Voided", { exact: true }).first()).toBeVisible();
    await expect(body.getByText("Why it was voided")).toBeVisible();
    await expect(body.getByText(`${USERS.peer.name} voided it`)).toBeVisible();
    await expect(body.getByRole("button", { name: "Void" })).toHaveCount(0);
    await expect(body.getByRole("button", { name: "Cancel request" })).toHaveCount(0);
    // Comments still go on a voided transaction.
    await expect(body.getByRole("textbox", { name: "Add a comment" })).toBeVisible();

    // The list shows it as voided, with the status filter.
    await page.goto("/service-requests/requests");
    await main(page).getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(main(page).getByText("Voided", { exact: true })).toBeVisible();
  });
});

test.describe("editing a reviewed transaction", () => {
  test.use({ role: "peer" });

  test("the submitter asks, the head of Operations declines then grants, and the edit is reviewed again", async ({ page, browser }) => {
    const pnr = uniquePnr();
    await submitCash(page, { pnr, selling: "60000", cost: "55000" });
    const url = page.url();
    const reference = (await main(page).getByText(/^TKT-\d{4}-\d{5}$/).textContent())!;
    const body = main(page);
    // Before its review too, the submitter can ask to edit (2026-12-18).
    await expect(body.getByRole("button", { name: "Ask to edit" })).toBeVisible();

    const reviewer = await pageAs(browser, "supervisor");
    await reviewer.goto(url);
    await main(reviewer).getByRole("button", { name: "Mark reviewed" }).click();
    await expectToast(reviewer, "Marked reviewed.");

    // The submitter asks, with a reason.
    await page.reload();
    await body.getByRole("button", { name: "Ask to edit" }).click();
    const ask = page.getByRole("dialog", { name: "Ask to edit" });
    await ask.getByRole("button", { name: "Ask" }).click();
    await expect(ask.getByText("Give a reason.")).toBeVisible();
    await ask.getByRole("textbox", { name: "Reason" }).fill("The vendor charged less than booked.");
    await ask.getByRole("button", { name: "Ask" }).click();
    await expect(body.getByText("Edit requested", { exact: true }).first()).toBeVisible();
    await expect(body.getByText("The head of Operations grants or declines it (the Tourism manager, for their own).")).toBeVisible();

    // The head of Operations finds it with the filter, and declines with a reason.
    await reviewer.goto("/service-requests/requests");
    await choose(reviewer, main(reviewer).getByRole("combobox", { name: "Filter by review" }), "Edit requested");
    await main(reviewer).getByRole("row").filter({ hasText: reference }).getByRole("link").click();
    await expect(reviewer).toHaveURL(url);
    await main(reviewer).getByRole("button", { name: "Decline" }).click();
    const decline = reviewer.getByRole("dialog", { name: "Decline the edit" });
    await decline.getByRole("textbox", { name: "Reason" }).fill("Attach the vendor's invoice first.");
    await decline.getByRole("button", { name: "Decline" }).click();
    await expectToast(reviewer, "Edit declined.");
    await expect(main(reviewer).getByText(`${USERS.supervisor.name} declined the edit`)).toBeVisible();

    // Asked again, then granted.
    await page.reload();
    await body.getByRole("button", { name: "Ask to edit" }).click();
    await ask.getByRole("textbox", { name: "Reason" }).fill("Invoice attached: the cost is 54,000.");
    await ask.getByRole("button", { name: "Ask" }).click();
    await reviewer.reload();
    await main(reviewer).getByRole("button", { name: "Grant edit" }).click();
    await expectToast(reviewer, "Edit granted. The submitter is told.");

    // One round of changes, through the same form.
    await page.reload();
    await expect(body.getByText("Edit granted", { exact: true }).first()).toBeVisible();
    await body.getByRole("link", { name: "Make the changes" }).click();
    await expect(body.getByRole("heading", { level: 1 })).toHaveText(`Change ${reference}`);
    await expect(body.getByText("Invoice attached: the cost is 54,000.")).toBeVisible();
    await body.getByRole("button", { name: "Change Pricing" }).click();
    await field(body, "Cost price").fill("54000");
    await continueButton(page).click();
    await expectStep(page, "Payment");
    await continueButton(page).click();
    await body.getByRole("button", { name: "Resubmit" }).click();
    await expect(page).toHaveURL(url);
    await expect(body.getByText(`${USERS.peer.name} edited it`)).toBeVisible();
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();
    // Awaiting review again: another edit can be asked for (2026-12-18).
    await expect(body.getByRole("button", { name: "Ask to edit" })).toBeVisible();

    // Back to the head of Operations for review.
    await reviewer.reload();
    await main(reviewer).getByRole("button", { name: "Mark reviewed" }).click();
    await expectToast(reviewer, "Marked reviewed.");
    await reviewer.close();
  });
});

test.describe("part payments", () => {
  test.use({ role: "peer" });

  test("a part payment is approved, then the rest is added, reviewed and confirmed until it is paid", async ({ page, browser }) => {
    await fakeStorage(page);
    await start(page, "Cash");
    await field(main(page), "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    const pnr = uniquePnr();
    await fillFlightAndPricing(page, { pnr, selling: "60000", cost: "55000" });
    const body = main(page);
    await field(body, "Amount received").fill("20000");
    await expect(body.getByText(/A part payment: ₦40,000\.00 still owed/)).toBeVisible();
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expect(body.getByText("Say why the client paid less than the selling price.")).toBeVisible();
    await field(body, "Why the client paid less").fill("Balance due on arrival.");
    await continueButton(page).click();
    await expect(body.getByText("Enter the day the client will pay the rest.")).toBeVisible();
    await field(body, "Client will pay by").fill(lagosToday());
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await expect(body.getByText("Part paid: this goes for approval when you submit.")).toBeVisible();
    await body.getByRole("button", { name: "Submit for approval" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    const url = page.url();
    await expect(body.getByText("Pending review")).toBeVisible();
    await expect(body.getByText(/Part paid: ₦40,000\.00 still owed, to be paid by/)).toBeVisible();
    // One review, before the approvals.
    const steps = body.getByRole("list", { name: "Progress" }).getByRole("listitem");
    await expect(steps).toHaveCount(4);
    await expect(steps.nth(1)).toContainText(/^Review/);
    await expect(steps.last()).toContainText("ED's approval");
    await expect(body.getByText("Balance due on arrival.").first()).toBeVisible();
    await expect(body.getByText("(due today)")).toBeVisible();

    // The head of Operations sends it for approval; a first approver, then the ED.
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto(url);
    await sendForApproval(supervisor, "Regular client.");
    await expect(main(supervisor).getByText("Regular client.").first()).toBeVisible();
    await giveFirstApproval(browser, url);
    await supervisor.reload();
    await expect(main(supervisor).getByText("Waiting for the ED's final approval")).toBeVisible();
    const director = await pageAs(browser, "director");
    await director.goto(url);
    await main(director).getByRole("button", { name: "Give final approval" }).click();
    const finalDialog = director.getByRole("dialog", { name: "Give the final approval?" });
    await expect(finalDialog).toContainText("part paid");
    await finalDialog.getByRole("button", { name: "Give final approval" }).click();
    await expect(main(director).getByText("Approved", { exact: true }).first()).toBeVisible();
    await director.close();

    // Reviewed already (the head of Operations' early review counts). Accounts confirms the first payment;
    // only then can the submitter add the rest, without asking.
    await supervisor.reload();
    await expect(main(supervisor).getByRole("button", { name: "Mark reviewed" })).toHaveCount(0);
    await page.reload();
    await expect(body.getByText("Partially paid", { exact: true })).toBeVisible();
    await expect(body.getByText("Still owed:")).toBeVisible();
    await expect(body.getByText("Not confirmed by Tourism Accounts yet")).toBeVisible();
    await expect(body.getByRole("button", { name: "Add payment" })).toHaveCount(0);
    await reviewAndConfirm(browser, url, false);

    // The payment, with its proof: checked, uploaded, saved.
    await page.reload();
    await expect(body.getByText(`Confirmed by ${USERS.warehouse.name}`, { exact: false })).toBeVisible();
    await body.getByRole("button", { name: "Add payment" }).click();
    const add = page.getByRole("dialog", { name: "Add a payment" });
    await expect(add.getByText(/₦40,000\.00 is still owed/)).toBeVisible();
    await add.getByRole("button", { name: "Add payment" }).click();
    await expect(add.getByText("Enter the amount received.")).toBeVisible();
    await add.getByRole("textbox", { name: /^Amount received/ }).fill("40000");
    const before = uploads.length;
    await add.locator('input[type="file"]').setInputFiles(PDF);
    expect(uploads.length).toBe(before); // choosing the file uploads nothing
    await add.getByRole("button", { name: "Add payment" }).click();
    await expectToast(page, "Payment added. It goes back for review.");
    expect(uploads.length).toBe(before + 1);
    await expect(body.getByText("Paid in full.", { exact: true })).toBeVisible();
    await expect(body.getByText(`${USERS.peer.name} added a payment`)).toBeVisible();
    await expect(body.getByText("₦40,000.00 received. Paid in full.")).toBeVisible();
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();
    await expect(steps.last()).toContainText("Review again");

    // Back to the head of Operations for review, then to Accounts, who says it did not arrive.
    await supervisor.reload();
    await main(supervisor).getByRole("button", { name: "Mark reviewed" }).click();
    await expectToast(supervisor, "Marked reviewed.");
    await supervisor.close();
    const accounts = await pageAs(browser, "warehouse");
    await accounts.goto("/service-requests/payments");
    await expect(main(accounts).getByRole("heading", { level: 1, name: "Payments to confirm" })).toBeVisible();
    await expect(
      main(accounts).getByRole("navigation", { name: "Service Requests" }).getByRole("link", { name: /Payments to confirm/ }),
    ).toContainText(/\d/);
    await main(accounts).getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(main(accounts).getByRole("row").filter({ hasText: "AFRIWINGS" })).toHaveCount(1);
    await accounts.goto(url);
    await expect(main(accounts).getByText("₦40,000.00 (a later payment)")).toBeVisible();
    await main(accounts).getByRole("button", { name: "Not received" }).click();
    const missing = accounts.getByRole("dialog", { name: "Payment not received" });
    await missing.getByRole("button", { name: "Mark not received" }).click();
    await expect(missing.getByText("Give a reason.")).toBeVisible();
    await missing.getByRole("textbox", { name: "Reason" }).fill("Not on the statement.");
    await missing.getByRole("button", { name: "Mark not received" }).click();
    await expectToast(accounts, "Marked not received. The submitter and the head of Operations are told.");
    await accounts.close();

    // It is owed again, and can be added again.
    await page.reload();
    await expect(body.getByText("Still owed:", { exact: true })).toBeVisible();
    await expect(body.getByText(/Not received, so it does not count/)).toBeVisible();
    await expect(body.getByRole("button", { name: "Add payment" })).toBeVisible();
  });
});

test.describe("refunds", () => {
  test.use({ role: "peer" });

  test("Refund is a service on the first step, and another service can still be picked from it", async ({ page }) => {
    await page.goto("/service-requests/requests/new");
    await expectStep(page, "Service");
    await main(page).getByRole("radio", { name: /^Refund/ }).click();
    await expectStep(page, "Transaction");
    await expect(main(page).getByRole("heading", { level: 1, name: "New refund request" })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await main(page).getByRole("button", { name: "Back" }).click();
    await expectStep(page, "Service");
    await expect(main(page).getByRole("radio", { name: /^Refund/ })).toHaveAttribute("aria-checked", "true");
    await main(page).getByRole("radio", { name: /^Visa/ }).click();
    await expectStep(page, "Payment type");
    await expect(main(page).getByRole("heading", { level: 1, name: "New service request" })).toBeVisible();
  });

  test("a transfer refund: first approval, Internal Control, the ED, then Accounts pays it out", async ({ page, browser }) => {
    await submitCash(page, { pnr: uniquePnr(), selling: "50000", cost: "45000" });
    const originalUrl = page.url();
    const body = main(page);

    // The form starts from the transaction, with what can be refunded.
    // Only once Accounts confirmed the money arrived.
    await expect(body.getByRole("link", { name: "Request a refund" })).toHaveCount(0);
    await reviewAndConfirm(browser, originalUrl);
    await page.reload();
    // "Request a refund" opens the refund wizard with the transaction picked.
    await body.getByRole("link", { name: "Request a refund" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/new\?refund_of=/);
    await expectStep(page, "Transaction");
    await expect(body.getByText("Can still be refunded")).toBeVisible();
    await expect(body.getByText("₦50,000.00").first()).toBeVisible();
    await continueButton(page).click();
    await expectStep(page, "Refund details");
    await expect(field(body, "Payee name")).toHaveValue("AFRIWINGS");
    await continueButton(page).click();
    await expect(body.getByText("Say why the client is refunded.")).toBeVisible();
    await field(body, "Reason").fill("Flight cancelled by the client.");
    await continueButton(page).click();

    // Client approval: "No" stops it; "Yes" asks for the document.
    await expectStep(page, "Client approval");
    await continueButton(page).click();
    await expect(body.getByText("Say whether the client approved this refund.")).toBeVisible();
    await body.getByRole("radio", { name: "No" }).click();
    await expect(body.getByText("A refund needs the client's approval. Get it, then make the refund.")).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await body.getByRole("radio", { name: "Yes" }).click();
    await continueButton(page).click();
    await expect(body.getByText("Attach the client approval document (an image or a PDF).")).toBeVisible();
    const before = uploads.length;
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();

    // The charges come first; the amount is worked out from them.
    await expectStep(page, "Amount");
    await continueButton(page).click();
    await expect(body.getByText("Enter the airline / vendor refund (0 if there is none).")).toBeVisible();
    await expect(body.getByText("Enter the service charge (0 if there is none).")).toBeVisible();
    await field(body, "Airline / vendor refund").fill("65000");
    await field(body, "Service charge").fill("5000");
    await expect(body.getByText("₦60,000.00").first()).toBeVisible();
    await continueButton(page).click();
    await expectStep(page, "Refund method");
    await continueButton(page).click();
    await expect(body.getByText("Enter the 10-digit account number.")).toBeVisible();
    await field(body, "Bank").fill("GTBank");
    await field(body, "Account number").fill("0123456789");
    await field(body, "Account name").fill("Afriwings Ltd");
    await continueButton(page).click();
    await expectStep(page, "Payment evidence");
    await continueButton(page).click();
    await expect(body.getByText("Attach the payment evidence: proof the client paid (an image or a PDF).")).toBeVisible();
    await page.locator("#ticket-evidence").setInputFiles(PDF_2);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    expect(uploads.length).toBe(before); // choosing the files uploads nothing

    // More than was paid is refused by the server, before anything is uploaded: back to the Amount step.
    await body.getByRole("button", { name: "Submit for approval" }).click();
    await expectStep(page, "Amount");
    await expect(body.getByText(/more than the client paid/)).toBeVisible();
    expect(uploads.length).toBe(before);
    await field(body, "Airline / vendor refund").fill("25000");
    for (const label of ["Refund method", "Payment evidence", "Review & submit"]) {
      await continueButton(page).click();
      await expectStep(page, label);
    }
    await body.getByRole("button", { name: "Submit for approval" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    expect(uploads.length).toBe(before + 2); // the approval document and the payment evidence
    const url = page.url();
    await expect(body.getByText("Client approval document")).toBeVisible();
    await expect(body.getByText("Pending review")).toBeVisible();
    await expect(body.getByRole("link", { name: /^Open [A-Z]+-/ })).toBeVisible();

    // The head of Operations, a first approver; then Internal Control. The ED cannot see it yet.
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto(url);
    await sendForApproval(supervisor);
    await giveFirstApproval(browser, url);
    await supervisor.reload();
    await expect(main(supervisor).getByText("Waiting for Internal Control")).toBeVisible();
    await supervisor.close();
    const director = await pageAs(browser, "director");
    await director.goto(url);
    await expect(main(director).getByText("Request not available")).toBeVisible();

    const control = await pageAs(browser, "hrmanager");
    await control.goto(url);
    await main(control).getByRole("button", { name: "Recommend to the ED" }).click();
    const recommend = control.getByRole("dialog", { name: "Recommend this refund to the ED" });
    await recommend.getByRole("button", { name: "Recommend" }).click();
    await expect(recommend.getByText("Add a comment for the ED.")).toBeVisible();
    await recommend.getByRole("textbox", { name: "Comment" }).fill("Checked against the airline's refund notice.");
    await recommend.getByRole("button", { name: "Recommend" }).click();
    await expectToast(control, "Recommended to the ED.");
    await control.close();

    // The ED approves; Accounts is asked to pay it out.
    await director.goto(url);
    await main(director).getByRole("button", { name: "Give final approval" }).click();
    const finalDialog = director.getByRole("dialog", { name: "Give the final approval?" });
    await expect(finalDialog).toContainText("Tourism Accounts is then asked to transfer ₦20,000.00 to Afriwings Ltd");
    await finalDialog.getByRole("button", { name: "Give final approval" }).click();
    // The head of Operations' review before the approvals counts: payable at once.
    await expect(main(director).getByText("Reviewed: waiting to be paid out")).toBeVisible();
    await director.close();

    const accounts = await pageAs(browser, "warehouse");
    await fakeStorage(accounts);
    await accounts.goto(url);
    await main(accounts).getByRole("button", { name: "Mark paid out" }).click();
    const payout = accounts.getByRole("dialog", { name: "Mark the refund paid out" });
    await payout.getByRole("button", { name: "Mark paid out" }).click();
    await expect(payout.getByText("Attach the proof of the transfer (an image or a PDF).")).toBeVisible();
    await payout.locator('input[type="file"]').setInputFiles(PDF);
    await payout.getByRole("button", { name: "Mark paid out" }).click();
    await expectToast(accounts, "Marked paid out. The submitter is told.");
    await expect(main(accounts).getByText("Proof of payout", { exact: false })).toBeVisible();
    await accounts.close();

    // The transaction shows it is partly refunded, with the refund listed.
    await page.goto(originalUrl);
    await expect(body.getByText("Partly refunded", { exact: true })).toBeVisible();
    await expect(body.getByRole("heading", { name: "Refunds (1)" })).toBeVisible();
  });
});

test.describe("relationship manager and referrer on requests", () => {
  test.use({ role: "peer" });

  test("are picked on a cash request, shown, and filter the list", async ({ page }) => {
    const pnr = uniquePnr();
    await fakeStorage(page);
    await start(page, "Cash");
    const body = main(page);
    await field(body, "Client name").fill("AFRIWINGS");
    for (const [label, name] of [
      ["Relationship manager", USERS.warehouse.name],
      ["Referrer", USERS.lead.name],
    ]) {
      await body.getByRole("combobox", { name: new RegExp(`^${label}`) }).click();
      await page.getByPlaceholder("Search users...").fill(name.split(" ")[0]);
      await page.getByRole("option", { name: new RegExp(name) }).click();
      // The list closes before the next picker opens.
      await expect(page.getByPlaceholder("Search users...")).toHaveCount(0);
    }
    await continueButton(page).click();
    await fillFlightAndPricing(page, { pnr, selling: "80000", cost: "75000" });
    await field(body, "Amount received").fill("80000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await expect(body.getByText(USERS.lead.name)).toBeVisible();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    await expect(body.getByText(USERS.warehouse.name, { exact: true })).toBeVisible();
    await expect(body.getByText(USERS.lead.name, { exact: true })).toBeVisible();

    await page.goto("/service-requests/requests");
    await body.getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(body.getByRole("row").filter({ hasText: pnr })).toHaveCount(1);
    await body.getByRole("combobox", { name: "Filter by referrer" }).click();
    await page.getByPlaceholder("Search users...").fill("Mary");
    await page.getByRole("option", { name: new RegExp(USERS.manager.name) }).click();
    await expect(body.getByRole("row").filter({ hasText: pnr })).toHaveCount(0);
    await body.getByRole("combobox", { name: "Filter by referrer" }).click();
    await page.getByPlaceholder("Search users...").fill("Lola");
    await page.getByRole("option", { name: new RegExp(USERS.lead.name) }).click();
    await expect(body.getByRole("row").filter({ hasText: pnr })).toHaveCount(1);
  });
});

test.describe("cash clients", () => {
  test.use({ role: "peer" });

  test("Operations adds a cash client, then picks it on a cash request or types a new name", async ({ page }) => {
    const name = `Bello Stores ${Date.now().toString().slice(-6)}`;
    await page.goto("/service-requests/clients/cash");
    const body = main(page);
    await expect(body.getByRole("heading", { name: "Cash clients", level: 1 })).toBeVisible();
    await body.getByRole("button", { name: "Add cash client" }).click();
    const dialog = page.getByRole("dialog");
    // Only the name is required.
    await dialog.getByRole("button", { name: "Add client" }).click();
    await expect(dialog.getByText("Name is required.", { exact: true })).toBeVisible();
    await dialog.getByRole("textbox", { name: /^Name/ }).fill(name);
    await dialog.getByRole("combobox", { name: /^Relationship manager/ }).click();
    await page.getByPlaceholder("Search users...").fill("Wale");
    await page.getByRole("option", { name: new RegExp(USERS.warehouse.name) }).click();
    await dialog.getByRole("button", { name: "Add client" }).click();
    await expect(dialog).toHaveCount(0);
    await body.getByRole("textbox", { name: "Search cash clients" }).fill(name);
    await expect(body.getByRole("link", { name, exact: true })).toBeVisible();

    // On a cash request the name box suggests it; picking it brings its relationship manager.
    const pnr = uniquePnr();
    await fakeStorage(page);
    await start(page, "Cash");
    await field(body, "Client name").fill(name.slice(0, 12));
    await page.getByRole("option", { name: new RegExp(name) }).click();
    await expect(field(body, "Client name")).toHaveValue(name);
    await expect(body.getByText("On the cash client list")).toBeVisible();
    await expect(body.getByRole("combobox", { name: /^Relationship manager/ })).toContainText(USERS.warehouse.name);
    await continueButton(page).click();
    await fillFlightAndPricing(page, { pnr, selling: "80000", cost: "75000" });
    await field(body, "Amount received").fill("80000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    await expect(body.getByText(name).first()).toBeVisible();

    // Typing after picking removes the link: the name is saved as typed.
    await start(page, "Cash");
    await field(body, "Client name").fill(name.slice(0, 12));
    await page.getByRole("option", { name: new RegExp(name) }).click();
    await field(body, "Client name").fill("Somebody New");
    await expect(body.getByText("On the cash client list")).toHaveCount(0);
  });
});

test.describe("over-limit credit requests", () => {
  test.use({ role: "peer" });

  test("need the head of Operations' review, a first approval and then the ED's", async ({ page, browser }) => {
    const url = await submitOverLimit(page, uniquePnr());

    // A viewer sees it but cannot approve.
    const viewer = await pageAs(browser, "staff");
    await viewer.goto(url);
    await expect(main(viewer).getByText("Waiting for the head of Operations' review")).toBeVisible();
    await expect(main(viewer).getByRole("button", { name: /approval/ })).toHaveCount(0);
    await viewer.context().close();

    // The head of Operations finds it under Approvals and sends it on; it can be sent back, not rejected, there.
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto("/service-requests/approvals");
    const nav = main(supervisor).getByRole("navigation", { name: "Service Requests" });
    await expect(nav.getByRole("link", { name: /Approvals/ })).toContainText(/\d/);
    await supervisor.goto(url);
    await expect(main(supervisor).getByRole("button", { name: "Send back" })).toBeVisible();
    await expect(main(supervisor).getByRole("button", { name: "Reject" })).toHaveCount(0);
    await sendForApproval(supervisor);
    await expect(main(supervisor).getByText("Waiting for the first approval")).toBeVisible();
    // Sam is a first approver too, but not of what he reviewed: Mary gives it.
    await expect(main(supervisor).getByRole("button", { name: "Give first approval" })).toHaveCount(0);
    await giveFirstApproval(browser, url, REQUEST_CLIENTS.tight.name);
    await supervisor.reload();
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

    // Once approved it joins the day's review, already reviewed by the head of Operations.
    await page.reload();
    await expect(main(page).getByText(`${USERS.director.name} gave the final approval`)).toBeVisible();
    await expect(main(page).getByText("Reviewed", { exact: true }).first()).toBeVisible();
  });

  test("can be sent back for changes, then sent again", async ({ page, browser }) => {
    const url = await submitOverLimit(page, uniquePnr());
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto(url);
    await main(supervisor).getByRole("button", { name: "Send back" }).click();
    const dialog = supervisor.getByRole("dialog", { name: "Send this request back" });
    await dialog.getByRole("textbox", { name: "Reason" }).fill("Lower the fare to the agreed amount.");
    await dialog.getByRole("button", { name: "Send back" }).click();
    await expectToast(supervisor, "Sent back to the submitter.");
    await supervisor.context().close();

    await page.reload();
    await expect(main(page).getByText(`Sent back for changes by ${USERS.supervisor.name}`)).toBeVisible();
    await expect(main(page).getByText("Lower the fare to the agreed amount.").first()).toBeVisible();
    await main(page).getByRole("link", { name: "Make the changes" }).click();
    await expect(page).toHaveURL(/\/edit$/);
    await expect(main(page).getByText(/^Sent back for changes:/)).toBeVisible();
    await expectStep(page, "Review & submit");
    await main(page).getByRole("button", { name: /^Resubmit/ }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
    await expect(main(page).getByText("Pending review")).toBeVisible();
  });

  test("can be rejected, then started again from the rejected one", async ({ page, browser }) => {
    const pnr = uniquePnr();
    const url = await submitOverLimit(page, pnr);
    const supervisor = await pageAs(browser, "supervisor");
    await supervisor.goto(url);
    await sendForApproval(supervisor);
    await supervisor.context().close();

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
    await expect(main(page).getByText("Pending review")).toBeVisible();
  });
});

test.describe("approving your own request", () => {
  test.use({ role: "supervisor" });

  test("is not offered", async ({ page }) => {
    await submitOverLimit(page, uniquePnr());
    await expect(main(page).getByRole("button", { name: "Send for approval" })).toHaveCount(0);
    await expect(main(page).getByRole("button", { name: "Give first approval" })).toHaveCount(0);
    await expect(main(page).getByRole("button", { name: "Cancel request" })).toBeVisible();
  });
});

test.describe("service requests for an executive", () => {
  test.use({ role: "director" });

  test("shows every part and cannot submit", async ({ page }) => {
    await page.goto("/service-requests/requests");
    const nav = main(page).getByRole("navigation", { name: "Service Requests" });
    await expect(nav.getByRole("link")).toHaveText([/^Requests/, /^Approvals/, /^Daily review/, /^Clients/]);
    await expect(main(page).getByRole("link", { name: "New request" })).toHaveCount(0);
    await page.goto("/service-requests/requests/new");
    await expect(page).toHaveURL("/service-requests/requests");
  });
});

test.describe("visa, hotel and other service requests", () => {
  test.use({ role: "peer" });

  test("choose the service as the first step, and can go back to change it", async ({ page }) => {
    await page.goto("/service-requests/requests/new");
    await expectStep(page, "Service");
    const services = main(page).getByRole("radiogroup", { name: "Service" });
    // Ticket, visa, hotel, other service, travel package and refund.
    await expect(services.getByRole("radio")).toHaveCount(6);
    await services.getByRole("radio", { name: /^Hotel booking/ }).click();
    await expectStep(page, "Payment type");
    // Only tickets have the affiliate version.
    await main(page).getByRole("radio", { name: /^Cash/ }).click();
    await expect(main(page).getByRole("radio", { name: "Affiliate" })).toHaveCount(0);

    // Back to the service step, which shows the choice made.
    await main(page).getByRole("navigation", { name: "Request steps" }).getByRole("button", { name: /^Service/ }).click();
    await expectStep(page, "Service");
    await expect(services.getByRole("radio", { name: /^Hotel booking/ })).toHaveAttribute("aria-checked", "true");
    await services.getByRole("radio", { name: /^Visa/ }).click();
    await main(page).getByRole("radio", { name: /^Cash/ }).click();
    await field(main(page), "Client name").fill("PRIVATE");
    await continueButton(page).click();
    await expectStep(page, "Applicants & visa");
  });

  async function cashTo(page: Page, service: string, details: () => Promise<void>, label: string) {
    await fakeStorage(page);
    await start(page, "Cash", service);
    await field(main(page), "Client name").fill("PRIVATE");
    await continueButton(page).click();
    await expectStep(page, label);
    await continueButton(page).click();
    await details();
    await continueButton(page).click();
    await expectStep(page, "Pricing");
    // No discount section: the cost price is typed in.
    await expect(main(page).getByRole("switch", { name: "Airline commission" })).toHaveCount(0);
    await field(main(page), "Selling price").fill("12000");
    await field(main(page), "Cost price").fill("6324.80");
    await continueButton(page).click();
    await field(main(page), "Amount received").fill("12000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    // The review names each section after its step, once each.
    await expect(main(page).getByRole("heading", { level: 3, name: "Client", exact: true })).toHaveCount(1);
    await expect(main(page).getByRole("heading", { level: 3, name: label, exact: true })).toHaveCount(1);
    await main(page).getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);
  }

  test("submits a visa request", async ({ page }) => {
    await cashTo(
      page,
      "visa",
      async () => {
        const body = main(page);
        await expect(body.getByText("Add at least one applicant.")).toBeVisible();
        await expect(body.getByText("Visa country is required.")).toBeVisible();
        await body.getByRole("textbox", { name: "Applicant 1" }).fill("KEHINDE/SEGUN JOEL");
        await field(body, /^Visa country/).fill("United Kingdom");
        await field(body, /^Visa type/).fill("Standard visitor");
        await field(body, /^Vendor/).fill("VFS GLOBAL");
      },
      "Applicants & visa",
    );
    const body = main(page);
    await expect(body.getByRole("heading", { level: 1 })).toHaveText("[VISA] Client: [PRIVATE_KEHINDE/SEGUN JOEL | Amount: ₦12,000]");
    await expect(body.getByText(/^VSA-\d{4}-\d{5}$/)).toBeVisible();
    await expect(body.getByText("United Kingdom")).toBeVisible();
    await expect(body.getByText("₦5,675.20")).toBeVisible();
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();
  });

  test("checks the hotel dates, then submits a hotel booking", async ({ page }) => {
    await cashTo(
      page,
      "hotel",
      async () => {
        const body = main(page);
        await body.getByRole("textbox", { name: "Guest 1" }).fill("KEHINDE/SEGUN JOEL");
        await field(body, /^Check-in date/).fill("2026-10-10");
        await field(body, /^Check-out date/).fill("2026-10-05");
        await field(body, /^Hotel name/).fill("Avenue Suites");
        await field(body, /^Location/).fill("Lagos, Nigeria");
        await field(body, /^Vendor/).fill("Hotels.ng");
        await continueButton(page).click();
        await expect(body.getByText("Check-out must be after check-in.")).toBeVisible();
        await field(body, /^Check-out date/).fill("2026-10-12");
      },
      "Guests & hotel",
    );
    const body = main(page);
    await expect(body.getByText(/^HTL-\d{4}-\d{5}$/)).toBeVisible();
    await expect(body.getByText("Avenue Suites")).toBeVisible();
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();
  });

  test("submits another service and finds it with the service filter", async ({ page }) => {
    await cashTo(
      page,
      "other_service",
      async () => {
        const body = main(page);
        await expect(body.getByText("Add at least one person.")).toBeVisible();
        await expect(body.getByText("Service type is required.")).toBeVisible();
        await body.getByRole("textbox", { name: "Person 1" }).fill("KEHINDE/SEGUN JOEL");
        await field(body, /^Service type/).fill("Travel insurance");
        await field(body, /^Service provider/).fill("AXA Mansard");
        await field(body, /^Service date/).fill("2026-10-01");
        await field(body, /^Duration/).fill("30 days");
        await field(body, /^Vendor/).fill("AXA");
      },
      "Service details",
    );
    const body = main(page);
    await expect(body.getByRole("heading", { level: 1 })).toHaveText("[SERVICE] Client: [PRIVATE_KEHINDE/SEGUN JOEL | Amount: ₦12,000]");
    await expect(body.getByText(/^SVC-\d{4}-\d{5}$/)).toBeVisible();
    await expect(body.getByText("30 days", { exact: false })).toBeVisible();

    await page.goto("/service-requests/requests");
    await choose(page, main(page).getByRole("combobox", { name: "Filter by service" }), "Other service");
    await expect(main(page).getByRole("row").filter({ hasText: "[SERVICE] Client: [PRIVATE" }).first()).toBeVisible();
    await expect(main(page).getByRole("row").filter({ hasText: "[TICKET]" })).toHaveCount(0);
  });
});

test.describe("travel packages", () => {
  test.use({ role: "peer" });

  async function toComponents(page: Page) {
    await fakeStorage(page);
    await start(page, "Cash", "travel_package");
    await field(main(page), "Client name").fill("AFRIWINGS");
    await continueButton(page).click();
    await expectStep(page, "Package");
    const body = main(page);
    await continueButton(page).click();
    await expect(body.getByText("Add at least one traveller.")).toBeVisible();
    await expect(body.getByText("Package name / description is required.")).toBeVisible();
    await body.getByRole("textbox", { name: "Traveller 1" }).fill("LADI ADUWAK");
    await field(body, /^Travel start date/).fill("2026-09-08");
    await field(body, /^Travel end date/).fill("2026-09-09");
    await field(body, /^Package name/).fill("Abuja weekend");
    await field(body, /^Primary vendor/).fill("INCEL");
    await continueButton(page).click();
    await expectStep(page, "Components");
  }

  test("fills components from the package, then submits it with worked-out totals", async ({ page }) => {
    await toComponents(page);
    const body = main(page);
    await continueButton(page).click();
    await expect(body.getByText("Add at least one flight, hotel, visa or other service.")).toBeVisible();

    await body.getByRole("button", { name: "Flight", exact: true }).click();
    const flight = body.getByRole("region", { name: "Flight 1" });
    // Filled in from the package, and still editable.
    await expect(flight.getByRole("textbox", { name: "Flight 1 passenger 1" })).toHaveValue("LADI ADUWAK");
    await expect(flight.getByLabel(/^Departure date/)).toHaveValue("2026-09-08");
    await expect(flight.getByLabel(/^Return date/)).toHaveValue("2026-09-09");
    await expect(flight.getByLabel(/^Vendor/)).toHaveValue("INCEL");
    await flight.getByLabel(/^Airline \*/).fill("VALUEJET");
    await flight.getByLabel(/^PNR/).fill(uniquePnr());
    // Several flights in a package's flight, starting from the package's dates.
    await flight.getByRole("radio", { name: "Multiple flights" }).click();
    await flight.getByLabel("Flight 1 flight 1 route").fill("abv-los");
    await expect(flight.getByLabel("Flight 1 flight 1 date")).toHaveValue("2026-09-08");
    await flight.getByLabel("Flight 1 flight 2 route").fill("los-abv");
    await expect(flight.getByLabel("Flight 1 flight 2 date")).toHaveValue("2026-09-09");
    await flight.getByLabel(/^Vendor/).fill("INCEL/KIU");
    await flight.getByLabel(/^Selling price/).fill("328000");
    await flight.getByLabel(/^Cost price/).fill("322998");

    await body.getByRole("button", { name: "Hotel", exact: true }).click();
    const hotel = body.getByRole("region", { name: "Hotel 1" });
    await expect(hotel.getByRole("textbox", { name: "Hotel 1 guest 1" })).toHaveValue("LADI ADUWAK");
    await expect(hotel.getByLabel(/^Check-in date/)).toHaveValue("2026-09-08");
    await hotel.getByLabel(/^Hotel name/).fill("Avenue Suites");
    await hotel.getByLabel(/^Location/).fill("Abuja, Nigeria");
    await hotel.getByLabel(/^Room type/).fill("Deluxe");
    await hotel.getByLabel(/^Selling price/).fill("175000");
    await hotel.getByLabel(/^Cost price/).fill("165000");

    // Changing the package updates what was filled in and not changed by hand.
    await main(page).getByRole("navigation", { name: "Request steps" }).getByRole("button", { name: /^Package/ }).click();
    await field(body, /^Primary vendor/).fill("INCEL TRAVELS");
    await continueButton(page).click();
    await expect(hotel.getByLabel(/^Vendor/)).toHaveValue("INCEL TRAVELS");
    await expect(flight.getByLabel(/^Vendor/)).toHaveValue("INCEL/KIU");

    await continueButton(page).click();
    await expectStep(page, "Payment");
    await field(body, "Amount received").fill("503000");
    await page.locator("#ticket-evidence").setInputFiles(PDF);
    await continueButton(page).click();
    await expectStep(page, "Review & submit");
    await expect(body.getByRole("heading", { level: 3, name: "Flight 1" })).toBeVisible();
    await expect(body.getByRole("heading", { level: 3, name: "Hotel 1" })).toBeVisible();
    await expect(body.getByRole("heading", { level: 3, name: "Package total" })).toBeVisible();
    await body.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/service-requests\/requests\/[0-9a-f-]{36}$/);

    await expect(body.getByRole("heading", { level: 1 })).toHaveText(
      "[TRAVEL PACKAGE] Client: [AFRIWINGS_LADI ADUWAK | Amount: ₦503,000]",
    );
    await expect(body.getByText(/^PKG-\d{4}-\d{5}$/)).toBeVisible();
    await expect(body.getByText("Components (2)")).toBeVisible();
    await expect(body.getByText(/LOS-ABV, Wed, 9 Sept? 2026/)).toBeVisible();
    await expect(body.getByText("₦15,002.00")).toBeVisible();
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();
  });

  test("no item is sold at a loss, and exactly zero revenue is not blocked by rounding", async ({ page }) => {
    await toComponents(page);
    const body = main(page);
    await body.getByRole("button", { name: "Flight", exact: true }).click();
    const flight = body.getByRole("region", { name: "Flight 1" });
    await flight.getByLabel(/^Airline \*/).fill("VALUEJET");
    await flight.getByLabel(/^PNR/).fill(uniquePnr());
    await flight.getByLabel(/^Route/).fill("abv-los-abv");
    await flight.getByLabel(/^Selling price/).fill("100.10");
    await flight.getByLabel(/^Cost price/).fill("100.10");
    await body.getByRole("button", { name: "Hotel", exact: true }).click();
    const hotel = body.getByRole("region", { name: "Hotel 1" });
    await hotel.getByLabel(/^Hotel name/).fill("Avenue Suites");
    await hotel.getByLabel(/^Location/).fill("Abuja, Nigeria");
    await hotel.getByLabel(/^Selling price/).fill("34000.20");
    // A loss on the hotel is refused, whatever the package makes.
    await flight.getByLabel(/^Selling price/).fill("90000");
    await hotel.getByLabel(/^Cost price/).fill("34050.30");
    await continueButton(page).click();
    await expect(hotel.getByText("Selling price is below the cost price.")).toBeVisible();
    await expectStep(page, "Components");
    await flight.getByLabel(/^Selling price/).fill("100.10");
    await hotel.getByLabel(/^Cost price/).fill("34000.20");
    await continueButton(page).click();
    await expectStep(page, "Payment");
  });

  test("checks each component by its own service's rules", async ({ page }) => {
    await toComponents(page);
    const body = main(page);
    await body.getByRole("button", { name: "Visa", exact: true }).click();
    const visa = body.getByRole("region", { name: "Visa 1" });
    await expect(visa.getByRole("textbox", { name: "Visa 1 applicant 1" })).toHaveValue("LADI ADUWAK");
    await continueButton(page).click();
    await expect(visa.getByText("Visa country is required.")).toBeVisible();
    await expect(visa.getByText("Selling price is required.")).toBeVisible();
    await visa.getByRole("button", { name: "Remove" }).click();
    await expect(body.getByRole("region", { name: "Visa 1" })).toHaveCount(0);
  });
});

/** A day in Lagos, some days before today, as YYYY-MM-DD. */
function lagosDay(daysAgo: number): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lagos" }).format(new Date());
  const day = new Date(`${today}T12:00:00Z`);
  day.setUTCDate(day.getUTCDate() - daysAgo);
  return day.toISOString().slice(0, 10);
}

test.describe("the daily review", () => {
  test.use({ role: "peer" });

  test("the reviewer asks for changes, the submitter resubmits, then it is reviewed and locked", async ({ page, browser }) => {
    const pnr = uniquePnr();
    await submitCash(page, { pnr, selling: "50000", cost: "45000" });
    const url = page.url();
    const reference = (await main(page).getByText(/^TKT-\d{4}-\d{5}$/).textContent())!;

    // Tourism Accounts (Wale, in e2e) finds it on the Reviewed tab once it is reviewed.
    const accounts = await pageAs(browser, "warehouse");
    await accounts.goto(`/service-requests/review?day=${lagosToday()}`);
    await main(accounts).getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(main(accounts).getByText("No requests match")).toBeVisible();

    // Sam, the reviewer, sends it back.
    const reviewer = await pageAs(browser, "supervisor");
    await reviewer.goto(url);
    await main(reviewer).getByRole("button", { name: "Ask for changes" }).click();
    const ask = reviewer.getByRole("dialog", { name: "Ask for changes" });
    await ask.getByRole("textbox").fill("The cost price is wrong.");
    await ask.getByRole("button", { name: "Send back" }).click();
    await expectToast(reviewer, "Sent back to the submitter for changes.");
    await expect(main(reviewer).getByText("Changes requested", { exact: true }).first()).toBeVisible();

    // The submitter changes it and resubmits.
    await page.reload();
    const body = main(page);
    await expect(body.getByText("The reviewer asked for changes")).toBeVisible();
    // In the banner and in the history.
    await expect(body.getByText("The cost price is wrong.")).toHaveCount(2);
    await body.getByRole("link", { name: "Make the changes" }).click();
    await expect(body.getByRole("heading", { level: 1 })).toHaveText(`Change ${reference}`);
    await expectStep(page, "Review & submit");
    const steps = body.getByRole("navigation", { name: "Request steps" });
    await expect(steps.getByRole("button", { name: /Payment type/ })).toBeDisabled();
    await body.getByRole("button", { name: "Change Pricing" }).click();
    await expectStep(page, "Pricing");
    await field(body, "Cost price").fill("44000");
    await continueButton(page).click();
    await expectStep(page, "Payment");
    await continueButton(page).click();
    await body.getByRole("button", { name: "Resubmit" }).click();
    await expect(page).toHaveURL(url);
    await expectToast(page, `${reference} resubmitted.`);
    await expect(body.getByText(`${USERS.peer.name} changed it and resubmitted it`)).toBeVisible();
    await expect(body.locator("li", { hasText: /^Cost price: / })).toBeVisible();
    await expect(body.getByText("Awaiting review", { exact: true })).toBeVisible();

    // Sam reviews it; the submitter can no longer cancel it, and Accounts now sees it.
    await reviewer.reload();
    await main(reviewer).getByRole("button", { name: "Mark reviewed" }).click();
    await expectToast(reviewer, "Marked reviewed.");
    await expect(main(reviewer).getByText("Reviewed", { exact: true }).first()).toBeVisible();
    await reviewer.context().close();

    await page.reload();
    await expect(body.getByText("Reviewed", { exact: true }).first()).toBeVisible();
    await expect(body.getByRole("button", { name: "Cancel request" })).toHaveCount(0);

    await accounts.reload();
    await main(accounts).getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(main(accounts).getByText(reference)).toBeVisible();
    await accounts.context().close();
  });

  test("the reviewer reviews a past day at once, and Tourism Accounts sees it reviewed", async ({ browser }) => {
    const day = lagosDay(3);
    const reviewer = await pageAs(browser, "supervisor");
    await reviewer.goto(`/service-requests/review?day=${day}`);
    const reviewBody = main(reviewer);
    await expect(reviewBody.getByText("E2EDAY1")).toBeVisible();
    await expect(reviewBody.getByRole("button", { name: "Close day" })).toHaveCount(0);
    await reviewBody.getByRole("button", { name: /^Review all \(\d+\)$/ }).click();
    const confirm = reviewer.getByRole("dialog", { name: "Review the whole day" });
    await confirm.getByRole("button", { name: /^Mark \d+ reviewed$/ }).click();
    await expectToast(reviewer, /marked reviewed/);
    await expect(reviewBody.getByText("All reviewed").first()).toBeVisible();
    await reviewer.context().close();

    const accounts = await pageAs(browser, "warehouse");
    await accounts.goto(`/service-requests/review?day=${day}`);
    const body = main(accounts);
    await expect(body.getByText("E2EDAY1")).toBeVisible();
    await expect(body.getByText("All reviewed").first()).toBeVisible();
    // Days are no longer closed: the review is the lock.
    await expect(body.getByRole("button", { name: "Close day" })).toHaveCount(0);
    await expect(body.getByRole("button", { name: /^Review all/ })).toHaveCount(0);
    await accounts.context().close();
  });

  test("Tourism Accounts and Operations export the reviewed transactions", async ({ browser }) => {
    // Operations (here Logistics) exports too, so its head sees the button.
    const reviewer = await pageAs(browser, "supervisor");
    await reviewer.goto("/service-requests/review");
    await expect(main(reviewer).getByRole("heading", { name: "Daily review" })).toBeVisible();
    await expect(main(reviewer).getByRole("button", { name: "Export" })).toBeVisible();
    await reviewer.context().close();

    const accounts = await pageAs(browser, "warehouse");
    await accounts.goto(`/service-requests/review?day=${lagosDay(3)}`);
    await main(accounts).getByRole("button", { name: "Export" }).click();
    const dialog = accounts.getByRole("dialog", { name: "Export transactions" });
    await expect(dialog.getByLabel("From")).toHaveValue(lagosDay(3));

    // More than a year is refused before anything is asked of the server.
    await dialog.getByLabel("From").fill(lagosDay(400));
    await dialog.getByLabel("To").fill(lagosDay(0));
    await dialog.getByRole("button", { name: "Download" }).click();
    await expect(dialog.getByText("Export at most one year at a time.")).toBeVisible();

    await dialog.getByLabel("From").fill(lagosDay(3));
    const download = accounts.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download" }).click();
    const file = await download;
    expect(file.suggestedFilename()).toBe(`service-requests-${lagosDay(3)}-to-${lagosDay(0)}.xlsx`);
    await expectToast(accounts, /Downloaded service-requests-/);
    await expect(dialog).toHaveCount(0);

    // All time: no dates, no one-year limit.
    await main(accounts).getByRole("button", { name: "Export" }).click();
    await dialog.getByLabel("All time", { exact: true }).check();
    await expect(dialog.getByLabel("From")).toBeDisabled();
    const everything = accounts.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download" }).click();
    expect((await everything).suggestedFilename()).toBe(`service-requests-all-time-to-${lagosDay(0)}.xlsx`);
    await expect(dialog).toHaveCount(0);
    await accounts.context().close();
  });

  test("Exporters choose sheets and fields and share presets", async ({ browser }) => {
    const accounts = await pageAs(browser, "warehouse");
    await accounts.goto(`/service-requests/review?day=${lagosDay(1)}`);
    await main(accounts).getByRole("button", { name: "Export" }).click();
    const dialog = accounts.getByRole("dialog", { name: "Export transactions" });
    await dialog.getByLabel("Choose sheets and fields").check();

    // Everything starts ticked; Reference is always in the file.
    await expect(dialog.getByRole("checkbox", { name: "Tickets", exact: true })).toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: "Reference", exact: true })).toBeDisabled();

    // No sheet: nothing is asked of the server.
    for (const sheet of await dialog.getByRole("group", { name: "Sheets" }).getByRole("checkbox").all()) {
      await sheet.uncheck();
    }
    await expect(dialog.getByText("Choose a sheet to see its fields.")).toBeVisible();
    await dialog.getByRole("button", { name: "Download" }).click();
    await expect(dialog.getByText("Choose at least one sheet.")).toBeVisible();

    // Tickets and the summary, with a few fields found by name.
    await dialog.getByRole("checkbox", { name: "Tickets", exact: true }).check();
    await dialog.getByRole("checkbox", { name: "Summary", exact: true }).check();
    await dialog.getByRole("button", { name: "Clear" }).click();
    await dialog.getByLabel("Find a field").fill("pnr");
    await dialog.getByRole("checkbox", { name: "PNR", exact: true }).check();
    await dialog.getByLabel("Find a field").fill("");
    await dialog.getByRole("checkbox", { name: "Selling price (NGN)", exact: true }).check();

    // Saved as a preset for the team.
    const name = `E2E preset ${Date.now()}`;
    await dialog.getByRole("button", { name: "Save as new preset" }).click();
    await dialog.getByLabel("Preset name").fill(name);
    await dialog.getByRole("button", { name: "Save preset" }).click();
    await expectToast(accounts, `Saved the preset "${name}".`);
    await expect(dialog.getByLabel("Preset")).toContainText(name);

    const download = accounts.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download" }).click();
    const file = await download;
    expect(file.suggestedFilename()).toBe(`service-requests-${lagosDay(1)}.xlsx`);
    await accounts.context().close();

    // Someone else who exports picks it, but cannot change it.
    const operations = await pageAs(browser, "supervisor");
    await operations.goto("/service-requests/review");
    await main(operations).getByRole("button", { name: "Export" }).click();
    const theirs = operations.getByRole("dialog", { name: "Export transactions" });
    await theirs.getByLabel("Choose sheets and fields").check();
    await theirs.getByLabel("Preset").click();
    await operations.getByRole("option", { name: new RegExp(name) }).click();
    await expect(theirs.getByRole("checkbox", { name: "Hotels", exact: true })).not.toBeChecked();
    await expect(theirs.getByRole("checkbox", { name: "PNR", exact: true })).toBeChecked();
    await expect(theirs.getByRole("button", { name: "Delete" })).toHaveCount(0);
    await operations.context().close();

    // Whoever saved it deletes it.
    const owner = await pageAs(browser, "warehouse");
    await owner.goto("/service-requests/review");
    await main(owner).getByRole("button", { name: "Export" }).click();
    const again = owner.getByRole("dialog", { name: "Export transactions" });
    await again.getByLabel("Choose sheets and fields").check();
    await again.getByLabel("Preset").click();
    await owner.getByRole("option", { name }).click();
    owner.once("dialog", (confirm) => confirm.accept());
    await again.getByRole("button", { name: "Delete" }).click();
    await expectToast(owner, `Deleted the preset "${name}".`);
    await owner.context().close();
  });
});

test.describe("Tourism Accounts' tabs", () => {
  test.use({ role: "warehouse" });

  test("Requests has every request with an export of all; Reviewed has the reviewed ones", async ({ page, browser }) => {
    const submitter = await pageAs(browser, "peer");
    const pnr = uniquePnr();
    await submitCash(submitter, { pnr, selling: "60000", cost: "55000" });
    const path = new URL(submitter.url()).pathname;
    await submitter.context().close();

    await page.goto("/service-requests/requests");
    const nav = main(page).getByRole("navigation", { name: "Service Requests" });
    await expect(nav.getByRole("link")).toHaveText(["Requests", /^Payments to confirm\d*$/, "Reviewed", "Clients"]);
    await main(page).getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(main(page).getByText(pnr)).toBeVisible();

    // Not reviewed yet: on Requests, not on Reviewed.
    await nav.getByRole("link", { name: "Reviewed" }).click();
    await expect(main(page).getByRole("heading", { level: 1, name: "Reviewed" })).toBeVisible();
    await page.goto(`/service-requests/review?day=${lagosToday()}`);
    await main(page).getByRole("textbox", { name: "Search requests" }).fill(pnr);
    await expect(main(page).getByText("No requests match")).toBeVisible();

    // Opened, it can be read and commented on, not acted on.
    await page.goto(path);
    await expect(main(page).getByRole("textbox", { name: "Add a comment" })).toBeVisible();
    await expect(main(page).getByRole("button", { name: "Mark reviewed" })).toHaveCount(0);

    await page.goto("/service-requests/requests");
    await main(page).getByRole("button", { name: "Export" }).click();
    const dialog = page.getByRole("dialog", { name: "Export all requests" });
    await dialog.getByLabel("Choose sheets and fields").check();
    await expect(dialog.getByRole("checkbox", { name: "Waiting for", exact: true })).toBeChecked();
    await dialog.getByLabel("Every sheet and field").check();
    const download = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download" }).click();
    expect((await download).suggestedFilename()).toBe(`all-service-requests-${lagosToday()}.xlsx`);
  });
});

test.describe("a salesperson", () => {
  test.use({ role: "finance" });

  test("sees only their clients and those clients' requests, and can comment", async ({ page, browser }) => {
    const submitter = await pageAs(browser, "peer");
    const theirs = uniquePnr();
    const path = new URL(await submitOverLimit(submitter, theirs)).pathname;
    const other = uniquePnr();
    await submitCash(submitter, { pnr: other, selling: "60000", cost: "55000" });
    const otherPath = new URL(submitter.url()).pathname;
    await submitter.context().close();

    await page.goto("/service-requests");
    await expect(page).toHaveURL("/service-requests/requests");
    const body = main(page);
    await expect(body.getByRole("navigation", { name: "Service Requests" }).getByRole("link")).toHaveText(["Requests", "Clients"]);
    await body.getByRole("button", { name: "Export my clients" }).click();
    const dialog = page.getByRole("dialog", { name: "Export my clients' requests" });
    const download = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download" }).click();
    expect((await download).suggestedFilename()).toBe(`my-clients-requests-${lagosToday()}.xlsx`);
    await expect(body.getByRole("link", { name: "New request" })).toHaveCount(0);
    const search = body.getByRole("textbox", { name: "Search requests" });
    await search.fill(theirs);
    await expect(body.getByText(theirs)).toBeVisible();
    await search.fill(other);
    await expect(body.getByText("No requests match")).toBeVisible();

    await page.goto(path);
    await expect(body.getByRole("heading", { name: "Activity" })).toBeVisible();
    await body.getByRole("textbox", { name: "Add a comment" }).fill("The client is asking for an update.");
    await body.getByRole("button", { name: "Comment" }).click();
    await expect(body.getByText(`${USERS.finance.name} commented`)).toBeVisible();
    await expect(body.getByRole("button", { name: /approv|Cancel request|Void/i })).toHaveCount(0);
    await page.goto(otherPath);
    await expect(body.getByText("Request not available")).toBeVisible();

    await page.goto("/service-requests/clients");
    await expect(body.getByRole("link", { name: REQUEST_CLIENTS.tight.name })).toBeVisible();
    await expect(body.getByRole("link", { name: REQUEST_CLIENTS.roomy.name })).toHaveCount(0);
    await expect(body.getByRole("button", { name: "Add client" })).toHaveCount(0);
    await body.getByRole("link", { name: REQUEST_CLIENTS.tight.name }).click();
    await expect(body.getByRole("heading", { level: 1, name: REQUEST_CLIENTS.tight.name })).toBeVisible();
    await expect(body.getByRole("button", { name: "Edit client" })).toHaveCount(0);
  });
});

test.describe("the activity on a request", () => {
  test.use({ role: "peer" });

  test("is in the main body, the latest first, with the rest behind Show all", async ({ page }) => {
    await submitCash(page, { pnr: uniquePnr(), selling: "60000", cost: "55000" });
    const body = main(page);
    // Above the details.
    const activity = await body.getByRole("heading", { name: "Activity" }).boundingBox();
    const details = await body.getByRole("heading", { name: "Relationship" }).boundingBox();
    expect(activity!.y).toBeLessThan(details!.y);
    await expect(body.getByRole("button", { name: /^Show all/ })).toHaveCount(0);
    for (const text of ["One", "Two", "Three", "Four"]) {
      await body.getByRole("textbox", { name: "Add a comment" }).fill(`Note ${text}`);
      await body.getByRole("button", { name: "Comment" }).click();
      // Saved: the box empties, and the note is in the list.
      await expect(body.getByRole("textbox", { name: "Add a comment" })).toHaveValue("");
      await expect(body.getByText(`Note ${text}`)).toBeVisible();
    }
    await expect(body.getByText(`${USERS.peer.name} submitted the request`)).toHaveCount(0);
    await body.getByRole("button", { name: "Show all 5" }).click();
    await expect(body.getByText(`${USERS.peer.name} submitted the request`)).toBeVisible();
    await body.getByRole("button", { name: "Show only the latest" }).click();
    await expect(body.getByText(`${USERS.peer.name} submitted the request`)).toHaveCount(0);
  });
});

test.describe("the approval setup", () => {
  test("is for superusers only", async ({ browser }) => {
    const executive = await pageAs(browser, "director");
    await executive.goto("/service-requests/setup");
    await expect(executive).toHaveURL("/service-requests/requests");
    await executive.context().close();
  });

  test("lists each stage with its people, adds one person and removes them, and keeps the last one", async ({ browser }) => {
    const page = await pageAs(browser, "admin");
    await page.goto("/service-requests/setup");
    const body = main(page);
    const final = body.getByRole("region", { name: "Final approval" });
    await expect(final.getByText("Everyone with the role ED")).toBeVisible();
    await expect(final.getByText(USERS.director.name)).toBeVisible();

    // The last one stays: requests would wait forever.
    await final.getByRole("button", { name: /^Remove Everyone with the role ED/ }).click();
    const remove = page.getByRole("dialog", { name: "Remove from Final approval" });
    await remove.getByRole("button", { name: "Remove" }).click();
    await expect(remove.getByText(/Someone must be left in "Final approval"/)).toBeVisible();
    await remove.getByRole("button", { name: "Cancel" }).click();

    // The main ones are emailed at their turn (2026-12-22): ticked and unticked.
    const tick = final.getByRole("listitem").filter({ hasText: "Everyone with the role ED" }).getByLabel(/^Main: emailed at its turn/);
    await expect(tick).not.toBeChecked();
    // It saves first, then shows ticked.
    await tick.click();
    await expect(tick).toBeChecked();
    await page.reload();
    await expect(tick).toBeChecked();
    await tick.click();
    await expect(tick).not.toBeChecked();
    await expect(body.getByRole("region", { name: "Submits" }).getByLabel(/^Main/)).toHaveCount(0);

    // Hotels only, so no other test's requests change.
    await body.getByRole("button", { name: "Hotel booking" }).click();
    const told = body.getByRole("region", { name: "Told of every request" });
    await told.getByRole("button", { name: "Add to Told of every request" }).click();
    const add = page.getByRole("dialog", { name: "Add to Told of every request" });
    await add.getByRole("button", { name: "Add" }).click();
    await expect(add.getByText("Choose a person.")).toBeVisible();
    await add.getByLabel("Person").click();
    await page.getByPlaceholder("Search users...").fill("Lola");
    await page.getByRole("option", { name: /Lola Lead/ }).click();
    await expect(add.getByRole("checkbox", { name: "Hotel booking" })).toBeChecked();
    await expect(add.getByRole("checkbox", { name: "Ticket" })).not.toBeChecked();
    await add.getByRole("button", { name: "Add" }).click();
    await expect(add).toHaveCount(0);
    await expect(told.getByText(USERS.lead.name)).toBeVisible();

    await told.getByRole("button", { name: `Remove ${USERS.lead.name} from Told of every request` }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
    await expect(told.getByText(USERS.lead.name)).toHaveCount(0);

    // A whole unit: everyone in it now.
    await told.getByRole("button", { name: "Add to Told of every request" }).click();
    await add.getByLabel("Who").click();
    await page.getByRole("option", { name: "Everyone in a unit" }).click();
    await add.getByLabel("Unit").click();
    await page.getByRole("option", { name: /Client Sales/ }).click();
    await add.getByRole("button", { name: "Add" }).click();
    await expect(add).toHaveCount(0);
    await expect(told.getByText(USERS.finance.name)).toBeVisible();
    await told.getByRole("button", { name: /^Remove .*Client Sales/ }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
    await expect(told.getByText(USERS.finance.name)).toHaveCount(0);

    // The head of Operations' backup is set here too.
    const backups = body.getByRole("region", { name: "Backups" });
    await backups.getByRole("button", { name: "Add a backup" }).click();
    const backup = page.getByRole("dialog", { name: "Add a backup" });
    await backup.getByLabel("Person").click();
    await page.getByPlaceholder("Search users...").fill("Lola");
    await page.getByRole("option", { name: /Lola Lead/ }).click();
    await backup.getByRole("button", { name: "Add", exact: true }).click();
    await expect(backups.getByText(USERS.lead.name)).toBeVisible();
    await backups.getByRole("button", { name: `Remove the backup ${USERS.lead.name}` }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
    await expect(backups.getByText(USERS.lead.name)).toHaveCount(0);

    // Recorded in the audit log.
    await page.goto("/logs");
    await expect(main(page).getByText(/Lola Lead was removed from "Told of every request" for hotel booking requests/).first()).toBeVisible();
    await page.context().close();
  });

  test("has the client, Sales, email and wider access settings too", async ({ browser }) => {
    const page = await pageAs(browser, "admin");
    await page.goto("/service-requests/setup");
    const body = main(page);
    const sections = body.getByRole("group", { name: "Settings" });
    await expect(body.getByRole("heading", { name: "The steps of a request" })).toBeVisible();

    // A unit is given cash clients to view, then to edit, then nothing.
    await sections.getByRole("button", { name: /^Clients and Sales/ }).click();
    await expect(body.getByRole("region", { name: "Sales units" }).getByText(USERS.finance.name)).toBeVisible();
    const cash = body.getByRole("region", { name: "Cash clients" });
    await cash.getByRole("button", { name: "Add to Cash clients" }).click();
    const add = page.getByRole("dialog", { name: "Add to Cash clients" });
    await add.getByRole("button", { name: "Add" }).click();
    await expect(add.getByText("Choose a unit.")).toBeVisible();
    await add.getByRole("combobox", { name: "Unit" }).click();
    await page.getByRole("option", { name: /Client Sales/ }).click();
    await add.getByRole("button", { name: "Add" }).click();
    const row = cash.getByRole("listitem").filter({ hasText: "Client Sales" });
    await expect(row.getByText("Everyone in the unit can view")).toBeVisible();
    await cash.getByRole("button", { name: /^Change Client Sales/ }).click();
    const change = page.getByRole("dialog", { name: /Client Sales/ });
    await change.getByLabel("Everyone in the unit can add and edit").check();
    await change.getByRole("button", { name: "Save" }).click();
    await expect(row.getByText("Everyone in the unit can add and edit")).toBeVisible();
    await cash.getByRole("button", { name: /^Remove Client Sales/ }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
    await expect(row).toHaveCount(0);

    // A shared address, added and removed.
    await sections.getByRole("button", { name: /^Emails/ }).click();
    const emails = body.getByRole("region", { name: "Shared email addresses" });
    await emails.getByRole("button", { name: "Add a shared address" }).click();
    const email = page.getByRole("dialog", { name: "Add a shared address" });
    await email.getByRole("combobox", { name: "Unit" }).click();
    await page.getByRole("option", { name: /Client Sales/ }).click();
    await email.getByLabel("Email address").fill("sales-desk@e2e.test");
    await email.getByRole("textbox", { name: "Name", exact: true }).fill("Sales desk");
    await email.getByRole("button", { name: "Add" }).click();
    await expect(emails.getByText("sales-desk@e2e.test")).toBeVisible();
    await emails.getByRole("button", { name: "Remove sales-desk@e2e.test" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
    await expect(emails.getByText("sales-desk@e2e.test")).toHaveCount(0);

    // Who sees everything: the ED's role, and the superusers.
    await sections.getByRole("button", { name: /^Who sees everything/ }).click();
    await expect(body.getByRole("region", { name: "Executive roles" }).getByText(USERS.director.name)).toBeVisible();
    await expect(body.getByRole("region", { name: "Superusers" }).getByText(USERS.admin.name)).toBeVisible();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.context().close();
  });
});
