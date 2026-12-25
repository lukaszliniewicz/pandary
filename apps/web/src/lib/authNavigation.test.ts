import { describe, expect, it } from "vitest";
import {
  authenticationLocation,
  authenticationRedirect,
  HELP_PATH,
  isAuthenticationPath,
  isPublicPath,
  RESET_PASSWORD_PATH,
  SHARED_PATH,
  returnLocation,
  safeReturnLocation,
} from "./authNavigation";

describe("authentication navigation", () => {
  it("builds distinct login and first-owner setup destinations", () => {
    expect(authenticationLocation(true, "/catalogue?focus=1")).toBe(
      "/login?returnTo=%2Fcatalogue%3Ffocus%3D1",
    );
    expect(authenticationLocation(false, "/capture#voice")).toBe(
      "/setup?returnTo=%2Fcapture%23voice",
    );
  });

  it("recognises only the two exact public authentication routes", () => {
    expect(isAuthenticationPath("/login")).toBe(true);
    expect(isAuthenticationPath("/setup")).toBe(true);
    expect(isAuthenticationPath("/login/help")).toBe(false);
    expect(isAuthenticationPath("/")).toBe(false);
    expect(isPublicPath("/login")).toBe(true);
    expect(isPublicPath("/setup")).toBe(true);
    expect(isPublicPath(HELP_PATH)).toBe(true);
    expect(isPublicPath("/help/more")).toBe(false);
  });

  it("leaves the password reset page alone, signed in or not", () => {
    const url = new URL("https://pandary.example/reset-password#token=abc");
    expect(isPublicPath(RESET_PASSWORD_PATH)).toBe(true);
    expect(isPublicPath(SHARED_PATH)).toBe(true);
    for (const state of [
      { status: "anonymous", bootstrapped: true },
      { status: "authenticated", mustChangePassword: false },
    ] as const)
      expect(authenticationRedirect(state, url)).toBeNull();
  });

  it("preserves an internal path, query, and fragment", () => {
    const url = new URL("https://example.test/catalogue?q=wrench#result");
    expect(returnLocation(url)).toBe("/catalogue?q=wrench#result");
    expect(safeReturnLocation("/catalogue?q=wrench#result")).toBe(
      "/catalogue?q=wrench#result",
    );
  });

  it.each([
    null,
    "",
    "https://evil.example/steal",
    "//evil.example/steal",
    "/\\evil.example/steal",
    "/login",
    "/setup?returnTo=%2Fcatalogue",
  ])("rejects unsafe or recursive return target %s", (candidate) => {
    expect(safeReturnLocation(candidate, "/capture")).toBe("/capture");
  });

  it("routes anonymous users according to server bootstrap state", () => {
    const protectedUrl = new URL(
      "https://pandary.example/catalogue?focus=1#recent",
    );
    expect(
      authenticationRedirect(
        { status: "anonymous", bootstrapped: true },
        protectedUrl,
      ),
    ).toBe("/login?returnTo=%2Fcatalogue%3Ffocus%3D1%23recent");
    expect(
      authenticationRedirect(
        { status: "anonymous", bootstrapped: false },
        protectedUrl,
      ),
    ).toBe("/setup?returnTo=%2Fcatalogue%3Ffocus%3D1%23recent");
  });

  it("leaves Help public without weakening protected-route redirects", () => {
    const helpUrl = new URL("https://pandary.example/help");
    expect(
      authenticationRedirect(
        { status: "anonymous", bootstrapped: false },
        helpUrl,
      ),
    ).toBeNull();
    expect(
      authenticationRedirect(
        { status: "anonymous", bootstrapped: true },
        helpUrl,
      ),
    ).toBeNull();
    expect(
      authenticationRedirect(
        { status: "anonymous", bootstrapped: true },
        new URL("https://pandary.example/settings"),
      ),
    ).toBe("/login?returnTo=%2Fsettings");
  });

  it("corrects an authentication route without nesting it in returnTo", () => {
    expect(
      authenticationRedirect(
        { status: "anonymous", bootstrapped: false },
        new URL(
          "https://pandary.example/login?returnTo=%2Fcatalogue%3Ffocus%3D1",
        ),
      ),
    ).toBe("/setup?returnTo=%2Fcatalogue%3Ffocus%3D1");
  });

  it("returns authenticated users and leaves forced-password sessions gated", () => {
    const loginUrl = new URL(
      "https://pandary.example/login?returnTo=%2Faccount",
    );
    expect(
      authenticationRedirect(
        { status: "authenticated", mustChangePassword: false },
        loginUrl,
      ),
    ).toBe("/account");
    expect(
      authenticationRedirect(
        { status: "authenticated", mustChangePassword: true },
        loginUrl,
      ),
    ).toBeNull();
    expect(
      authenticationRedirect(
        { status: "authenticated", mustChangePassword: false },
        new URL("https://pandary.example/catalogue"),
      ),
    ).toBeNull();
    expect(
      authenticationRedirect(
        { status: "loading" },
        new URL("https://pandary.example/catalogue"),
      ),
    ).toBeNull();
  });
});
