import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";
import type { ReactNode } from "react";
import { ApiProblem } from "@/api/fetcher";
import { getGetMeQueryOptions, getGetPublicViewQueryOptions } from "@/api/generated";
import type { Role } from "@/api/generated/model";
import { Access } from "@/pages/Access";
import { Account } from "@/pages/Account";
import { ApiTokens } from "@/pages/ApiTokens";
import { AppShell } from "@/pages/AppShell";
import { AuditLog } from "@/pages/AuditLog";
import { AwaitingApproval } from "@/pages/AwaitingApproval";
import { Books } from "@/pages/Books";
import { BuildLog } from "@/pages/BuildLog";
import { Dashboard } from "@/pages/Dashboard";
import { DatagenReport } from "@/pages/DatagenReport";
import { DatagenRuns } from "@/pages/DatagenRuns";
import { mayCreateDatagenRuns } from "@/pages/datagenLabels";
import { EnginePage } from "@/pages/EnginePage";
import { Engines } from "@/pages/Engines";
import { type EngineTab, engineTabParam } from "@/pages/engineTabs";
import { githubErrorParam } from "@/pages/githubSignIn";
import { Leaderboard } from "@/pages/Leaderboard";
import { NewDatagenRun } from "@/pages/NewDatagenRun";
import { NewTest } from "@/pages/NewTest";
import { Register } from "@/pages/Register";
import { ResetPassword } from "@/pages/ResetPassword";
import { SettingsLayout } from "@/pages/SettingsLayout";
import { Setup } from "@/pages/Setup";
import { SignIn } from "@/pages/SignIn";
import { Storage } from "@/pages/Storage";
import {
  PUBLIC_BOOKS_PATH,
  PUBLIC_ENGINES_PATH,
  SETTINGS_SECTIONS,
} from "@/pages/settingsSections";
import { TestDefaults } from "@/pages/TestDefaults";
import { TestReport } from "@/pages/TestReport";
import { UserPage } from "@/pages/UserPage";
import { Users } from "@/pages/Users";
import { atLeast } from "@/pages/userLabels";
import { WebhookPage } from "@/pages/WebhookPage";
import { Webhooks } from "@/pages/Webhooks";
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

/** Signed-out and pending visitors may enter the Public view when it is open. */
const appRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "_app",
  beforeLoad: async ({ context, location }) => {
    const me = await context.queryClient.ensureQueryData(getGetMeQueryOptions()).catch((error) => {
      if (error instanceof ApiProblem && error.status === 401) return null;
      throw error;
    });
    if (me?.status === "active") {
      return { me, publicView: null, pending: false };
    }
    try {
      const publicView = await context.queryClient.fetchQuery(getGetPublicViewQueryOptions());
      return { me: null, publicView, pending: me?.status === "pending" };
    } catch (error) {
      if (error instanceof ApiProblem && (error.status === 401 || error.status === 403)) {
        if (me?.status === "pending") throw redirect({ to: "/awaiting-approval" });
        throw redirect({ to: "/sign-in", search: { redirect: location.href } });
      }
      throw error;
    }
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

function requireMember({
  context: { me, pending },
  location,
}: {
  context: Pick<ReturnType<typeof appRoute.useRouteContext>, "me" | "pending">;
  location: { href: string };
}) {
  if (me) return { me };
  if (pending) throw redirect({ to: "/awaiting-approval" });
  throw redirect({ to: "/sign-in", search: { redirect: location.href } });
}

const dashboardRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/",
  component: Dashboard,
});

/** Settings: the instance's shared resources and configuration. It opens at Engines. */
const settingsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/settings",
  beforeLoad: requireMember,
  component: SettingsLayout,
});

const ENGINES = SETTINGS_SECTIONS.engines;

/** An Engine page's open tab, in members' Settings and in the Public view alike. */
function engineSearch(search: Record<string, unknown>): { tab?: EngineTab } {
  return { tab: engineTabParam(search.tab) };
}

const settingsIndexRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: ENGINES.to });
  },
});

/** A Settings section's route, opened only by the roles its entry gives it, even by URL. */
function settingsSection<TPath extends `/${string}`>(
  { path, role }: { path: TPath; role: Role },
  component: () => ReactNode,
) {
  return createRoute({
    getParentRoute: () => settingsRoute,
    path,
    beforeLoad: ({ context }) => {
      if (!atLeast(context.me.role, role)) throw redirect({ to: ENGINES.to });
    },
    component,
  });
}

