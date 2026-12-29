import { describe, expect, it } from "vitest";
import { isDestructiveOption, isPrimaryOption, optionLabel, sortedOptions } from "../checkpoints";

const option = (option_key: string, label = "From the API", ordinal = 1) => ({
  ordinal,
  option_key,
  label,
});

describe("optionLabel", () => {
  it("renames approve and revise on grill checkpoints only", () => {
    expect(optionLabel("grill", option("approve"))).toBe("Ratify Spec & Start Build");
    expect(optionLabel("grill", option("revise"))).toBe("Request Edits");
    expect(optionLabel("routine", option("approve"))).toBe("From the API");
  });

  it("uses the API label for any other key, prototype names included", () => {
    for (const key of ["hold", "constructor", "toString", "__proto__", "hasOwnProperty"]) {
      expect(optionLabel("grill", option(key))).toBe("From the API");
    }
  });
});

describe("sortedOptions", () => {
  it("orders by ordinal without changing the input", () => {
    const input = [option("b", "B", 2), option("a", "A", 1)];
    expect(sortedOptions(input).map((o) => o.option_key)).toEqual(["a", "b"]);
    expect(input.map((o) => o.option_key)).toEqual(["b", "a"]);
  });
});

describe("isDestructiveOption", () => {
  it("is true for cancel only", () => {
    expect(isDestructiveOption("cancel")).toBe(true);
    for (const key of ["approve", "hold", "retry", "revise", "accept", "keep", "shift", "Cancel"]) {
      expect(isDestructiveOption(key)).toBe(false);
    }
  });

  it("is false for prototype names", () => {
    for (const key of ["constructor", "toString", "__proto__", "hasOwnProperty"]) {
      expect(isDestructiveOption(key)).toBe(false);
    }
  });
});

describe("isPrimaryOption", () => {
  it("is true for approve only", () => {
    expect(isPrimaryOption("approve")).toBe(true);
    for (const key of ["cancel", "retry", "revise", "hold", "constructor"]) {
      expect(isPrimaryOption(key)).toBe(false);
    }
  });
});
