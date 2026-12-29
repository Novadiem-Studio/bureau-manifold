import coreWebVitals from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

const storageGlobals = [
  { name: "localStorage", message: "Nothing is persisted in the browser." },
  { name: "sessionStorage", message: "Nothing is persisted in the browser." },
];

const storageProperties = [
  { object: "window", property: "localStorage", message: "Nothing is persisted in the browser." },
  { object: "window", property: "sessionStorage", message: "Nothing is persisted in the browser." },
  { object: "document", property: "cookie", message: "Nothing is persisted in the browser." },
];

const fetchMessage = "Only src/lib/api/ calls fetch; use apiFetch or an endpoint function.";

const fetchProperties = [
  { object: "window", property: "fetch", message: fetchMessage },
  { object: "globalThis", property: "fetch", message: fetchMessage },
  { object: "self", property: "fetch", message: fetchMessage },
];

const config = [
  { ignores: [".next/**", "next-env.d.ts", "node_modules/**"] },
  ...coreWebVitals,
  ...typescript,
  {
    rules: {
      "no-restricted-globals": [
        "error",
        { name: "fetch", message: fetchMessage },
        ...storageGlobals,
      ],
      "no-restricted-properties": ["error", ...fetchProperties, ...storageProperties],
    },
  },
  {
    files: ["src/**"],
    rules: {
      "no-console": "error",
    },
  },
  {
    // A later entry replaces a rule's options, so the storage and cookie bans are listed again.
    files: ["src/lib/api/**"],
    rules: {
      "no-restricted-globals": ["error", ...storageGlobals],
      "no-restricted-properties": ["error", ...storageProperties],
    },
  },
];

export default config;
