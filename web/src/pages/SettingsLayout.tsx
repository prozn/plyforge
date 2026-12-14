import { getRouteApi, Link, Outlet, useMatchRoute, useNavigate } from "@tanstack/react-router";
import { NativeSelect } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { settingsSectionsFor } from "./settingsSections";

const route = getRouteApi("/_app/settings");

/**
 * Settings: the instance's shared resources and configuration, each section shown to the
 * roles that may use it. A sidebar on wide screens, a picker above the content on narrow ones.
 */
export function SettingsLayout() {
  const { me } = route.useRouteContext();
  const sections = settingsSectionsFor(me.role);
  const navigate = useNavigate();
  // Matched as the router matches, so an Engine's page selects Engines and case doesn't matter.
  const matchRoute = useMatchRoute();
  const current = sections.find(({ to }) => matchRoute({ to, fuzzy: true }));

  return (
    <div className="grid gap-6 md:grid-cols-[11rem_minmax(0,1fr)]">
      <nav aria-label="Settings" className="hidden content-start md:grid">
        {sections.map(({ to, label }) => (
          <Link
            key={to}
            to={to}
            className={cn(
              "text-muted-foreground hover:text-foreground rounded-md px-3 py-1.5 text-sm",
              "[&.active]:bg-muted [&.active]:text-foreground [&.active]:font-medium [&.active]:shadow-[inset_2px_0_0_var(--color-brand)]",
            )}
          >
            {label}
          </Link>
        ))}
      </nav>
      <NativeSelect
        aria-label="Settings section"
        className="md:hidden"
        value={current?.to ?? ""}
        onChange={(event) => {
          const chosen = sections.find(({ to }) => to === event.target.value);
          if (chosen) void navigate({ to: chosen.to });
        }}
      >
        {sections.map(({ to, label }) => (
          <option key={to} value={to}>
            {label}
          </option>
        ))}
      </NativeSelect>
      <div className="min-w-0">
        <Outlet />
      </div>
    </div>
  );
}
