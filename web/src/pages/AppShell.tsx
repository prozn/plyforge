import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, Outlet, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { signOut, signOutEverywhere } from "@/api/generated";
import type { Role } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const route = getRouteApi("/_app");

const NAV = [
  { to: "/", label: "Tests" },
  { to: "/engines", label: "Engines" },
  { to: "/workers", label: "Workers" },
  { to: "/worker-tokens", label: "Worker tokens" },
] as const;

const APPROVER_NAV = [{ to: "/audit", label: "Audit log" }] as const;

const ADMIN_NAV = [
  { to: "/people", label: "People" },
  { to: "/settings", label: "Settings" },
] as const;

/** The pages an account's role opens to it, beyond everyone's. */
function navFor(role: Role) {
  if (role === "admin") return [...NAV, ...APPROVER_NAV, ...ADMIN_NAV];
  if (role === "approver") return [...NAV, ...APPROVER_NAV];
  return NAV;
}

/** The frame around every signed-in page. */
export function AppShell() {
  const { me } = route.useRouteContext();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (everywhere: boolean) => (everywhere ? signOutEverywhere() : signOut()),
    onSuccess: async () => {
      queryClient.clear();
      await navigate({ to: "/sign-in", search: {} });
    },
  });

  const [menuOpen, setMenuOpen] = useState(false);
  const closeMenu = () => setMenuOpen(false);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen]);
  const signOutButton = (
    <div className="flex items-center gap-1">
      <Button
        variant="outline"
        size="sm"
        onClick={() => mutation.mutate(false)}
        disabled={mutation.isPending}
      >
        Sign out
      </Button>
      <Button
        variant="ghost"
        size="sm"
        title="End your sessions on every device"
        onClick={() => mutation.mutate(true)}
        disabled={mutation.isPending}
      >
        Sign out everywhere
      </Button>
    </div>
  );

  return (
    <div className="min-h-svh">
      <header className="border-b">
        <div className="mx-auto flex h-14 max-w-7xl items-center gap-4 px-4">
          <Link to="/" className="flex items-center gap-2 font-semibold" onClick={closeMenu}>
            <img src="/icon.svg" alt="" className="size-6" />
            Plyforge
          </Link>
          <nav className="hidden items-center gap-4 text-sm sm:flex">
            <NavLinks role={me.role} />
          </nav>
          <div className="ml-auto hidden items-center gap-3 text-sm sm:flex">
            <Link
              to="/account"
              search={{}}
              title="Your account"
              className="text-muted-foreground hover:text-foreground [&.active]:text-foreground"
              data-testid="signed-in-as"
            >
              {me.username}
            </Link>
            {signOutButton}
          </div>
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto sm:hidden"
            aria-label="Menu"
            aria-expanded={menuOpen}
            aria-controls="app-menu"
            onClick={() => setMenuOpen((open) => !open)}
          >
            <MenuIcon open={menuOpen} />
          </Button>
        </div>
        {menuOpen && (
          <div id="app-menu" className="border-t px-4 pt-2 pb-4 sm:hidden">
            <nav className="flex flex-col text-sm">
              <NavLinks role={me.role} onNavigate={closeMenu} className="py-2" />
            </nav>
            <div className="mt-2 flex items-center gap-3 border-t pt-4 text-sm">
              <Link
                to="/account"
                search={{}}
                onClick={closeMenu}
                className="text-muted-foreground hover:text-foreground"
              >
                Signed in as {me.username}
              </Link>
              <div className="ml-auto">{signOutButton}</div>
            </div>
          </div>
        )}
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  );
}

function NavLinks({
  role,
  onNavigate,
  className,
}: {
  role: Role;
  onNavigate?: () => void;
  className?: string;
}) {
  return navFor(role).map(({ to, label }) => (
    <Link
      key={to}
      to={to}
      activeOptions={{ exact: to === "/" }}
      onClick={onNavigate}
      className={cn(
        "text-muted-foreground hover:text-foreground [&.active]:text-foreground",
        className,
      )}
    >
      {label}
    </Link>
  ));
}

/** Three bars, or a cross while the menu is open. */
function MenuIcon({ open }: { open: boolean }) {
  return (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth={2}>
      <title>{open ? "Close menu" : "Open menu"}</title>
      {open ? (
        <path d="M6 6l12 12M18 6L6 18" strokeLinecap="round" />
      ) : (
        <path d="M4 7h16M4 12h16M4 17h16" strokeLinecap="round" />
      )}
    </svg>
  );
}
