import type { GameEndings } from "@/api/generated/plyforge";
import { count, share } from "@/lib/format";

export interface GameEndingRow {
  label: string;
  count: string;
}

/**
 * The Game endings section's rows. Each is a normal result; fastchess's `disconnect`
 * is an engine that crashed, and a stall one that stopped answering.
 */
export function gameEndingRows(endings: GameEndings): GameEndingRow[] {
  const games = Object.values(endings).reduce((sum, n) => sum + n, 0);
  const forfeits = endings.time_forfeit;
  const forfeitShare = share(forfeits, games);
  const rows = [
    { label: "Normal", count: count(endings.normal + endings.adjudication) },
    {
      label: "Time forfeits",
      count: forfeitShare === null ? count(forfeits) : `${count(forfeits)} (${forfeitShare})`,
    },
    { label: "Crashes", count: count(endings.disconnect) },
    { label: "Illegal moves", count: count(endings.illegal_move) },
    { label: "Stalls", count: count(endings.stall) },
  ];
  if (endings.interrupted > 0) {
    rows.push({ label: "Interrupted", count: count(endings.interrupted) });
  }
  return rows;
}
