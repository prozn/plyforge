// PROTOTYPE, throwaway: three layouts for the Engine page (#231) at the full width of
// Settings (or of the app, in the Public view), switchable with ?variant=A|B|C and the
// floating bar (or ← / →). Lives on the prototype/engine-page-layout branch only.
//
// Agreed in the grilling on #231 and common to all three: the shared Panel look with an
// action slot in the heading bar, no subline under the name, an Archived banner, Edit inside
// the Repository panel, richer Recent tests rows (Dev only, newest 10), counts in the
// headings, and the default Network chosen in its row.
import { getRouteApi, Link } from "@tanstack/react-router";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { archiveEngine, unarchiveEngine, useListNetworks, useListTests } from "@/api/generated";
import type { Engine } from "@/api/generated/model";
import { Button, buttonVariants } from "@/components/ui/button";
import { itemLink } from "@/components/ui/link";
import { count, dayLabel } from "@/lib/format";
import { cn } from "@/lib/utils";
import { FormError } from "./AuthCard";
import { ComparisonCell, EloCell } from "./dashboardCells";
import { EngineBadges } from "./EngineBadges";
import { EngineDefaults, Presets } from "./EngineDefaults";
import { EngineSettingsForm, Owners, Profiles, Repository, useEngineMutation } from "./EnginePage";
import { mayEditEngine } from "./engineSettings";
import { Networks } from "./Networks";
import { enginesPath } from "./settingsSections";
import { StateBadge } from "./TestReport";
import { lockedSettings } from "./testSettings";

const appRoute = getRouteApi("/_app");

const VARIANTS = [
  { key: "A", name: "Grid: the ticket's layout" },
  { key: "B", name: "Tabs" },
  { key: "C", name: "Main column + rail" },
] as const;
type VariantKey = (typeof VARIANTS)[number]["key"];

function readVariant(): VariantKey {
  const v = new URLSearchParams(window.location.search).get("variant");
  return VARIANTS.find((x) => x.key === v)?.key ?? "A";
}

