import { keepPreviousData } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { useListLeaderboard } from "@/api/generated";
import type { LeaderboardRow } from "@/api/generated/model";
import { itemLink } from "@/components/ui/link";
import { count, dayLabel } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Badge } from "./Badge";
import { PageHeader } from "./Field";
import { Pager } from "./Pager";
import { ROLE_LABELS } from "./userLabels";

const route = getRouteApi("/_app");

const PAGE = 50;

const HEADINGS = [
  ["#", "text-right"],
  ["Member", ""],
  ["Role", ""],
  ["Active workers", "text-right"],
  ["Games 7d", "text-right"],
  ["Games 30d", "text-right"],
  ["Games", "text-right"],
  ["CPU-hours", "text-right"],
  ["Tests", "text-right"],
  ["Engines", "text-right"],
  ["Joined", ""],
] as const;

/** Every member's contribution, most games over 30 days first. */
export function Leaderboard() {
  const [deactivated, setDeactivated] = useState(false);
  const [offset, setOffset] = useState(0);
  const board = useListLeaderboard(
    { deactivated, limit: PAGE, offset },
    { query: { placeholderData: keepPreviousData, refetchInterval: 60_000 } },
  ).data;

  return (
    <>
      <PageHeader title="Leaderboard">
        {board && (board.deactivated > 0 || deactivated) && (
          <label className="flex items-center gap-1.5 text-sm">
            <input
              type="checkbox"
              checked={deactivated}
              onChange={(event) => {
                setDeactivated(event.target.checked);
                setOffset(0);
              }}
            />
            Show deactivated ({board.deactivated})
          </label>
        )}
      </PageHeader>
      {board && (
        <div className="overflow-x-auto" data-testid="leaderboard">
          <table className="w-full min-w-[56rem] text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                {HEADINGS.map(([heading, className]) => (
                  <th key={heading} className={cn("px-2 py-1 font-normal", className)}>
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {board.items.map((member, index) => (
                <Row key={member.username} member={member} rank={offset + index + 1} />
              ))}
            </tbody>
          </table>
          <Pager page={board} size={PAGE} onOffset={setOffset} />
        </div>
      )}
    </>
  );
}

function Row({ member, rank }: { member: LeaderboardRow; rank: number }) {
  const { me } = route.useRouteContext();
  const navigate = useNavigate();
  const params = { username: member.username };
  const number = "px-2 py-1.5 text-right tabular-nums";
  return (
    <tr
      className={cn(
        "hover:bg-muted/50 cursor-pointer border-t",
        member.status === "deactivated" && "text-muted-foreground",
      )}
      onClick={() => navigate({ to: "/users/$username", params })}
      data-testid="leaderboard-row"
    >
      <td className={cn(number, "text-muted-foreground")}>{rank}</td>
      <td className="px-2 py-1.5">
        <Link
          to="/users/$username"
          params={params}
          className={cn(itemLink, "font-medium")}
          onClick={(event) => event.stopPropagation()}
        >
          {member.username}
        </Link>
        {member.username === me?.username && <span className="text-muted-foreground"> (you)</span>}
        {member.status === "deactivated" && (
          <span className="ml-2">
            <Badge>Deactivated</Badge>
          </span>
        )}
      </td>
      <td className="px-2 py-1.5">{ROLE_LABELS[member.role]}</td>
      <td className={number}>{count(member.active_workers)}</td>
      <td className={number}>{count(member.games_7d)}</td>
      <td className={cn(number, "font-medium")}>{count(member.games_30d)}</td>
      <td className={number}>{count(member.games)}</td>
      <td className={number}>{count(Math.round(member.cpu_hours))}</td>
      <td className={number}>{count(member.tests)}</td>
      <td className={number}>{count(member.engines)}</td>
      <td className="text-muted-foreground px-2 py-1.5 whitespace-nowrap">
        {dayLabel(member.joined_at)}
      </td>
    </tr>
  );
}
