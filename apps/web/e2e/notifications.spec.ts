import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const session = {
  account_id: "019fc000-0000-7000-8000-000000000010",
  workspace_id: "019fc000-0000-7000-8000-000000000011",
  session_id: "019fc000-0000-7000-8000-000000000012",
  device_id: null,
  role: "member",
  client_kind: "web",
  expires_at: "2027-10-01T00:00:00Z",
  account: {
    id: "019fc000-0000-7000-8000-000000000010",
    email: "owner@example.test",
    display_name: "Test owner",
    must_change_password: false,
  },
  workspace: {
    id: "019fc000-0000-7000-8000-000000000011",
    name: "Home",
    slug: "home",
  },
};

for (const width of [1280, 390]) {
  test(`adds a notification channel and tests it at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const channels: Record<string, unknown>[] = [
      {
        id: "channel-1",
        kind: "webhook",
        format: "gotify",
        display_name: "Kitchen tablet",
        endpoint: "https://gotify.example.test",
        credential_present: true,
        events: ["due"],
        enabled: false,
        send_hour: 7,
        time_zone: "Europe/Warsaw",
        version: 1,
        last_success_at: null,
        last_error: "The service answered with 401.",
        last_error_at: "2026-12-22T07:00:00Z",
      },
    ];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/v1", "");
      let body: unknown = [];
      if (path === "/auth/me") body = session;
      if (path === "/health") body = { status: "ok" };
      if (path === "/notification-channels/options")
        body = { email_available: true, email_address: "owner@example.test" };
      if (path === "/notification-channels") {
        if (request.method() === "POST") {
          const channel = {
            ...request.postDataJSON(),
            id: "channel-2",
            kind: "webhook",
            credential_present: false,
            version: 1,
            last_success_at: null,
            last_error: null,
            last_error_at: null,
          };
          channels.push(channel);
          body = channel;
        } else body = channels;
      }
      if (path.endsWith("/test")) {
        channels[1]!.last_success_at = "2026-12-23T08:00:00Z";
        body = { success: true, detail: "Delivered.", status_code: 200 };
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/account?tab=notifications");
    await expect(page.getByText("Not delivered")).toBeVisible();
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByText("To owner@example.test")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`email-${width}.png`) });
    await page.getByLabel(/^Send with/).selectOption("ntfy");
    await page
      .getByLabel("Address of the topic")
      .fill("https://ntfy.example.test/things");
    await page.getByLabel(/^Name/).fill("My phone");
    await page.screenshot({ path: testInfo.outputPath(`editor-${width}.png`) });
    const editor = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
      .analyze();
    expect(editor.violations).toEqual([]);
    await page.getByRole("button", { name: "Save" }).click();
    await page.getByRole("button", { name: "Send a test" }).last().click();
    await expect(page.getByText("Test sent.")).toBeVisible();
    await expect(page.getByText("Last sent")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`list-${width}.png`) });
    const list = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
      .analyze();
    expect(list.violations).toEqual([]);
  });
}
