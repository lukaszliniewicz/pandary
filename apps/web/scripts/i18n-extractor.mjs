// Collects the messages in t(), tc() and rich() calls for `lingui extract`, from
// Svelte components and TypeScript modules alike.
import { parse } from "svelte/compiler";

const CALLS = new Set(["t", "tc", "rich"]);

/** The text of a string written out in the source, or null for anything else. */
function literal(node) {
  if (node?.type === "Literal" && typeof node.value === "string")
    return node.value;
  if (node?.type === "TemplateLiteral" && node.expressions.length === 0)
    return node.quasis[0].value.cooked;
  return null;
}

/** @param {unknown} node @param {(node: any) => void} visit */
function walk(node, visit) {
  if (!node || typeof node !== "object") return;
  if (Array.isArray(node)) {
    for (const child of node) walk(child, visit);
    return;
  }
  if (typeof node.type === "string") visit(node);
  for (const key in node)
    if (key !== "metadata" && key !== "loc") walk(node[key], visit);
}

export const extractor = {
  match: (filename) => /\.(svelte|ts)$/.test(filename),

  extract(filename, code, onMessage) {
    if (filename.endsWith("i18n/index.ts")) return;
    const source = filename.endsWith(".svelte")
      ? code
      : `<script lang="ts">${code.replaceAll("</script", "<\\/script")}</script>`;
    walk(parse(source, { modern: true, filename }), (node) => {
      if (node.type !== "CallExpression") return;
      if (node.callee.type !== "Identifier" || !CALLS.has(node.callee.name))
        return;
      const line = source.slice(0, node.start).split("\n").length;
      const texts = node.arguments
        .slice(0, node.callee.name === "tc" ? 2 : 1)
        .map(literal);
      if (texts.includes(null))
        throw new Error(
          `${filename}:${line}: ${node.callee.name}() needs its text written out in the call.`,
        );
      const message = texts.at(-1);
      onMessage({
        id: texts.join("|"),
        message: texts.length > 1 ? message : undefined,
        origin: [filename, line],
      });
    });
  },
};
