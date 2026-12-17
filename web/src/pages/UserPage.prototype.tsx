// PROTOTYPE, throwaway: three layouts for the user page at the app's full width,
// switchable with ?variant=A|B|C and the floating bar (or ← / →). Lives on the
// prototype/user-page-layout branch only; the games-per-day series is faked client-side
// from games_7d and games_30d until the server sends one.
import { Link } from "@tanstack/react-router";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { useListTests } from "@/api/generated";
import type { Test, UserProfile } from "@/api/generated/model";
import { inlineLink, itemLink } from "@/components/ui/link";
import { statLabel, statValue } from "@/components/ui/stat";
import { count, dayLabel } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Badge } from "./Badge";
import { ComparisonCell, EloCell } from "./dashboardCells";
import { relativeTime } from "./dashboardLabels";
import { StateBadge } from "./TestReport";
import { Engines, Tokens, Workers } from "./UserPage";
import { ROLE_LABELS } from "./userLabels";

const VARIANTS = [
  { key: "A", name: "Stats band + 2:1 grid" },
  { key: "B", name: "Current stack, stretched" },
  { key: "C", name: "Tabs" },
] as const;
type VariantKey = (typeof VARIANTS)[number]["key"];

function readVariant(): VariantKey {
  const v = new URLSearchParams(window.location.search).get("variant");
  return VARIANTS.find((x) => x.key === v)?.key ?? "A";
}

