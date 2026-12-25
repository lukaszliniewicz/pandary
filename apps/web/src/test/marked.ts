// Only for `vitest --mode marked`: writes down every text on screen that did not go
// through t(). See "Languages" in CONTRIBUTING.md.
import { appendFileSync } from "node:fs";

import { beforeAll, expect } from "vitest";

const MARK = "\uFEFF";
const ATTRIBUTES = ["aria-label", "title", "placeholder", "alt"];

function check(text: string | null, where: Element | null) {
  if (!text || text.includes(MARK) || !/\p{L}{2,}/u.test(text)) return;
  if (where?.closest("script, style, code, pre, svg")) return;
  const place = where?.closest("[class]")?.getAttribute("class") ?? "";
  const file = expect.getState().testPath?.split("/src/")[1] ?? "";
  appendFileSync(
    process.env.PANDARY_MARKED_LOG ?? "marked.log",
    `${file}\t${where?.tagName.toLowerCase()}.${place.split(/\s+/)[0]}\t${text.trim().replace(/\s+/g, " ")}\n`,
  );
}

function checkTree(node: Node) {
  if (node.nodeType === 3) check(node.nodeValue, node.parentElement);
  if (node.nodeType !== 1) return;
  for (const name of ATTRIBUTES)
    check((node as Element).getAttribute(name), node as Element);
  node.childNodes.forEach(checkTree);
}

beforeAll(() => {
  if (typeof document === "undefined") return;
  new MutationObserver((records) => {
    for (const record of records) {
      if (record.type === "childList") record.addedNodes.forEach(checkTree);
      else checkTree(record.target);
    }
  }).observe(document, {
    subtree: true,
    childList: true,
    characterData: true,
    attributes: true,
    attributeFilter: ATTRIBUTES,
  });
});