export function EnginePagePrototype({ engine }: { engine: Engine }) {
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
      <div className="space-y-4">
        <Header engine={engine} />
        {variant === "A" && <VariantA engine={engine} />}
        {variant === "B" && <VariantB engine={engine} />}
        {variant === "C" && <VariantC engine={engine} />}
      </div>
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

/** The shared Panel, plus an action on the right of the heading bar (Q10). */
function Panel({
  title,
  hint,
  action,
  className,
  flush = false,
  children,
}: {
  title: ReactNode;
  hint?: string;
  action?: ReactNode;
  className?: string;
  // The body's content runs to the panel's edges, as the New test page's settings do.
  flush?: boolean;
  children: ReactNode;
}) {
  return (
    <section className={cn("bg-card min-w-0 rounded-lg border", className)}>
      <div className="flex min-h-10 items-center justify-between gap-3 border-b px-3 py-2">
        <h2 className={cn("text-sm font-semibold", hint && "cursor-help")} title={hint}>
          {title}
        </h2>
        {action}
      </div>
      <div className={flush ? undefined : "p-3"}>{children}</div>
    </section>
  );
}

function HeadingAction({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <Button variant="outline" size="sm" className="h-7" onClick={onClick}>
      {children}
    </Button>
  );
}

function Counted({ label, n }: { label: string; n: number | undefined }) {
  return (
    <>
      {label}
      {n !== undefined && <span className="text-muted-foreground font-normal"> · {count(n)}</span>}
    </>
  );
}

function useAccess(engine: Engine) {
  const { me } = appRoute.useRouteContext();
  const archived = engine.archived_at !== null;
  const canEdit = me !== null && mayEditEngine(engine, me);
  const editable = canEdit && !archived;
  return { me, archived, canEdit, editable, layer: { editable, locked: lockedSettings(me) } };
}

/** Back link, name and badges, New test and Archive; no subline (Q8). */
function Header({ engine }: { engine: Engine }) {
  const { me, archived, canEdit } = useAccess(engine);
  const archive = useEngineMutation(engine, (on: boolean) =>
    on ? archiveEngine(engine.slug) : unarchiveEngine(engine.slug),
  );
  return (
    <>
      <Link to={enginesPath(me !== null)} className={cn(itemLink, "text-muted-foreground text-sm")}>
        ← Engines
      </Link>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <h1 className="min-w-0 text-2xl font-semibold tracking-tight [overflow-wrap:anywhere]">
            {engine.name}
          </h1>
          <EngineBadges engine={engine} />
        </div>
        <div className="flex flex-wrap gap-2">
          {me && !archived && (
            <Link to="/tests/new" search={{ engine: engine.slug }} className={buttonVariants()}>
              New test
            </Link>
          )}
          {canEdit && (
            <Button
              variant="outline"
              disabled={archive.isPending}
              onClick={() => {
                if (
                  archived ||
                  window.confirm(
                    `Archive ${engine.name}? It leaves the test form and becomes read-only; its tests stay.`,
                  )
                ) {
                  archive.mutate(!archived);
                }
              }}
            >
              {archived ? "Unarchive" : "Archive"}
            </Button>
          )}
        </div>
      </div>
      <FormError error={archive.error} />
      {engine.archived_at !== null && (
        <section className="rounded-lg border border-warning/50 bg-warning/10 px-3 py-2 text-sm">
          <p className="font-medium">Archived on {dayLabel(engine.archived_at)}</p>
          <p className="text-muted-foreground">
            Read-only apart from Unarchive and deleting Networks; its tests stay.
          </p>
        </section>
      )}
    </>
  );
}

/** Repository, which turns into the Edit form in place (Q6). */
function RepositoryPanel({ engine, className }: { engine: Engine; className?: string }) {
  const { editable } = useAccess(engine);
  const [editing, setEditing] = useState(false);
  return (
    <Panel
      title="Repository"
      className={className}
      action={
        editable && !editing ? (
          <HeadingAction onClick={() => setEditing(true)}>Edit</HeadingAction>
        ) : undefined
      }
    >
      {editing ? (
        <EngineSettingsForm
          engine={engine}
          onDone={() => setEditing(false)}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <Repository engine={engine} editable={editable} />
      )}
    </Panel>
  );
}

const RECENT_TESTS = 10;

/** The user page's rows without the Engine column: tests with this Engine on Dev (Q4, Q9). */
function RecentTestsPanel({ engine, className }: { engine: Engine; className?: string }) {
  const tests = useListTests(
    { engine: engine.slug, limit: RECENT_TESTS },
    { query: { refetchInterval: 60_000 } },
  ).data;
  return (
    <Panel title="Recent tests" hint={`The newest ${RECENT_TESTS}`} className={className}>
      {tests && tests.items.length === 0 && (
        <p className="text-muted-foreground text-sm">No tests yet.</p>
      )}
      {tests && tests.items.length > 0 && (
        <ul className="divide-y text-sm">
          {tests.items.map((test) => (
            <li
              key={test.id}
              className="grid grid-cols-[2.5rem_minmax(0,1fr)_auto] items-center gap-3 py-2 sm:grid-cols-[2.5rem_minmax(0,1fr)_auto_5.5rem_6rem]"
            >
              <Link
                to="/tests/$testId"
                params={{ testId: test.id }}
                className={cn(itemLink, "font-mono text-xs font-medium")}
              >
                #{test.id}
              </Link>
              <Link to="/tests/$testId" params={{ testId: test.id }} className="min-w-0">
                <ComparisonCell test={test} inline />
              </Link>
              <span className="justify-self-end">
                <StateBadge test={test} />
              </span>
              <span className="max-sm:hidden">
                <EloCell test={test} />
              </span>
              <span className="text-right text-xs whitespace-nowrap tabular-nums max-sm:hidden">
                {count(test.results.games)} games
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function ProfilesPanel({ engine, className }: { engine: Engine; className?: string }) {
  const { editable } = useAccess(engine);
  const [adding, setAdding] = useState(false);
  return (
    <Panel
      title={<Counted label="Build profiles" n={engine.build_profiles.length} />}
      className={className}
      action={
        editable && !adding ? (
          <HeadingAction onClick={() => setAdding(true)}>Add profile</HeadingAction>
        ) : undefined
      }
    >
      <Profiles
        engine={engine}
        editable={editable}
        adding={adding}
        onAddDone={() => setAdding(false)}
      />
    </Panel>
  );
}

function NetworksPanel({ engine, className }: { engine: Engine; className?: string }) {
  const { editable, canEdit } = useAccess(engine);
  const [uploading, setUploading] = useState(false);
  const total = useListNetworks(engine.slug, { deleted: false, limit: 1 }).data?.total;
  return (
    <Panel
      title={<Counted label="Networks" n={total} />}
      className={className}
      action={
        editable ? (
          <HeadingAction onClick={() => setUploading(!uploading)}>
            {uploading ? "Close upload" : "Upload Network"}
          </HeadingAction>
        ) : undefined
      }
    >
      <Networks
        engine={engine}
        editable={editable}
        deletable={canEdit}
        rowDefault
        uploadOpen={uploading}
      />
    </Panel>
  );
}

function DefaultsPanel({ engine, className }: { engine: Engine; className?: string }) {
  const { layer } = useAccess(engine);
  return (
    <Panel title="Test defaults" className={className} flush>
      <EngineDefaults engine={engine} access={layer} flush />
    </Panel>
  );
}

function PresetsPanel({ engine, className }: { engine: Engine; className?: string }) {
  const { layer } = useAccess(engine);
  return (
    <Panel
      title={<Counted label="Presets" n={engine.presets.length} />}
      className={className}
      flush
    >
      <Presets engine={engine} access={layer} flush />
    </Panel>
  );
}

function OwnersPanel({ engine, className }: { engine: Engine; className?: string }) {
  const { editable } = useAccess(engine);
  return (
    <Panel title={<Counted label="Owners" n={engine.owners.length} />} className={className}>
      <Owners engine={engine} editable={editable} />
    </Panel>
  );
}

// ---------------------------------------------------------------- A: the ticket's grid

/** Repository | Recent tests; Build profiles and Networks full width; Test defaults beside
 * Presets and Owners. */
function VariantA({ engine }: { engine: Engine }) {
  return (
    <div className="grid gap-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <RepositoryPanel engine={engine} />
        <RecentTestsPanel engine={engine} />
      </div>
      <ProfilesPanel engine={engine} />
      <NetworksPanel engine={engine} />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <DefaultsPanel engine={engine} />
        <div className="grid gap-4">
          <PresetsPanel engine={engine} />
          <OwnersPanel engine={engine} />
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- B: tabs

const TABS = [
  { key: "overview", label: "Overview", short: "Overview" },
  { key: "builds", label: "Build profiles & Networks", short: "Profiles & Networks" },
  { key: "defaults", label: "Default settings", short: "Defaults" },
] as const;
type TabKey = (typeof TABS)[number]["key"];

/** Overview (Repository, Recent tests, Owners) · Builds (Profiles, Networks) · Defaults
 * (Test defaults, Presets). */
function VariantB({ engine }: { engine: Engine }) {
  // The tab lives in ?tab= so a link can open it.
  const [tab, setTabState] = useState<TabKey>(() => {
    const t = new URLSearchParams(window.location.search).get("tab");
    return TABS.find((x) => x.key === t)?.key ?? "overview";
  });
  const setTab = (next: TabKey) => {
    const url = new URL(window.location.href);
    url.searchParams.set("tab", next);
    window.history.replaceState(window.history.state, "", url);
    setTabState(next);
  };
  return (
    <div className="grid gap-4">
      <div role="tablist" className="flex gap-1 border-b">
        {TABS.map(({ key, label, short }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm whitespace-nowrap max-sm:px-2",
              tab === key
                ? "border-brand text-foreground font-medium"
                : "text-muted-foreground hover:text-foreground border-transparent",
            )}
          >
            <span className="sm:hidden">{short}</span>
            <span className="max-sm:hidden">{label}</span>
          </button>
        ))}
      </div>
      {tab === "overview" && (
        // On a phone: Repository, Recent tests, Owners (Q19); wide, Owners under Repository.
        <div className="flex flex-col gap-4 lg:grid lg:grid-cols-2 lg:items-start">
          <div className="contents lg:flex lg:flex-col lg:gap-4">
            <RepositoryPanel engine={engine} className="order-1" />
            <OwnersPanel engine={engine} className="order-3" />
          </div>
          <RecentTestsPanel engine={engine} className="order-2" />
        </div>
      )}
      {tab === "builds" && (
        <div className="grid gap-4">
          <ProfilesPanel engine={engine} />
          <NetworksPanel engine={engine} />
        </div>
      )}
      {tab === "defaults" && (
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <DefaultsPanel engine={engine} />
          <PresetsPanel engine={engine} />
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- C: main column + rail

/** A main column of the wide things and a narrow rail of the facts. On narrow screens the
 * two wrappers dissolve (display: contents) and `order` gives the agreed phone order:
 * Repository, Recent tests, Profiles, Networks, Test defaults, Presets, Owners (Q16). */
function VariantC({ engine }: { engine: Engine }) {
  return (
    <div className="flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1fr)_22rem] xl:items-start">
      <div className="contents xl:flex xl:flex-col xl:gap-4">
        <RecentTestsPanel engine={engine} className="order-2" />
        <ProfilesPanel engine={engine} className="order-3" />
        <NetworksPanel engine={engine} className="order-4" />
        <DefaultsPanel engine={engine} className="order-5" />
      </div>
      <div className="contents xl:sticky xl:top-4 xl:flex xl:flex-col xl:gap-4">
        <RepositoryPanel engine={engine} className="order-1" />
        <OwnersPanel engine={engine} className="order-7 xl:order-2" />
        <PresetsPanel engine={engine} className="order-6 xl:order-3" />
      </div>
    </div>
  );
}
