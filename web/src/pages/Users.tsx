import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type FormEvent, useId, useState } from "react";
import {
  createInvite,
  createPasswordReset,
  getGetInstanceSettingsQueryKey,
  getListInvitesQueryKey,
  getListUsersQueryKey,
  rejectUser,
  revokeInvite,
  updateInstanceSettings,
  updateUser,
  useGetInstanceSettings,
  useListInvites,
  useListUsers,
} from "@/api/generated";
import type { InstanceSettingsUpdate, InviteCreate, User, UserUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { itemLink } from "@/components/ui/link";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";
import { Pager } from "./Pager";
import { ROLE_LABELS, ROLES, roleOf } from "./userLabels";

const route = getRouteApi("/_app/settings/users");
const PENDING_PAGE = 25;
const ACCOUNTS_PAGE = 50;
const INVITES_PAGE = 25;

function formatTime(value: string): string {
  return new Date(value).toLocaleString();
}

/** Shown once: a link the instance keeps no copy of. */
function OneTimeLink({ title, link }: { title: string; link: string }) {
  return (
    <div className="bg-card rounded-md border p-4 text-sm" role="status">
      <p className="font-medium">{title}</p>
      <pre className="bg-muted mt-2 overflow-x-auto rounded p-3 font-mono text-xs">{link}</pre>
    </div>
  );
}

/** A role picker: controlled with `value` and `onChange`, or a form field by `name`. */
function RoleSelect({
  id,
  label,
  name,
  value,
  onChange,
}: {
  id?: string;
  label?: string;
  name?: string;
  value?: User["role"];
  onChange?: (role: User["role"]) => void;
}) {
  return (
    <NativeSelect
      id={id}
      aria-label={label}
      name={name}
      value={value}
      defaultValue={value === undefined ? "member" : undefined}
      onChange={onChange && ((event) => onChange(roleOf(event.target.value)))}
      className="w-32"
    >
      {ROLES.map((role) => (
        <option key={role} value={role}>
          {ROLE_LABELS[role]}
        </option>
      ))}
    </NativeSelect>
  );
}

/** Users, for admins: who joins, their roles and access, and how people sign in. Each
 * member's contribution is on their user page, linked from the Leaderboard. */
export function Users() {
  return (
    <>
      <PageHeader title="Users" />
      <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section className="grid content-start gap-6">
          <Pending />
          <Accounts />
        </section>
        <aside className="grid content-start gap-6">
          <Invites />
          <Registration />
          <PublicViewSettings />
          <GitHubSignIn />
        </aside>
      </div>
    </>
  );
}

function useInvalidateUsers() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: getListUsersQueryKey() });
}

