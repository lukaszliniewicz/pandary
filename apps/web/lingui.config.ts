import { defineConfig } from "@lingui/conf";
import { formatter } from "@lingui/format-po";

import { extractor } from "./scripts/i18n-extractor.mjs";

export default defineConfig({
  sourceLocale: "en",
  locales: ["pl"],
  catalogs: [
    {
      path: "<rootDir>/src/locales/{locale}",
      include: ["<rootDir>/src"],
      exclude: ["**/*.test.ts", "**/*.gen.ts"],
    },
  ],
  extractors: [extractor],
  format: formatter({ lineNumbers: false, explicitIdAsDefault: true }),
  orderBy: "origin",
});
