import { getRouteApi, Link, Navigate, Outlet, useLocation } from "@tanstack/react-router";
import { type RefObject, useEffect, useRef, useState } from "react";
import { ApiProblem } from "@/api/fetcher";
import { useGetPublicView } from "@/api/generated";
import type { User } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { PUBLIC_BOOKS_PATH, PUBLIC_ENGINES_PATH } from "./settingsSections";
import { useSignOut } from "./useSignOut";

const route = getRouteApi("/_app");

const NAV = [
  { to: "/", label: "Tests" },
  { to: "/workers", label: "Workers" },
  { to: "/leaderboard", label: "Leaderboard" },
] as const;

/** Closes an open popup on Escape, or on a press outside `inside` when given. */
function useDismiss(open: boolean, close: () => void, inside?: RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onPointer = (event: PointerEvent) => {
      if (inside?.current && event.target instanceof Node && !inside.current.contains(event.target))
        close();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open, close, inside]);
}

/** The frame around the member pages and the Public view. */
export function AppShell() {
  const { me, publicView, pending } = route.useRouteContext();
  const href = useLocation({ select: (location) => location.href });
  const availability = useGetPublicView({
    query: {
      enabled: publicView !== null,
      refetchInterval: 30_000,
    },
  });
  const [menuOpen, setMenuOpen] = useState(false);
  const closeMenu = () => setMenuOpen(false);
  useDismiss(menuOpen, closeMenu);

  if (
    publicView !== null &&
    availability.error instanceof ApiProblem &&
    (availability.error.status === 401 || availability.error.status === 403)
  ) {
    return pending ? (
      <Navigate to="/awaiting-approval" />
    ) : (
      <Navigate to="/sign-in" search={{ redirect: href }} />
    );
  }

  return (
    <div className="min-h-svh">
      <header className="border-b">
        <div className="mx-auto flex h-14 max-w-7xl items-center gap-4 px-4">
          <Link to="/" className="shrink-0" onClick={closeMenu}>
            <img
              src="/rook-wordmark-adaptive.svg"
              alt="Plyforge"
              width={133.37}
              height={32}
              className="h-8 w-auto"
            />
          </Link>
          <nav aria-label="Main" className="hidden items-center gap-4 text-sm sm:flex">
            <NavLinks />
          </nav>
          <div className="ml-auto flex items-center gap-1">
            {me ? (
              <UserMenu me={me} />
            ) : (
              <div className="flex items-center gap-3 text-sm">
                {pending && <Link to="/awaiting-approval">Awaiting approval</Link>}
                <Link to="/sign-in" search={{ redirect: href }}>
                  Sign in
                </Link>
                {(availability.data ?? publicView)?.open_registration && (
                  <Link to="/register" search={{}}>
                    Register
                  </Link>
                )}
              </div>
            )}
            <Button
              variant="ghost"
              size="sm"
              className="sm:hidden"
              aria-label="Menu"
              aria-expanded={menuOpen}
              aria-controls="app-menu"
              onClick={() => setMenuOpen((open) => !open)}
            >
              <MenuIcon open={menuOpen} />
            </Button>
          </div>
        </div>
        {menuOpen && (
          <nav
            id="app-menu"
            aria-label="Main"
            className="flex flex-col border-t px-4 pt-2 pb-4 text-sm sm:hidden"
          >
            <NavLinks onNavigate={closeMenu} className="py-2" />
          </nav>
        )}
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  );
}

function NavLinks({ onNavigate, className }: { onNavigate?: () => void; className?: string }) {
  const { me } = route.useRouteContext();
  const links = me
    ? [...NAV, { to: "/settings", label: "Settings" } as const]
    : ([
        ...NAV,
        { to: PUBLIC_ENGINES_PATH, label: "Engines" },
        { to: PUBLIC_BOOKS_PATH, label: "Books" },
      ] as const);
  return links.map(({ to, label }) => (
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

/** The signed-in account's name, opening its personal actions: Account first, then its
 * tokens, Sign out last. */
function UserMenu({ me }: { me: User }) {
  const signOut = useSignOut();
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, close, ref);
  const item =
    "hover:bg-muted rounded-sm px-3 py-1.5 text-left text-sm [&.active]:font-medium disabled:opacity-50";

  return (
    <div ref={ref} className="relative">
      <Button
        variant="ghost"
        size="sm"
        aria-expanded={open}
        aria-controls="user-menu"
        title="Your account"
        onClick={() => setOpen(!open)}
      >
        <span data-testid="signed-in-as" className="max-w-32 truncate">
          {me.username}
        </span>
        <svg
          viewBox="0 0 24 24"
          className="size-4"
          fill="none"
          stroke="currentColor"
          strokeWidth={2}
          aria-hidden="true"
        >
          <path d="M6 9l6 6 6-6" strokeLinecap="round" />
        </svg>
      </Button>
      {open && (
        <div
          id="user-menu"
          data-testid="user-menu"
          className="bg-background absolute right-0 z-20 mt-2 grid w-44 rounded-md border p-1 shadow-lg"
        >
          <Link to="/account" search={{}} onClick={close} className={item}>
            Account
          </Link>
          <Link to="/worker-tokens" onClick={close} className={item}>
            Worker tokens
          </Link>
          <Link to="/api-tokens" onClick={close} className={item}>
            API tokens
          </Link>
          <button
            type="button"
            className={item}
            disabled={signOut.isPending}
            onClick={() => signOut.mutate({ everywhere: false })}
          >
            Sign out
          </button>
        </div>
      )}
    </div>
  );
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
