import { describe, expect, it } from "vitest";
import { ApiProblem } from "@/api/fetcher";
import { problemMessages } from "./problems";

const LABELS = { alpha: "α", elo1: "Elo1" };

function invalid(errors: ApiProblem["errors"]): ApiProblem {
  return new ApiProblem({
    type: "validation-error",
    title: "Unprocessable Content",
    status: 422,
    errors,
  });
}

describe("problemMessages", () => {
  it("names the field of each validation issue by its label", () => {
    const problem = invalid([
      {
        loc: ["body", "sprt", "alpha"],
        msg: "Input should be greater than 0",
        type: "greater_than",
      },
      {
        loc: ["body", "sprt", "elo1"],
        msg: "Input should be less than or equal to 200",
        type: "less_than_equal",
      },
    ]);

    expect(problemMessages(problem, LABELS)).toEqual([
      "α: Input should be greater than 0.",
      "Elo1: Input should be less than or equal to 200.",
    ]);
  });

  it("gives a validator's own sentence as it is", () => {
    const problem = invalid([
      { loc: ["body", "sprt"], msg: "Elo1 must be greater than Elo0.", type: "value_error" },
    ]);

    expect(problemMessages(problem, LABELS)).toEqual(["Elo1 must be greater than Elo0."]);
  });

  it("falls back to the field's own name without a label", () => {
    const problem = invalid([
      { loc: ["body", "tc"], msg: "String should match pattern", type: "string_pattern_mismatch" },
    ]);

    expect(problemMessages(problem, LABELS)).toEqual(["tc: String should match pattern."]);
  });

  it("gives any other error's message", () => {
    expect(problemMessages(new Error("Network down"), LABELS)).toEqual(["Network down"]);
  });
});