const enginesRoute = settingsSection(ENGINES, Engines);

// Under Engines, which the sidebar shows as the current section.
const engineRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: `${ENGINES.path}/$slug`,
  validateSearch: engineSearch,
  component: () => (
    <EnginePage slug={engineRoute.useParams().slug} tab={engineRoute.useSearch().tab} />
  ),
});

const publicEnginesRoute = createRoute({
  getParentRoute: () => appRoute,
  path: PUBLIC_ENGINES_PATH,
  component: Engines,
});

const publicEngineRoute = createRoute({
  getParentRoute: () => appRoute,
  path: `${PUBLIC_ENGINES_PATH}/$slug`,
  validateSearch: engineSearch,
  component: () => (
    <EnginePage slug={publicEngineRoute.useParams().slug} tab={publicEngineRoute.useSearch().tab} />
  ),
});

const publicBooksRoute = createRoute({
  getParentRoute: () => appRoute,
  path: PUBLIC_BOOKS_PATH,
  component: Books,
});

const booksRoute = settingsSection(SETTINGS_SECTIONS.books, Books);
const testDefaultsRoute = settingsSection(SETTINGS_SECTIONS.testDefaults, TestDefaults);
const storageRoute = settingsSection(SETTINGS_SECTIONS.storage, Storage);
const usersRoute = settingsSection(SETTINGS_SECTIONS.users, Users);
const accessRoute = settingsSection(SETTINGS_SECTIONS.access, Access);
const auditRoute = settingsSection(SETTINGS_SECTIONS.auditLog, AuditLog);
const WEBHOOKS = SETTINGS_SECTIONS.webhooks;
const webhooksRoute = settingsSection(WEBHOOKS, Webhooks);
// Under Webhooks, which the sidebar shows as the current section.
const webhookRoute = createRoute({
  getParentRoute: () => settingsRoute,
  path: `${WEBHOOKS.path}/$webhookId`,
  beforeLoad: ({ context }) => {
    if (!atLeast(context.me.role, WEBHOOKS.role)) throw redirect({ to: ENGINES.to });
  },
  component: WebhookPage,
});

const newTestRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/tests/new",
  beforeLoad: requireMember,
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
  beforeLoad: requireMember,
  params: {
    parse: ({ testId, workerId }) => ({ testId: Number(testId), workerId }),
    stringify: ({ testId, workerId }) => ({ testId: String(testId), workerId }),
  },
  component: BuildLog,
});

const datagenRunsRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/datagen",
  component: DatagenRuns,
});

const newDatagenRunRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/datagen/new",
  beforeLoad: (opened) => {
    const { me } = requireMember(opened);
    if (!mayCreateDatagenRuns(me)) throw redirect({ to: "/datagen" });
    return { me };
  },
  component: NewDatagenRun,
});

const datagenRunRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/datagen/$runId",
  params: {
    parse: ({ runId }) => ({ runId: Number(runId) }),
    stringify: ({ runId }) => ({ runId: String(runId) }),
  },
  component: DatagenReport,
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

const leaderboardRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/leaderboard",
  component: Leaderboard,
});

const userRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/users/$username",
  component: UserPage,
});

const accountRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/account",
  beforeLoad: requireMember,
  validateSearch: (search: Record<string, unknown>): { github_error?: string } => ({
    github_error: githubErrorParam(search),
  }),
  component: Account,
});

const workerTokensRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/worker-tokens",
  beforeLoad: requireMember,
  component: WorkerTokens,
});

const apiTokensRoute = createRoute({
  getParentRoute: () => appRoute,
  path: "/api-tokens",
  beforeLoad: requireMember,
  component: ApiTokens,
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
    publicEnginesRoute,
    publicEngineRoute,
    publicBooksRoute,
    settingsRoute.addChildren([
      settingsIndexRoute,
      enginesRoute,
      engineRoute,
      booksRoute,
      testDefaultsRoute,
      storageRoute,
      usersRoute,
      accessRoute,
      webhooksRoute,
      webhookRoute,
      auditRoute,
    ]),
    newTestRoute,
    testRoute,
    buildLogRoute,
    datagenRunsRoute,
    newDatagenRunRoute,
    datagenRunRoute,
    workersRoute,
    workerRoute,
    leaderboardRoute,
    userRoute,
    workerTokensRoute,
    apiTokensRoute,
    accountRoute,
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
