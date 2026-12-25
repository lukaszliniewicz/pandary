import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

async function seriousViolations(page: Page, what: string): Promise<string[]> {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  return results.violations
    .filter((violation) =>
      ["serious", "critical"].includes(violation.impact ?? ""),
    )
    .map(
      (violation) =>
        `${violation.id} (${violation.impact}) on ${what}: ${violation.nodes
          .slice(0, 3)
          .map((node) => node.target.join(" "))
          .join(" | ")}`,
    );
}

/** Fails on any serious or critical WCAG 2.2 AA violation axe can detect. */
export async function expectNoSeriousViolations(
  page: Page,
  what: string,
): Promise<void> {
  expect(await seriousViolations(page, what)).toEqual([]);
}

/**
 * Tabs through a page and lists every stop that a sighted keyboard user could
 * not find: off screen, invisible, or without any focus indicator.
 */
export async function lostTabStops(
  page: Page,
  stops: number,
): Promise<string[]> {
  const problems: string[] = [];
  await page.locator("body").click({ position: { x: 1, y: 1 } });
  for (let index = 0; index < stops; index += 1) {
    await page.keyboard.press("Tab");
    const problem = await page.evaluate(async () => {
      const element = document.activeElement as HTMLElement | null;
      if (!element || element === document.body) return null;
      // Some controls fade in on focus; judge them once they have.
      await Promise.race([
        Promise.allSettled(
          element.getAnimations().map((animation) => animation.finished),
        ),
        new Promise((resolve) => setTimeout(resolve, 500)),
      ]);
      const name =
        element.getAttribute("aria-label") ??
        element.textContent?.trim().slice(0, 40) ??
        "";
      const where = `${element.tagName.toLowerCase()}${element.className ? `.${String(element.className).split(" ")[0]}` : ""} "${name}"`;
      const rect = element.getBoundingClientRect();
      if (
        rect.width === 0 ||
        rect.height === 0 ||
        rect.right <= 0 ||
        rect.left >= window.innerWidth
      )
        return `off screen: ${where}`;
      const style = getComputedStyle(element);
      if (style.visibility === "hidden" || Number(style.opacity) === 0)
        return `invisible: ${where}`;
      const indicated =
        (style.outlineStyle !== "none" &&
          parseFloat(style.outlineWidth) > 0 &&
          style.outlineColor !== "rgba(0, 0, 0, 0)") ||
        style.boxShadow !== "none";
      return indicated ? null : `no focus indicator: ${where}`;
    });
    if (problem && !problems.includes(problem)) problems.push(problem);
  }
  return problems;
}

/**
 * Runs both checks at desktop, tablet and phone widths, then restores the
 * window, so a spec can check a state it has already set up.
 */
export async function expectAccessibleAtEveryWidth(
  page: Page,
  what: string,
): Promise<void> {
  const original = page.viewportSize();
  // Collected, so one run names every problem rather than the first.
  const problems: string[] = [];
  for (const width of [1280, 768, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const where = `${what} at ${width}px`;
    problems.push(...(await seriousViolations(page, where)));
    for (const stop of await lostTabStops(page, 45))
      problems.push(`${stop} on ${where}`);
  }
  if (original) await page.setViewportSize(original);
  expect(problems).toEqual([]);
}
