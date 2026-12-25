import { expect, test, type Page, type Route } from "@playwright/test";

const session = {
  account_id: "019fc000-0000-7000-8000-000000000010",
  workspace_id: "019fc000-0000-7000-8000-000000000011",
  session_id: "019fc000-0000-7000-8000-000000000012",
  device_id: null,
  role: "member",
  client_kind: "web",
  expires_at: "2026-09-08T08:00:00Z",
  account: {
    id: "019fc000-0000-7000-8000-000000000010",
    email: "member@example.test",
    display_name: "Garage member",
    must_change_password: false,
  },
  workspace: {
    id: "019fc000-0000-7000-8000-000000000011",
    name: "Garage",
    slug: "garage",
  },
};

interface AuthenticationMock {
  loginBody: () => Record<string, unknown> | null;
  bootstrapBody: () => Record<string, unknown> | null;
  bootstrapToken: () => string | null;
  setStatus: (status: BootstrapStatusMock) => void;
}

type BootstrapState =
  | "bootstrapped"
  | "available"
  | "expired"
  | "consumed"
  | "revoked"
  | "unavailable";

interface BootstrapStatusMock {
  bootstrapped: boolean;
  bootstrapTokenRequired: boolean;
  bootstrapAvailable: boolean;
  bootstrapState: BootstrapState;
  expiresAt: string | null;
  installationId: string | null;
  canonicalOrigin: string | null;
}

function bootstrapStatus(
  bootstrapState: BootstrapState,
  overrides: Partial<BootstrapStatusMock> = {},
): BootstrapStatusMock {
  const bootstrapped = bootstrapState === "bootstrapped";
  const available = bootstrapState === "available";
  return {
    bootstrapped,
    bootstrapTokenRequired: !bootstrapped && bootstrapState !== "unavailable",
    bootstrapAvailable: available,
    bootstrapState,
    expiresAt:
      bootstrapped || bootstrapState === "unavailable"
        ? null
        : "2026-08-11T08:00:00Z",
    installationId: "019fc000-0000-7000-8000-000000000001",
    canonicalOrigin: "https://pandary.example.test",
    ...overrides,
  };
}

async function mockAuthentication(
  page: Page,
  options: {
    bootstrapped?: boolean;
    authenticated?: boolean;
    status?: BootstrapStatusMock;
    bootstrapFailure?: {
      status: number;
      detail: string;
      statusAfter: BootstrapStatusMock;
    };
  },
): Promise<AuthenticationMock> {
  let authenticated = options.authenticated ?? false;
  let loginBody: Record<string, unknown> | null = null;
  let bootstrapBody: Record<string, unknown> | null = null;
  let bootstrapToken: string | null = null;
  let currentStatus =
    options.status ??
    bootstrapStatus(options.bootstrapped ? "bootstrapped" : "available");

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;

    if (path === "/api/v1/auth/me") {
      return authenticated
        ? json(route, session)
        : json(route, { detail: "Not authenticated" }, 401);
    }
    if (path === "/api/v1/auth/status") {
      return json(route, {
        bootstrapped: currentStatus.bootstrapped,
        bootstrap_token_required: currentStatus.bootstrapTokenRequired,
        bootstrap_available: currentStatus.bootstrapAvailable,
        bootstrap_state: currentStatus.bootstrapState,
        expires_at: currentStatus.expiresAt,
        installation_id: currentStatus.installationId,
        canonical_origin: currentStatus.canonicalOrigin,
      });
    }
    if (path === "/api/v1/auth/login") {
      loginBody = request.postDataJSON() as Record<string, unknown>;
      authenticated = true;
      return json(route, authResponse());
    }
    if (path === "/api/v1/auth/bootstrap") {
      bootstrapBody = request.postDataJSON() as Record<string, unknown>;
      bootstrapToken = request.headers()["x-pandary-bootstrap-token"] ?? null;
      if (options.bootstrapFailure) {
        currentStatus = options.bootstrapFailure.statusAfter;
        return json(
          route,
          { detail: options.bootstrapFailure.detail },
          options.bootstrapFailure.status,
        );
      }
      authenticated = true;
      currentStatus = bootstrapStatus("bootstrapped");
      return json(route, authResponse(), 201);
    }
    if (path === "/api/v1/health") return json(route, { status: "ok" });
    if (path === "/api/v1/review") return json(route, { proposals: [] });
    if (path === "/api/v1/identity/sessions") return json(route, []);
    if (path === "/api/v1/identity/devices") return json(route, []);
    return json(route, { detail: `Unmocked ${request.method()} ${path}` }, 501);
  });

  return {
    loginBody: () => loginBody,
    bootstrapBody: () => bootstrapBody,
    bootstrapToken: () => bootstrapToken,
    setStatus: (status) => {
      currentStatus = status;
    },
  };
}

