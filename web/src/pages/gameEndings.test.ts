import { describe, expect, it } from "vitest";
import type { GameEndings } from "@/api/generated/plyforge";
import { gameEndingRows } from "./gameEndings";

const NONE: GameEndings = {
  normal: 0,
  adjudication: 0,
  time_forfeit: 0,
  illegal_move: 0,
  disconnect: 0,
  stall: 0,
  interrupted: 0,
};

describe("gameEndingRows", () => {
  it("counts adjudications as normal and gives time forfeits a share of the games", () => {
    const rows = gameEndingRows({
      ...NONE,
      normal: 1180,
      adjudication: 20,
      time_forfeit: 9,
      illegal_move: 1,
      disconnect: 5,
      stall: 2,
    });
    expect(rows).toEqual([
      { label: "Normal", count: "1,200" },
      { label: "Time forfeits", count: "9 (0.7%)" },
      { label: "Crashes", count: "5" },
      { label: "Illegal moves", count: "1" },
      { label: "Stalls", count: "2" },
    ]);
  });

  it("shows interrupted games only when there are some", () => {
    const rows = gameEndingRows({ ...NONE, normal: 3, interrupted: 1 });
    expect(rows.at(-1)).toEqual({ label: "Interrupted", count: "1" });
  });

  it("gives no share before any game", () => {
    expect(gameEndingRows(NONE)[1]).toEqual({ label: "Time forfeits", count: "0" });
  });
});
