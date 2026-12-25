import js from "@eslint/js";
import ts from "typescript-eslint";
import svelte from "eslint-plugin-svelte";
import prettier from "eslint-config-prettier";

// Text somebody reads has to go through t(). Names and examples stay as they are.
const NAMES =
  "Pandary|Anthropic|Vertex|OpenAI|Xiaomi|LM Studio|Open Library|Google Books|Jina|google|anthropic|global$|sudo";
const PROSE = `/^(?!\\s*(${NAMES})).*(^|\\s)\\p{Lu}?\\p{Ll}{2,}[.,:;!?…]*(\\s|$)/su`;

export default ts.config(
  {
    ignores: [
      "**/node_modules/**",
      "**/.svelte-kit/**",
      "**/build/**",
      "**/test-results/**",
      "graphify-out/**",
      "src/lib/api/openapi.gen.ts",
      ".artifacts/**",
    ],
  },
  {
    files: ["**/*.{js,ts,svelte}"],
    extends: [js.configs.recommended, ...ts.configs.recommended],
  },
  ...svelte.configs["flat/recommended"],
  {
    files: ["**/*.svelte", "**/*.svelte.ts", "**/*.svelte.js"],
    languageOptions: { parserOptions: { parser: ts.parser } },
  },
  {
    files: ["src/**/*.{ts,svelte}"],
    ignores: ["src/**/*.{test,spec}.ts"],
    languageOptions: {
      parserOptions: {
        projectService: true,
        extraFileExtensions: [".svelte"],
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      "@typescript-eslint/no-floating-promises": "error",
      "@typescript-eslint/no-misused-promises": "error",
    },
  },
  {
    files: ["**/*.{js,ts,svelte}"],
    languageOptions: {
      globals: {
        window: "readonly",
        document: "readonly",
        navigator: "readonly",
        console: "readonly",
        URL: "readonly",
        URLSearchParams: "readonly",
        fetch: "readonly",
        setTimeout: "readonly",
        clearTimeout: "readonly",
        setInterval: "readonly",
        clearInterval: "readonly",
        Blob: "readonly",
        File: "readonly",
        FormData: "readonly",
        Headers: "readonly",
        Request: "readonly",
        Response: "readonly",
        AbortController: "readonly",
        crypto: "readonly",
        structuredClone: "readonly",
        CustomEvent: "readonly",
        HTMLElement: "readonly",
        Event: "readonly",
        KeyboardEvent: "readonly",
        Node: "readonly",
        HTMLInputElement: "readonly",
        process: "readonly",
        Buffer: "readonly",
      },
    },
  },
  {
    files: ["**/*.svelte"],
    // One $props declaration may mix a mutable $bindable value and readonly props.
    rules: { "prefer-const": ["error", { destructuring: "all" }] },
  },
  {
    // The package's index pulls in every icon, which makes each page test and
    // the development server wait for thousands of files.
    files: ["src/**/*.{ts,svelte}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          name: "@lucide/svelte",
          message: "Import the icon itself: @lucide/svelte/icons/<name>.",
        },
      ],
    },
  },
  {
    files: ["src/**/*.svelte"],
    ignores: [
      "src/routes/design/**",
      "src/lib/components/fixtures/**",
      "src/test/**",
    ],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: `:not(SvelteStyleElement, SvelteScriptElement) > SvelteText[value=${PROSE}]`,
          message: 'Put text for people in t("…") from $lib/i18n.',
        },
        {
          selector: `SvelteAttribute[key.name=/^(alt|aria-label|aria-description|placeholder|title|label|description)$/] > SvelteLiteral[value=${PROSE}]`,
          message: 'Put text for people in t("…") from $lib/i18n.',
        },
      ],
    },
  },
  prettier,
);
