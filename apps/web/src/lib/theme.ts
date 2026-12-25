import { browser } from "$app/environment";
import { writable } from "svelte/store";

export type ThemePreference = "system" | "light" | "dark";

function readPreference(): ThemePreference {
  if (!browser) return "system";
  const value = localStorage.getItem("pandary-theme");
  return value === "light" || value === "dark" ? value : "system";
}

function applyPreference(preference: ThemePreference): void {
  if (!browser) return;
  const dark =
    preference === "dark" ||
    (preference === "system" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.documentElement.dataset.themePreference = preference;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", dark ? "#232127" : "#f2ede3");
  localStorage.setItem("pandary-theme", preference);
}

export const themePreference = writable<ThemePreference>(readPreference());

if (browser) {
  themePreference.subscribe(applyPreference);
  window
    .matchMedia("(prefers-color-scheme: dark)")
    .addEventListener("change", () => {
      if (readPreference() === "system") applyPreference("system");
    });
}

export function setTheme(preference: ThemePreference): void {
  themePreference.set(preference);
}

export function cycleTheme(preference: ThemePreference): void {
  const next: Record<ThemePreference, ThemePreference> = {
    system: "light",
    light: "dark",
    dark: "system",
  };
  setTheme(next[preference]);
}