function authResponse(): Record<string, unknown> {
  return {
    account: session.account,
    workspace: session.workspace,
    expires_at: session.expires_at,
    refresh_expires_at: null,
    role: session.role,
    csrf_token: "csrf-token",
    access_token: null,
    refresh_token: null,
    token_type: null,
  };
}

async function json(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

test("desktop chrome stays fixed while the app content owns scrolling", async ({
  page,
}) => {
  await mockAuthentication(page, { authenticated: true });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto("/");
  await page.locator(".app-frame").waitFor();
  await page.evaluate(() => {
    const main = document.querySelector<HTMLElement>(".main-content");
    if (!main) throw new Error("App content was not rendered");
    main.style.minHeight = "2120px";
  });

  const desktop = await page.evaluate(() => {
    const column = document.querySelector<HTMLElement>(".app-column");
    const main = document.querySelector<HTMLElement>(".main-content");
    if (!column || !main) throw new Error("App shell was not rendered");
    const before = main.getBoundingClientRect().top;
    column.scrollTop = 320;
    const after = main.getBoundingClientRect().top;
    window.scrollTo(0, 320);
    return {
      rootOverflow:
        document.documentElement.scrollHeight -
        document.documentElement.clientHeight,
      columnOverflow: column.scrollHeight - column.clientHeight,
      columnOverflowY: getComputedStyle(column).overflowY,
      columnScrollTop: column.scrollTop,
      contentDelta: before - after,
      windowScrollY: window.scrollY,
    };
  });

  expect(desktop.rootOverflow).toBeLessThanOrEqual(1);
  expect(desktop.columnOverflow).toBeGreaterThan(1000);
  expect(desktop.columnOverflowY).toBe("auto");
  expect(desktop.columnScrollTop).toBe(320);
  expect(desktop.contentDelta).toBe(320);
  expect(desktop.windowScrollY).toBe(0);

  await page.setViewportSize({ width: 390, height: 640 });
  const mobile = await page.evaluate(() => {
    const column = document.querySelector<HTMLElement>(".app-column");
    if (!column) throw new Error("App shell was not rendered");
    column.scrollTop = 0;
    window.scrollTo(0, 320);
    return {
      rootOverflow:
        document.documentElement.scrollHeight -
        document.documentElement.clientHeight,
      columnOverflowY: getComputedStyle(column).overflowY,
      columnScrollTop: column.scrollTop,
      windowScrollY: window.scrollY,
    };
  });

  expect(mobile.rootOverflow).toBeGreaterThan(1000);
  expect(mobile.columnOverflowY).toBe("visible");
  expect(mobile.columnScrollTop).toBe(0);
  expect(mobile.windowScrollY).toBe(320);
});

test("desktop navigation starts new content at the top", async ({ page }) => {
  await mockAuthentication(page, { authenticated: true });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto("/");
  await page.locator(".app-frame").waitFor();
  await page.evaluate(() => {
    const main = document.querySelector<HTMLElement>(".main-content");
    if (!main) throw new Error("App content was not rendered");
    main.style.minHeight = "2120px";
    const column = document.querySelector<HTMLElement>(".app-column");
    if (!column) throw new Error("App shell was not rendered");
    column.scrollTop = 320;
  });

  await page.getByRole("link", { name: "Places" }).click();
  await expect(page).toHaveURL("/places");
  await expect
    .poll(() =>
      page.locator(".app-column").evaluate((column) => column.scrollTop),
    )
    .toBe(0);

  await page.goBack();
  await expect(page).toHaveURL("/");
  await expect
    .poll(() =>
      page.locator(".app-column").evaluate((column) => column.scrollTop),
    )
    .toBe(320);
});

test("a protected deep link signs in on /login and returns exactly", async ({
  page,
}) => {
  const authentication = await mockAuthentication(page, { bootstrapped: true });

  await page.goto("/account?from=deep#security");
  await expect(page).toHaveURL(
    /\/login\?returnTo=%2Faccount%3Ffrom%3Ddeep%23security$/,
  );
  await expect(
    page.getByRole("heading", { name: "Sign in to Pandary" }),
  ).toBeVisible();

  await page.getByLabel("Email").fill("member@example.test");
  await page.getByRole("textbox", { name: "Password" }).fill("garage-password");
  await page.getByText("Choose a workspace").click();
  await page.getByLabel("Workspace slug").fill("garage");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page).toHaveURL("/account?from=deep#security");
  expect(authentication.loginBody()).toMatchObject({
    email: "member@example.test",
    password: "garage-password",
    workspace_slug: "garage",
    client_kind: "web",
  });
});

