// @vitest-environment node
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const webRoot = fileURLToPath(new URL("..", import.meta.url));
const srcRoot = join(webRoot, "src");
const testsRoot = join(webRoot, "tests");
const apiRoot = join(srcRoot, "lib", "api") + sep;

function listFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? listFiles(full) : [full];
  });
}

function offenders(files: string[], test: (text: string, file: string) => boolean): string[] {
  return files
    .filter((file) => test(readFileSync(file, "utf8"), file))
    .map((file) => relative(webRoot, file));
}

/**
 * True when the first `afterEach(...)` callback's own body, found by brace matching, calls
 * assertNoUnmatchedRequests() as a statement. Comments are stripped first.
 * shortcut: braces inside string literals are not special-cased; setup.ts has none.
 */
function assertsInAfterEach(source: string): boolean {
  const code = source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, "");
  const call = /afterEach\(\s*(?:async\s*)?(?:\(\)\s*=>|function\s*\w*\s*\(\))\s*\{/.exec(code);
  if (call === null) {
    return false;
  }
  const open = call.index + call[0].length - 1;
  let depth = 0;
  for (let i = open; i < code.length; i += 1) {
    if (code[i] === "{") {
      depth += 1;
    } else if (code[i] === "}") {
      depth -= 1;
      if (depth === 0) {
        return /(^|[;{}\s])assertNoUnmatchedRequests\(\);/.test(code.slice(open + 1, i));
      }
    }
  }
  return false;
}

const srcFiles = listFiles(srcRoot);
const scannedFiles = [...srcFiles, ...listFiles(testsRoot)];

describe("static scan", () => {
  it("finds files to scan", () => {
    expect(srcFiles.length).toBeGreaterThan(0);
  });

  it("has no JWT-shaped literal under src or tests", () => {
    const jwt = /eyJ[A-Za-z0-9_-]{10,}\./;
    expect(offenders(scannedFiles, (text) => jwt.test(text))).toEqual([]);
  });

  it("has no public env prefix under src or tests", () => {
    const needle = ["NEXT", "PUBLIC_"].join("_");
    expect(offenders(scannedFiles, (text) => text.includes(needle))).toEqual([]);
  });

  it("keeps browser storage and cookies out of src", () => {
    const banned = ["localStorage", "sessionStorage", "document.cookie"];
    expect(offenders(srcFiles, (text) => banned.some((word) => text.includes(word)))).toEqual([]);
  });

  it("calls fetch only inside src/lib/api", () => {
    expect(
      offenders(srcFiles, (text, file) => !file.startsWith(apiRoot) && text.includes("fetch(")),
    ).toEqual([]);
  });

  it("sets inner HTML only in SpecMarkdown, through markdown-it with html and images off", () => {
    const specMarkdown = join(srcRoot, "components", "intake", "SpecMarkdown.tsx");
    const isTest = (file: string) => file.includes(`${sep}__tests__${sep}`);
    expect(
      offenders(
        srcFiles,
        (text, file) => file !== specMarkdown && !isTest(file) && text.includes("dangerouslySetInnerHTML"),
      ),
    ).toEqual([]);
    expect(readFileSync(specMarkdown, "utf8")).toMatch(
      /new MarkdownIt\(\{ html: false, linkify: false \}\)/,
    );
    expect(readFileSync(specMarkdown, "utf8")).toMatch(/^markdown\.disable\("image"\);$/m);
    // Links leave the console in a new tab, never in place of it.
    expect(readFileSync(specMarkdown, "utf8")).toMatch(/^markdown\.renderer\.rules\.link_open = /m);
    expect(readFileSync(specMarkdown, "utf8")).toMatch(/attrSet\("rel", "noopener noreferrer"\)/);
  });

  it("fails any test with an unmatched fake request, from the shared afterEach", () => {
    expect(assertsInAfterEach(readFileSync(join(testsRoot, "setup.ts"), "utf8"))).toBe(true);
  });

  it("refuses an unmatched-request check that sits anywhere but the afterEach body", () => {
    const head = 'import { afterAll, afterEach } from "vitest";\n';
    const good = `${head}afterEach(() => {\n  cleanup();\n  assertNoUnmatchedRequests();\n});\n`;
    expect(assertsInAfterEach(good)).toBe(true);
    expect(assertsInAfterEach(good.replace("afterEach(() =>", "afterEach(async () =>"))).toBe(true);
    expect(assertsInAfterEach(good.replace("() =>", "function () "))).toBe(true);
    // Moved into a later afterAll: the afterEach body no longer has it.
    expect(
      assertsInAfterEach(
        `${head}afterEach(() => {\n  cleanup();\n});\nafterAll(() => {\n  assertNoUnmatchedRequests();\n});\n`,
      ),
    ).toBe(false);
    expect(assertsInAfterEach(good.replace("  assertNoUnmatchedRequests();", "  // assertNoUnmatchedRequests();"))).toBe(false);
    expect(
      assertsInAfterEach(good.replace("  assertNoUnmatchedRequests();", "  /* assertNoUnmatchedRequests(); */")),
    ).toBe(false);
  });

  it("ships loader keyframes and a reduced-motion rule in globals.css", () => {
    const css = readFileSync(join(srcRoot, "app", "globals.css"), "utf8");
    expect(css).toMatch(/@keyframes\s+loader-/);
    expect(css).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  });

  it("draws form-control borders at 3:1 or more, dark native controls and a pointer on live buttons", () => {
    const css = readFileSync(join(srcRoot, "app", "globals.css"), "utf8");
    const token = (name: string): string => {
      const match = new RegExp(`--color-${name}:\\s*(#[0-9a-f]{6});`).exec(css);
      expect(match, name).not.toBeNull();
      return match![1]!;
    };
    const luminance = (hex: string): number => {
      const [r, g, b] = [1, 3, 5].map((i) => {
        const v = parseInt(hex.slice(i, i + 2), 16) / 255;
        return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
      }) as [number, number, number];
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const contrast = (a: string, b: string): number => {
      const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
      return (hi + 0.05) / (lo + 0.05);
    };
    for (const background of ["panel", "panel-raised"]) {
      expect(contrast(token("line-strong"), token(background))).toBeGreaterThanOrEqual(3);
    }
    expect(css).toMatch(/^html \{\s*(\/\*[^*]*\*\/\s*)?color-scheme: dark;/m);
    expect(css).toMatch(/button:not\(:disabled\) \{\s*cursor: pointer;/);
    // Outline buttons show hover through the border, at 3:1 or more against the panels, and the
    // rule sits outside the base layer so the border-line utility cannot win over it.
    expect(css).toMatch(
      /@media \(hover: hover\) \{\s*button\.border-line:not\(:disabled\):not\(\[aria-pressed="true"\]\):hover \{\s*border-color: var\(--color-ink-muted\);/,
    );
    const baseStart = css.indexOf("@layer base {");
    const baseBlock = css.slice(baseStart, css.indexOf("\n}\n", baseStart));
    expect(baseStart).toBeGreaterThan(-1);
    expect(baseBlock).not.toContain("button.border-line");
    for (const background of ["panel", "panel-raised"]) {
      expect(contrast(token("ink-muted"), token(background))).toBeGreaterThanOrEqual(3);
    }
  });
});