function Pending() {
  const [offset, setOffset] = useState(0);
  const pending = useListUsers(
    { status: ["pending"], limit: PENDING_PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  ).data;
  const invalidate = useInvalidateUsers();
  const approve = useMutation({
    mutationFn: ({ username, role }: { username: string; role: User["role"] }) =>
      updateUser(username, { status: "active", role }),
    onSuccess: invalidate,
  });
  const reject = useMutation({
    mutationFn: (username: string) => rejectUser(username),
    onSuccess: invalidate,
  });
  if (!pending || pending.total === 0) return null;

  function submit(event: FormEvent<HTMLFormElement>, username: string) {
    event.preventDefault();
    approve.mutate({ username, role: roleOf(new FormData(event.currentTarget).get("role")) });
  }

  return (
    <div className="grid gap-2">
      <h2 className="font-semibold">Pending approval ({pending.total})</h2>
      <ul className="bg-card divide-y rounded-md border">
        {pending.items.map((user) => (
          <li key={user.username}>
            <form
              className="flex flex-wrap items-center gap-2 p-3"
              onSubmit={(event) => submit(event, user.username)}
            >
              <span className="mr-auto font-medium">{user.username}</span>
              <RoleSelect name="role" label={`Role for ${user.username}`} />
              <Button type="submit" size="sm" disabled={approve.isPending}>
                Approve
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="text-negative"
                disabled={reject.isPending}
                onClick={() => {
                  if (window.confirm(`Reject and delete ${user.username}'s account?`)) {
                    reject.mutate(user.username);
                  }
                }}
              >
                Reject
              </Button>
            </form>
          </li>
        ))}
      </ul>
      <Pager page={pending} size={PENDING_PAGE} onOffset={setOffset} />
      <FormError error={approve.error ?? reject.error} />
    </div>
  );
}

function Accounts() {
  const { me } = route.useRouteContext();
  const [offset, setOffset] = useState(0);
  const users = useListUsers(
    { status: ["active", "deactivated"], limit: ACCOUNTS_PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  ).data;
  const invalidate = useInvalidateUsers();
  const change = useMutation({
    mutationFn: ({ username, body }: { username: string; body: UserUpdate }) =>
      updateUser(username, body),
    onSuccess: invalidate,
  });
  const reset = useMutation({
    mutationFn: (username: string) => createPasswordReset(username),
  });
  if (!users) return null;

  return (
    <div className="grid gap-2">
      <h2 className="font-semibold">Accounts</h2>
      {reset.data && reset.variables && (
        <OneTimeLink
          title={`Pass this password-reset link to ${reset.variables}. It works once, until ${formatTime(reset.data.expires_at)}, and won't be shown again.`}
          link={reset.data.link}
        />
      )}
      <FormError error={change.error ?? reset.error} />
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Username</TableHead>
            <TableHead>Role</TableHead>
            <TableHead>Status</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {users.items.map((user) => {
            const active = user.status === "active";
            return (
              <TableRow key={user.username}>
                <TableCell className="font-medium">
                  <Link
                    to="/users/$username"
                    params={{ username: user.username }}
                    className={itemLink}
                  >
                    {user.username}
                  </Link>
                  {user.username === me.username && (
                    <span className="text-muted-foreground"> (you)</span>
                  )}
                </TableCell>
                <TableCell>
                  <RoleSelect
                    label={`Role of ${user.username}`}
                    value={user.role}
                    onChange={(role) => change.mutate({ username: user.username, body: { role } })}
                  />
                </TableCell>
                <TableCell>{active ? "Active" : "Deactivated"}</TableCell>
                <TableCell>
                  <div className="flex justify-end gap-2">
                    {active && (
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={reset.isPending}
                        onClick={() => reset.mutate(user.username)}
                      >
                        Reset link
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      size="sm"
                      className={active ? "text-negative" : undefined}
                      disabled={change.isPending}
                      onClick={() => {
                        const question = `Deactivate ${user.username}? Their sessions end and their worker tokens are revoked; their tests carry on.`;
                        if (active && !window.confirm(question)) return;
                        change.mutate({
                          username: user.username,
                          body: { status: active ? "deactivated" : "active" },
                        });
                      }}
                    >
                      {active ? "Deactivate" : "Reactivate"}
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <Pager page={users} size={ACCOUNTS_PAGE} onOffset={setOffset} />
    </div>
  );
}

function Invites() {
  const [offset, setOffset] = useState(0);
  const invites = useListInvites(
    { limit: INVITES_PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  ).data;
  const queryClient = useQueryClient();
  const invalidate = () => queryClient.invalidateQueries({ queryKey: getListInvitesQueryKey() });
  const create = useMutation({
    mutationFn: (body: InviteCreate) => createInvite(body),
    onSuccess: () => {
      setOffset(0);
      return invalidate();
    },
  });
  const revoke = useMutation({
    mutationFn: (id: number) => revokeInvite(id),
    onSuccess: invalidate,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    create.mutate({
      role: roleOf(form.get("role")),
      expires_in_days: Number(form.get("expires_in_days")),
    });
  }

  const now = Date.now();
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Invite someone</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4">
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <Field label="Role">{(id) => <RoleSelect id={id} name="role" />}</Field>
          <Field label="Expires after (days)">
            {(id) => (
              <Input
                id={id}
                name="expires_in_days"
                type="number"
                min={1}
                max={365}
                defaultValue={7}
                required
                className="w-24"
              />
            )}
          </Field>
          <Button type="submit" disabled={create.isPending}>
            Create Invite
          </Button>
        </form>
        <FormError error={create.error ?? revoke.error} />
        {create.data && (
          <OneTimeLink
            title="Copy this Invite link now: it won't be shown again. It works once."
            link={create.data.link}
          />
        )}
        {invites && invites.total > 0 && (
          <>
            <ul className="bg-card divide-y rounded-md border text-sm">
              {invites.items.map((invite) => {
                const expired = Date.parse(invite.expires_at) <= now;
                return (
                  <li key={invite.id} className="flex items-center gap-2 p-2">
                    <div className="mr-auto">
                      <p>{ROLE_LABELS[invite.role]}</p>
                      <p className="text-muted-foreground text-xs">
                        {expired ? "Expired" : `Expires ${formatTime(invite.expires_at)}`} · by{" "}
                        {invite.created_by}
                      </p>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={revoke.isPending}
                      onClick={() => revoke.mutate(invite.id)}
                    >
                      Revoke
                    </Button>
                  </li>
                );
              })}
            </ul>
            <Pager page={invites} size={INVITES_PAGE} onOffset={setOffset} newestFirst />
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** Changes instance settings, keeping every card's copy of them current. */
function useUpdateInstanceSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: InstanceSettingsUpdate) => updateInstanceSettings(body),
    onSuccess: (updated) => {
      queryClient.setQueryData(getGetInstanceSettingsQueryKey(), updated);
    },
  });
}

function PublicViewSettings() {
  const settings = useGetInstanceSettings().data;
  const change = useUpdateInstanceSettings();
  if (!settings) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Public view</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-2 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={settings.public_view}
            disabled={change.isPending}
            onChange={(event) => change.mutate({ public_view: event.target.checked })}
          />
          Enable Public view
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={settings.allow_search_engines}
            disabled={change.isPending}
            onChange={(event) => change.mutate({ allow_search_engines: event.target.checked })}
          />
          Allow search engines
        </label>
        <FormError error={change.error} />
      </CardContent>
    </Card>
  );
}

function Registration() {
  const settings = useGetInstanceSettings().data;
  const id = useId();
  const change = useUpdateInstanceSettings();
  if (!settings) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Registration</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-2 text-sm">
        <label htmlFor={id} className="flex items-center gap-2">
          <input
            id={id}
            type="checkbox"
            checked={settings.open_registration}
            disabled={change.isPending}
            onChange={(event) => change.mutate({ open_registration: event.target.checked })}
          />
          Open registration
        </label>
        <p className="text-muted-foreground text-xs">
          People may register without an Invite, at {window.location.origin}/register. You approve
          each new account before it can be used.
        </p>
        <FormError error={change.error} />
      </CardContent>
    </Card>
  );
}

/** The OAuth app GitHub sign-in uses. An admin registers it at GitHub with the callback
 * URL shown, then turns sign-in on. The secret is write-only. */
function GitHubSignIn() {
  const settings = useGetInstanceSettings().data;
  const enabledId = useId();
  const change = useUpdateInstanceSettings();
  if (!settings) return null;

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const secretInput = event.currentTarget.elements.namedItem("github_client_secret");
    const form = new FormData(event.currentTarget);
    const clientId = String(form.get("github_client_id")).trim();
    const secret = String(form.get("github_client_secret"));
    change.mutate(
      { github_client_id: clientId || undefined, github_client_secret: secret || undefined },
      {
        onSuccess: () => {
          if (secretInput instanceof HTMLInputElement) secretInput.value = "";
        },
      },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>GitHub sign-in</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4 text-sm">
        <p className="text-muted-foreground text-xs">
          Register an OAuth app at GitHub with this callback URL, then enter its client ID and
          secret.
        </p>
        <pre className="bg-muted overflow-x-auto rounded p-3 font-mono text-xs">
          {settings.github_callback_url}
        </pre>
        <form onSubmit={save} className="grid gap-3">
          <Field label="Client ID">
            {(id) => (
              <Input
                id={id}
                name="github_client_id"
                defaultValue={settings.github_client_id ?? ""}
                autoComplete="off"
              />
            )}
          </Field>
          <Field label="Client secret">
            {(id) => (
              <Input
                id={id}
                name="github_client_secret"
                type="password"
                autoComplete="off"
                placeholder={settings.github_client_secret_set ? "Saved; type to replace" : ""}
              />
            )}
          </Field>
          <Button type="submit" variant="outline" disabled={change.isPending}>
            Save OAuth app
          </Button>
        </form>
        <label htmlFor={enabledId} className="flex items-center gap-2">
          <input
            id={enabledId}
            type="checkbox"
            checked={settings.github_sign_in}
            disabled={change.isPending}
            onChange={(event) => change.mutate({ github_sign_in: event.target.checked })}
          />
          Allow GitHub sign-in
        </label>
        <p className="text-muted-foreground text-xs">
          People may join and sign in with GitHub as well as a password. Turning it off leaves
          accounts that sign in only with GitHub needing a password-reset link.
        </p>
        <FormError
          error={change.error}
          labels={{ github_client_id: "Client ID", github_client_secret: "Client secret" }}
        />
      </CardContent>
    </Card>
  );
}