test("an empty server uses /setup and keeps the setup code out of JSON", async ({
  page,
}) => {
  const authentication = await mockAuthentication(page, {
    bootstrapped: false,
  });

  await page.goto("/capture?mode=thing");
  await expect(page).toHaveURL(/\/setup\?returnTo=%2Fcapture%3Fmode%3Dthing$/);
  await expect(page.getByText("https://pandary.example.test")).toBeVisible();
  await expect(
    page.locator('time[datetime="2026-08-11T08:00:00Z"]'),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Server setup code" })
    .fill("one-time-server-code");
  await page.getByLabel("Your name").fill("Owner");
  await page.getByLabel("Catalogue name").fill("Garage");
  await page.getByLabel("Email").fill("owner@example.test");
  await page
    .getByRole("textbox", { name: "Password" })
    .fill("correct horse battery staple");
  await page.getByRole("button", { name: "Create Pandary" }).click();

  await expect(page).toHaveURL("/capture?mode=thing");
  expect(authentication.bootstrapToken()).toBe("one-time-server-code");
  expect(authentication.bootstrapBody()).not.toHaveProperty("bootstrap_token");
});

test("a server-selected local setup creates the owner without exposing a setup code field", async ({
  page,
}) => {
  const authentication = await mockAuthentication(page, {
    status: bootstrapStatus("available", { bootstrapTokenRequired: false }),
  });

  await page.goto("/setup");

  await expect(
    page.getByRole("textbox", { name: "Server setup code" }),
  ).toHaveCount(0);
  await expect(
    page.getByText(
      "This server selected local setup without a code. That is a server setting, not a browser bypass.",
    ),
  ).toBeVisible();
  await page.getByLabel("Your name").fill("Owner");
  await page.getByLabel("Catalogue name").fill("Garage");
  await page.getByLabel("Email").fill("owner@example.test");
  await page
    .getByRole("textbox", { name: "Password" })
    .fill("correct horse battery staple");
  await page.getByRole("button", { name: "Create Pandary" }).click();

  await expect(page).toHaveURL("/");
  expect(authentication.bootstrapToken()).toBeNull();
});

for (const scenario of [
  {
    state: "expired",
    title: "The setup code expired",
    recovery: "sudo pandaryctl bootstrap-reissue",
  },
  {
    state: "revoked",
    title: "The setup code was revoked",
    recovery: "sudo pandaryctl bootstrap-reissue",
  },
  {
    state: "consumed",
    title: "The setup code was already used",
    recovery: "sudo pandaryctl bootstrap-reissue",
  },
  {
    state: "unavailable",
    title: "Server setup needs repair",
    recovery: "sudo pandaryctl repair",
  },
] as const) {
  test(`a ${scenario.state} capability cannot expose owner inputs`, async ({
    page,
  }) => {
    await mockAuthentication(page, { status: bootstrapStatus(scenario.state) });

    await page.goto("/setup");

    await expect(
      page.getByRole("heading", { name: scenario.title }),
    ).toBeVisible();
    await expect(page.getByText(scenario.recovery)).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Check again" }),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Connection and server help" }),
    ).toBeVisible();
    await expect(
      page.getByRole("textbox", { name: "Server setup code" }),
    ).toHaveCount(0);
    await expect(page.getByLabel("Your name")).toHaveCount(0);
    await expect(page.getByLabel("Catalogue name")).toHaveCount(0);
    await expect(page.getByLabel("Email")).toHaveCount(0);
    await expect(page.getByRole("textbox", { name: "Password" })).toHaveCount(
      0,
    );
    await expect(
      page.getByRole("button", { name: "Create Pandary" }),
    ).toHaveCount(0);
  });
}