export function UserPagePrototype({ user, signedIn }: { user: UserProfile; signedIn: boolean }) {
  const [variant, setVariant] = useState<VariantKey>(readVariant);
  const go = (step: number) => {
    const i = VARIANTS.findIndex((x) => x.key === variant);
    const next = VARIANTS[(i + step + VARIANTS.length) % VARIANTS.length]?.key ?? "A";
    const url = new URL(window.location.href);
    url.searchParams.set("variant", next);
    window.history.replaceState(window.history.state, "", url);
    setVariant(next);
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target;
      if (t instanceof HTMLElement && t.closest("input, textarea, select, [contenteditable]"))
        return;
      if (e.key === "ArrowLeft") go(-1);
      if (e.key === "ArrowRight") go(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  const current = VARIANTS.find((x) => x.key === variant);
  return (
    <>
      {variant === "A" && <VariantA user={user} signedIn={signedIn} />}
      {variant === "B" && <VariantB user={user} signedIn={signedIn} />}
      {variant === "C" && <VariantC user={user} signedIn={signedIn} />}
      <div className="fixed bottom-4 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-full bg-black px-2 py-1.5 text-sm text-white shadow-xl ring-2 ring-fuchsia-500">
        <button type="button" onClick={() => go(-1)} className="rounded-full p-1 hover:bg-white/20">
          <ChevronLeft className="size-4" />
        </button>
        <span className="px-1 font-medium">
          {current?.key} ({current?.name})
        </span>
        <button type="button" onClick={() => go(1)} className="rounded-full p-1 hover:bg-white/20">
          <ChevronRight className="size-4" />
        </button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- shared pieces

/** The test page's Panel: notes as a tooltip on the heading (Q5). */
function Panel({
  title,
  hint,
  className,
  children,
}: {
  title: ReactNode;
  hint?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={cn("bg-card min-w-0 rounded-lg border", className)}>
      <div className="border-b px-3 py-2">
        <h2 className={cn("text-sm font-semibold", hint && "cursor-help")} title={hint}>
          {title}
        </h2>
      </div>
      <div className="p-3">{children}</div>
    </section>
  );
}

function Header({ user }: { user: UserProfile }) {
  return (
    <>
      <Link to="/leaderboard" className="text-muted-foreground hover:text-foreground text-sm">
        ← Leaderboard
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{user.username}</h1>
        <Badge>{ROLE_LABELS[user.role]}</Badge>
        {user.status === "deactivated" && <Badge>Deactivated</Badge>}
        <span className="text-muted-foreground text-sm">Joined {dayLabel(user.joined_at)}</span>
      </div>
    </>
  );
}

/** FAKE: 30 days ending today, the last 7 summing to games_7d and all to games_30d. */
function fakeGamesPerDay(user: UserProfile): number[] {
  const wave = (i: number) => 0.4 + Math.abs(Math.sin(i * 1.7 + user.username.length));
  const spread = (total: number, from: number, n: number) => {
    const w = Array.from({ length: n }, (_, i) => wave(from + i));
    const sum = w.reduce((a, b) => a + b, 0);
    return w.map((x) => Math.round((x / sum) * total));
  };
  return [...spread(user.games_30d - user.games_7d, 0, 23), ...spread(user.games_7d, 23, 7)];
}

function DayBars({ values, height = 56 }: { values: number[]; height?: number }) {
  const max = Math.max(...values, 1);
  const today = new Date();
  return (
    <div className="flex w-full items-end gap-px" style={{ height }}>
      {values.map((value, i) => {
        const day = new Date(today);
        day.setUTCDate(today.getUTCDate() - (values.length - 1 - i));
        return (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: day i is the i-th bar
            key={i}
            className={cn(
              "flex-1 rounded-t-sm",
              i >= values.length - 7 ? "bg-progress" : "bg-progress/45",
            )}
            style={{ height: `${Math.max((value / max) * 100, value > 0 ? 2 : 0)}%` }}
            title={`${day.toISOString().slice(0, 10)}: ${count(value)} games`}
          />
        );
      })}
    </div>
  );
}

/** Q2: Games 30d leads, beside the 30-day bars; the rest smaller. */
function StatsBand({ user }: { user: UserProfile }) {
  const small = (label: string, value: number) => (
    <div>
      <dt className={statLabel}>{label}</dt>
      <dd className="text-lg leading-tight font-medium tabular-nums">{count(value)}</dd>
    </div>
  );
  return (
    <section className="bg-card grid gap-x-8 gap-y-4 rounded-lg border px-4 py-3 md:grid-cols-[auto_minmax(0,1fr)_auto] md:items-end">
      <div>
        <div className={statLabel}>Games, last 30 days</div>
        <div className={cn(statValue, "text-4xl")}>{count(user.games_30d)}</div>
      </div>
      <div className="min-w-0">
        <DayBars values={fakeGamesPerDay(user)} />
        <div className="text-muted-foreground mt-1 flex justify-between text-[11px]">
          <span>30 days ago</span>
          <span>last 7 days darker</span>
          <span>today</span>
        </div>
      </div>
      <dl className="grid grid-cols-3 gap-6">
        {small("Last 7 days", user.games_7d)}
        {small("All time", user.games)}
        {small("CPU-hours", Math.round(user.cpu_hours))}
      </dl>
    </section>
  );
}

/** Q4: state badge, comparison, Elo, games, when. */
function RichRecentTests({ username, wide }: { username: string; wide?: boolean }) {
  const tests = useListTests({ author: username, limit: 10 }).data;
  if (!tests) return null;
  if (tests.items.length === 0)
    return <p className="text-muted-foreground text-sm">No tests yet.</p>;
  const now = new Date();
  return (
    <ul className="divide-y text-sm">
      {tests.items.map((test: Test) => (
        <li
          key={test.id}
          className={cn(
            "grid items-center gap-3 py-2",
            wide
              ? "grid-cols-[3rem_minmax(0,1fr)_7rem_6rem_5rem_6rem]"
              : "grid-cols-[2.5rem_minmax(0,1fr)_auto_6.5rem_6rem]",
          )}
        >
          <Link
            to="/tests/$testId"
            params={{ testId: test.id }}
            className={cn(itemLink, "font-mono text-xs font-medium")}
          >
            #{test.id}
          </Link>
          <Link to="/tests/$testId" params={{ testId: test.id }} className="min-w-0">
            <ComparisonCell test={test} inline={!wide} />
          </Link>
          {wide && <span className="text-muted-foreground truncate text-xs">{test.engine}</span>}
          {!wide && (
            <span className="justify-self-end">
              <StateBadge test={test} />
            </span>
          )}
          <EloCell test={test} />
          <span className="text-right text-xs whitespace-nowrap tabular-nums">
            {test.games === null ? "—" : `${count(test.games)} games`}
          </span>
          {wide && (
            <span className="flex flex-col items-end gap-0.5">
              <StateBadge test={test} />
              <span className="text-muted-foreground text-[11px]">
                {relativeTime(test.created_at, now)}
              </span>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function workersTitle(user: UserProfile) {
  return (
    <>
      Workers{" "}
      <span className="text-muted-foreground font-normal">
        · {user.active_workers} active of {user.workers.length}
      </span>
    </>
  );
}

// ---------------------------------------------------------------- variants

/** A: stats band, then a 2:1 grid: Workers and Recent tests left, Engines and tokens right. */
function VariantA({ user, signedIn }: { user: UserProfile; signedIn: boolean }) {
  return (
    <div className="space-y-4">
      <Header user={user} />
      <StatsBand user={user} />
      <div className="grid items-start gap-4 lg:grid-cols-3">
        <div className="min-w-0 space-y-4 lg:col-span-2">
          <Panel title={workersTitle(user)}>
            <Workers user={user} showTokens={signedIn} />
          </Panel>
          <Panel title={`Recent tests · ${count(user.tests)} in all`} hint="The newest 10">
            <RichRecentTests username={user.username} />
          </Panel>
        </div>
        <div className="min-w-0 space-y-4">
          <Panel title={`Engines owned (${user.owned_engines.length})`}>
            <Engines user={user} />
          </Panel>
          {signedIn && (
            <Panel title="Contribution by worker token">
              <Tokens user={user} />
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}

/** B: today's order, just at full width. */
function VariantB({ user, signedIn }: { user: UserProfile; signedIn: boolean }) {
  return (
    <div className="space-y-4">
      <Header user={user} />
      <StatsBand user={user} />
      {signedIn && (
        <Panel title="Contribution by worker token">
          <Tokens user={user} />
        </Panel>
      )}
      <Panel title={workersTitle(user)}>
        <Workers user={user} showTokens={signedIn} />
      </Panel>
      <div className="grid gap-4 md:grid-cols-2">
        <Panel title={`Recent tests · ${count(user.tests)} in all`} hint="The newest 10">
          <RichRecentTests username={user.username} />
        </Panel>
        <Panel title={`Engines owned (${user.owned_engines.length})`}>
          <Engines user={user} />
        </Panel>
      </div>
    </div>
  );
}

/** C: header and stats band, then one section at a time behind tabs. */
function VariantC({ user, signedIn }: { user: UserProfile; signedIn: boolean }) {
  const tabs = [
    { key: "workers", label: `Workers (${user.workers.length})` },
    { key: "tests", label: `Tests (${user.tests})` },
    { key: "engines", label: `Engines (${user.owned_engines.length})` },
    ...(signedIn ? [{ key: "tokens", label: `Worker tokens (${user.tokens.length})` }] : []),
  ];
  const [tab, setTab] = useState("workers");
  return (
    <div className="space-y-4">
      <Header user={user} />
      <StatsBand user={user} />
      <div>
        <div className="flex gap-1 border-b">
          {tabs.map((t) => (
            <button
              key={t.key}
              type="button"
              onClick={() => setTab(t.key)}
              className={cn(
                "-mb-px border-b-2 px-3 py-2 text-sm font-medium",
                tab === t.key
                  ? "border-foreground text-foreground"
                  : "text-muted-foreground hover:text-foreground border-transparent",
              )}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="bg-card rounded-b-lg border border-t-0 p-3">
          {tab === "workers" && <Workers user={user} showTokens={signedIn} />}
          {tab === "tests" && (
            <>
              <RichRecentTests username={user.username} wide />
              <Link to="/" className={cn(inlineLink, "mt-2 inline-block text-sm")}>
                All their tests
              </Link>
            </>
          )}
          {tab === "engines" && <Engines user={user} />}
          {tab === "tokens" && <Tokens user={user} />}
        </div>
      </div>
    </div>
  );
}
