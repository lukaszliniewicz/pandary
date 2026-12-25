import { expect, test, type Page } from "@playwright/test";

const id = (suffix: string) => `019fc000-0000-7000-8000-0000000000${suffix}`;

async function mockApi(page: Page): Promise<string[]> {
  const asked: string[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    asked.push(route.request().headers()["accept-language"] ?? "");
    const body =
      path === "/api/v1/auth/me"
        ? {
            account_id: id("10"),
            workspace_id: id("11"),
            session_id: id("12"),
            device_id: null,
            role: "owner",
            client_kind: "web",
            expires_at: "2027-10-01T00:00:00Z",
            account: {
              id: id("10"),
              email: "owner@example.test",
              display_name: "Test owner",
              must_change_password: false,
            },
            workspace: { id: id("11"), name: "Workshop", slug: "workshop" },
          }
        : [];
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  return asked;
}

test.describe("in a Polish browser", () => {
  test.use({ locale: "pl-PL" });

  test("Pandary speaks Polish until another language is chosen", async ({
    page,
  }) => {
    const asked = await mockApi(page);
    await page.goto("/account");

    await expect(page.locator("html")).toHaveAttribute("lang", "pl");
    await expect(page.getByLabel("Język")).toBeVisible();
    expect(new Set(asked)).toEqual(new Set(["pl-PL"]));

    asked.length = 0;
    await page.getByLabel("Język").selectOption({ label: "English" });

    await expect(page.locator("html")).toHaveAttribute("lang", "en");
    await expect(page.getByLabel("Language")).toBeVisible();
    await page.reload();
    await expect(page.getByLabel("Language")).toBeVisible();
    expect(asked.at(-1)).toMatch(/^en/);
  });
});

test("a language Pandary does not have falls back to English", async ({
  browser,
}) => {
  const context = await browser.newContext({ locale: "sv-SE" });
  const page = await context.newPage();
  await mockApi(page);
  await page.goto("/account");

  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByLabel("Language")).toBeVisible();
  await context.close();
});