test("a bootstrap expiry race refreshes setup status and retains the server error", async ({
  page,
}) => {
  const authentication = await mockAuthentication(page, {
    status: bootstrapStatus("available"),
    bootstrapFailure: {
      status: 410,
      detail: "Bootstrap capability is no longer available",
      statusAfter: bootstrapStatus("expired"),
    },
  });

  await page.goto("/setup");
  await page
    .getByRole("textbox", { name: "Server setup code" })
    .fill("one-time-server-code");
  await page.getByLabel("Your name").fill("Owner");
  await page.getByLabel("Catalogue name").fill("Garage");
  await page.getByLabel("Email").fill("owner@example.test");
  await page
    .getByRole("textbox", { name: "Password" })
    .fill("correct horse battery staple");
  await page.getByRole("button", { name: "Create Pandary" }).click();

  await expect(
    page.getByRole("heading", { name: "The setup code expired" }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toHaveText(
    "Bootstrap capability is no longer available",
  );
  await expect(page.getByLabel("Email")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Create Pandary" }),
  ).toHaveCount(0);

  authentication.setStatus(bootstrapStatus("available"));
  await page.getByRole("button", { name: "Check again" }).click();

  await expect(
    page.getByRole("textbox", { name: "Server setup code" }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Server setup code" }),
  ).toHaveValue("");
});

test("an authenticated user cannot be redirected off-site from /login", async ({
  page,
}) => {
  await mockAuthentication(page, { bootstrapped: true, authenticated: true });

  await page.goto("/login?returnTo=https%3A%2F%2Fevil.example%2Fsteal");

  await expect(page).toHaveURL("/");
});

test("Help stays available before the first owner is created", async ({
  page,
}) => {
  await mockAuthentication(page, { bootstrapped: false });

  await page.goto("/help");

  await expect(page).toHaveURL("/help");
  await expect(
    page.getByRole("heading", { name: "Connect Pandary safely." }),
  ).toBeVisible();
  await page
    .getByText("Enroll the local CA deliberately", { exact: true })
    .click();
  await expect(
    page.getByRole("link", { name: "Download local CA certificate" }),
  ).toHaveAttribute("href", "/pandary-local-ca.pem");
});

test("Help renders a bounded internal pairing URI as an Android QR code", async ({
  page,
}) => {
  await mockAuthentication(page, { bootstrapped: false });
  await page.route("**/pandary-pairing.txt", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/plain; charset=utf-8",
      body: "pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local",
    });
  });

  await page.goto("/help");

  await expect(
    page.getByRole("img", { name: "Android pairing QR code" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Download pairing file" }),
  ).toHaveAttribute("href", "/pandary-pairing.txt");
});

test("authenticated navigation includes Help", async ({ page }) => {
  await mockAuthentication(page, { bootstrapped: true, authenticated: true });

  await page.goto("/account");

  await expect(page.getByRole("link", { name: "Help" })).toBeVisible();
  await page.getByRole("link", { name: "Help" }).click();
  await expect(page).toHaveURL("/help");
});
