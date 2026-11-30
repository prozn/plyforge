import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";
import { ApiProblem } from "@/api/fetcher";
import { getGetMeQueryOptions } from "@/api/generated/plyforge";
import { AppShell } from "@/pages/AppShell";
import { BuildLog } from "@/pages/BuildLog";
import { Dashboard } from "@/pages/Dashboard";
import { Engines } from "@/pages/Engines";
import { NewTest } from "@/pages/NewTest";
import { Setup } from "@/pages/Setup";
import { SignIn } from "@/pages/SignIn";
import { TestReport } from "@/pages/TestReport";
import { WorkerTokens } from "@/pages/WorkerTokens";

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  component: Outlet,
});

/** Every page behind sign-in. Signed-out visitors go to the sign-in page. */
const appRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "_app",
  beforeLoad: async ({ context, location }) => {
    try {
      const me = await context.queryClient.ensureQueryData(getGetMeQueryOptions());
      return { me };
    } catch (error) {
      if (error instanceof ApiProblem && error.status === 401) {
        throw redirect({ to: "/sign-in", search: { redirect: location.href } });
      }
      throw error;
    }
  },
  component: AppShell,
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

const newTestRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/tests/new",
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

const workerTokensRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/worker-tokens",
  component: WorkerTokens,
});

/** Only same-origin paths, so a crafted link can't send people elsewhere. */
function localPath(value: unknown): string | undefined {
  return typeof value === "string" && value.startsWith("/") && !value.startsWith("//")
    ? value
    : undefined;
}

const signInRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/sign-in",
  validateSearch: (search: Record<string, unknown>): { redirect?: string } => ({
    redirect: localPath(search.redirect),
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

const routeTree = rootRoute.addChildren([
  appRoute.addChildren([
    dashboardRoute,
    enginesRoute,
    newTestRoute,
    testRoute,
    buildLogRoute,
    workerTokensRoute,
  ]),
  signInRoute,
  setupRoute,
]);

export function makeRouter(queryClient: QueryClient) {
  return createRouter({ routeTree, context: { queryClient }, defaultPreload: "intent" });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
