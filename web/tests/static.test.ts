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

  it("fails any test with an unmatched fake request, from the shared afterEach", () => {
    // Comments stripped first, so a commented-out call cannot satisfy the check.
    const setup = readFileSync(join(testsRoot, "setup.ts"), "utf8")
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/\/\/[^\n]*/g, "");
    // The body of the afterEach callback: arrow (async or not) or function form, up to the
    // brace that closes the afterEach call.
    const body = /afterEach\(\s*(?:async\s*)?(?:\(\)\s*=>|function\s*\w*\s*\(\))\s*\{([\s\S]*)\}\s*\)/.exec(
      setup,
    )?.[1];
    expect(body).toMatch(/(^|[;{}\s])assertNoUnmatchedRequests\(\);/);
  });

  it("ships loader keyframes and a reduced-motion rule in globals.css", () => {
    const css = readFileSync(join(srcRoot, "app", "globals.css"), "utf8");
    expect(css).toMatch(/@keyframes\s+loader-/);
    expect(css).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  });
});
