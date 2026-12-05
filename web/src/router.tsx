import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";
import { ApiProblem } from "@/api/fetcher";
import { getGetMeQueryOptions } from "@/api/generated";
import { Account } from "@/pages/Account";
import { AppShell } from "@/pages/AppShell";
import { AuditLog } from "@/pages/AuditLog";
import { AwaitingApproval } from "@/pages/AwaitingApproval";
import { Books } from "@/pages/Books";
import { BuildLog } from "@/pages/BuildLog";
import { Dashboard } from "@/pages/Dashboard";
import { EnginePage } from "@/pages/EnginePage";
import { Engines } from "@/pages/Engines";
import { githubErrorParam } from "@/pages/githubSignIn";
import { NewTest } from "@/pages/NewTest";
import { People } from "@/pages/People";
import { Register } from "@/pages/Register";
import { ResetPassword } from "@/pages/ResetPassword";
import { Settings } from "@/pages/Settings";
import { Setup } from "@/pages/Setup";
import { SignIn } from "@/pages/SignIn";
import { TestReport } from "@/pages/TestReport";
import { WorkerPage } from "@/pages/WorkerPage";
import { Workers } from "@/pages/Workers";
import { WorkerTokens } from "@/pages/WorkerTokens";

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  component: Outlet,
});

/** The signed-in account. Signed-out visitors go to the sign-in page. */
async function signedIn(queryClient: QueryClient, href: string) {
  try {
    return await queryClient.ensureQueryData(getGetMeQueryOptions());
  } catch (error) {
    if (error instanceof ApiProblem && error.status === 401) {
      throw redirect({ to: "/sign-in", search: { redirect: href } });
    }
    throw error;
  }
}

/** Every page behind sign-in. An account awaiting approval sees only that it waits. */
const appRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "_app",
  beforeLoad: async ({ context, location }) => {
    const me = await signedIn(context.queryClient, location.href);
    if (me.status === "pending") throw redirect({ to: "/awaiting-approval" });
    return { me };
  },
  component: AppShell,
});

const awaitingApprovalRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/awaiting-approval",
  beforeLoad: async ({ context, location }) => {
    const me = await signedIn(context.queryClient, location.href);
    if (me.status !== "pending") throw redirect({ to: "/" });
    return { me };
  },
  component: AwaitingApproval,
});

const dashboardRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/",
  component: Dashboard,
});

const enginesRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/engines",
  component: Engines,
});

// Before the Engine route in meaning: no Engine may have the slug `books`.
const booksRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/engines/books",
  component: Books,
});

const engineRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/engines/$slug",
  component: EnginePage,
});

const newTestRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/tests/new",
  // The Engine to start with, as the Engine page's New test link passes it.
  // Or the test to clone, as the test page's Clone link passes it.
  validateSearch: (search: Record<string, unknown>): { engine?: string; clone?: number } => ({
    engine: typeof search.engine === "string" ? search.engine : undefined,
    clone: cloneParam(search.clone),
  }),
  component: NewTest,
});

const testRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/tests/$testId",
  params: {
    parse: ({ testId }) => ({ testId: Number(testId) }),
    stringify: ({ testId }) => ({ testId: String(testId) }),
  },
  component: TestReport,
});

const buildLogRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/tests/$testId/workers/$workerId/build-log",
  params: {
    parse: ({ testId, workerId }) => ({ testId: Number(testId), workerId }),
    stringify: ({ testId, workerId }) => ({ testId: String(testId), workerId }),
  },
  component: BuildLog,
});

const workersRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/workers",
  component: Workers,
});

const workerRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/workers/$workerId",
  component: WorkerPage,
});

const peopleRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/people",
  beforeLoad: ({ context }) => {
    if (context.me.role !== "admin") throw redirect({ to: "/" });
  },
  component: People,
});

const settingsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/settings",
  beforeLoad: ({ context }) => {
    if (context.me.role !== "admin") throw redirect({ to: "/" });
  },
  component: Settings,
});

const auditRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/audit",
  beforeLoad: ({ context }) => {
    if (context.me.role === "member") throw redirect({ to: "/" });
  },
  component: AuditLog,
});

const accountRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/account",
  validateSearch: (search: Record<string, unknown>): { github_error?: string } => ({
    github_error: githubErrorParam(search),
  }),
  component: Account,
});

const workerTokensRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/worker-tokens",
  component: WorkerTokens,
});

function cloneParam(value: unknown): number | undefined {
  const id = typeof value === "number" ? value : typeof value === "string" ? Number(value) : NaN;
  return Number.isInteger(id) && id > 0 ? id : undefined;
}

/** Only same-origin paths, so a crafted link can't send people elsewhere. */
function localPath(value: unknown): string | undefined {
  return typeof value === "string" && value.startsWith("/") && !value.startsWith("//")
    ? value
    : undefined;
}

const signInRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/sign-in",
  validateSearch: (
    search: Record<string, unknown>,
  ): { redirect?: string; github_error?: string } => ({
    redirect: localPath(search.redirect),
    github_error: githubErrorParam(search),
  }),
  component: SignIn,
});

const setupRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/setup",
  validateSearch: (search: Record<string, unknown>): { token: string } => ({
    token: typeof search.token === "string" ? search.token : "",
  }),
  component: Setup,
});

const registerRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/register",
  validateSearch: (
    search: Record<string, unknown>,
  ): { invite?: string; github?: boolean; github_error?: string } => ({
    invite: typeof search.invite === "string" ? search.invite : undefined,
    github_error: githubErrorParam(search),
    // Set when GitHub sent back an account that links to no account yet.
    github: search.github === 1 || search.github === "1" || search.github === true || undefined,
  }),
  component: Register,
});

const resetPasswordRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/reset-password",
  validateSearch: (search: Record<string, unknown>): { token: string } => ({
    token: typeof search.token === "string" ? search.token : "",
  }),
  component: ResetPassword,
});

const routeTree = rootRoute.addChildren([
  appRoute.addChildren([
    dashboardRoute,
    enginesRoute,
    booksRoute,
    engineRoute,
    newTestRoute,
    testRoute,
    buildLogRoute,
    workersRoute,
    workerRoute,
    workerTokensRoute,
    accountRoute,
    peopleRoute,
    auditRoute,
    settingsRoute,
  ]),
  awaitingApprovalRoute,
  signInRoute,
  setupRoute,
  registerRoute,
  resetPasswordRoute,
]);

export function makeRouter(queryClient: QueryClient) {
  return createRouter({ routeTree, context: { queryClient }, defaultPreload: "intent" });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
