// Fails when src/locales is not what `pnpm i18n:extract` would write, and leaves
// the files as they were.
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";

const folder = new URL("../src/locales/", import.meta.url);
const before = new Map(
  readdirSync(folder)
    .filter((name) => name.endsWith(".po"))
    .map((name) => [name, readFileSync(new URL(name, folder), "utf8")]),
);

const stale = [];
try {
  execFileSync("pnpm", ["exec", "lingui", "extract", "--clean"], {
    stdio: ["ignore", "ignore", "inherit"],
    shell: process.platform === "win32",
  });
} finally {
  for (const [name, content] of before) {
    const file = new URL(name, folder);
    if (readFileSync(file, "utf8") === content) continue;
    stale.push(name);
    writeFileSync(file, content);
  }
}
if (stale.length) {
  console.error(`Out of date: ${stale.join(", ")}. Run pnpm i18n:extract.`);
  process.exitCode = 1;
}
