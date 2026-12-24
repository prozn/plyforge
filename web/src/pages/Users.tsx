import {
  keepPreviousData,
  type UseMutationResult,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  createInvite,
  createPasswordReset,
  getListInvitesQueryKey,
  getListUsersQueryKey,
  rejectUser,
  revokeInvite,
  updateUser,
  useListInvites,
  useListUsers,
} from "@/api/generated";
import type { InviteCreate, User, UserUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { itemLink } from "@/components/ui/link";
import { NativeSelect } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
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
import { moderates } from "./testLabels";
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

/** Grants the datagen permission. Fixed on for approvers and admins, who always have it. */
function DatagenSwitch({
  id,
  label,
  role,
  granted,
  disabled = false,
  onChange,
}: {
  id?: string;
  label?: string;
  role: User["role"];
  granted: boolean;
  disabled?: boolean;
  onChange: (granted: boolean) => void;
}) {
  const always = moderates({ role });
  return (
    <Switch
      id={id}
      aria-label={label}
      checked={always || granted}
      disabled={always || disabled}
      title={always ? "Approvers and admins always have it" : "May create Datagen runs"}
      onCheckedChange={onChange}
    />
  );
}

/** Users, for admins: who is waiting to join, every account's role and access, and the
 * Invites not yet used. Who may join and how people sign in are on Access. Each member's
 * contribution is on their user page, linked from the Leaderboard. */
export function Users() {
  const [inviting, setInviting] = useState(false);
  const [invitesOffset, setInvitesOffset] = useState(0);
  const queryClient = useQueryClient();
  const create = useMutation({
    mutationFn: (body: InviteCreate) => createInvite(body),
    onSuccess: () => {
      setInviting(false);
      setInvitesOffset(0);
      return queryClient.invalidateQueries({ queryKey: getListInvitesQueryKey() });
    },
  });

  return (
    <>
      <PageHeader title="Users">
        <Button
          variant="outline"
          onClick={() => {
            setInviting(!inviting);
            create.reset();
          }}
        >
          {inviting ? "Close" : "Create Invite"}
        </Button>
      </PageHeader>
      <div className="grid gap-6">
        {inviting && <InviteForm create={create} />}
        {create.data && (
          <OneTimeLink
            title="Copy this Invite link now: it won't be shown again. It works once."
            link={create.data.link}
          />
        )}
        <Pending />
        <Accounts />
        <Invites offset={invitesOffset} onOffset={setInvitesOffset} />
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
            <TableHead>Datagen</TableHead>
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
                <TableCell>
                  <DatagenSwitch
                    label={`Datagen permission of ${user.username}`}
                    role={user.role}
                    granted={user.datagen_permission}
                    disabled={change.isPending}
                    onChange={(datagen_permission) =>
                      change.mutate({ username: user.username, body: { datagen_permission } })
                    }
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

/** Creating an Invite: the role it joins with, whether with the datagen permission, and
 * how long it works. The page shows the link once it is made. */
function InviteForm({
  create,
}: {
  create: UseMutationResult<Awaited<ReturnType<typeof createInvite>>, Error, InviteCreate>;
}) {
  const [role, setRole] = useState<User["role"]>("member");
  const [datagen, setDatagen] = useState(false);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    create.mutate({
      role,
      // Other roles have it anyway, and shouldn't keep it if they are lowered later.
      datagen_permission: datagen && !moderates({ role }),
      expires_in_days: Number(form.get("expires_in_days")),
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Create an Invite</h2>
        </CardTitle>
        <CardDescription>
          A link that lets one person join with the role you choose, without waiting for approval.
          It works once.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <Field label="Role">
            {(id) => <RoleSelect id={id} value={role} onChange={setRole} />}
          </Field>
          <Field label="Datagen permission">
            {(id) => (
              <div className="flex h-9 items-center">
                <DatagenSwitch id={id} role={role} granted={datagen} onChange={setDatagen} />
              </div>
            )}
          </Field>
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
        <FormError error={create.error} />
      </CardContent>
    </Card>
  );
}

/** The Invites not yet used, newest first, each revocable. Hidden while there are none. */
function Invites({ offset, onOffset }: { offset: number; onOffset: (offset: number) => void }) {
  const invites = useListInvites(
    { limit: INVITES_PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  ).data;
  const queryClient = useQueryClient();
  const revoke = useMutation({
    mutationFn: (id: number) => revokeInvite(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: getListInvitesQueryKey() }),
  });
  if (!invites || invites.total === 0) return null;

  const now = Date.now();
  return (
    <div className="grid gap-2">
      <h2 className="font-semibold">Invites</h2>
      <FormError error={revoke.error} />
      <ul className="bg-card divide-y rounded-md border text-sm">
        {invites.items.map((invite) => {
          const expired = Date.parse(invite.expires_at) <= now;
          return (
            <li key={invite.id} className="flex items-center gap-2 p-3">
              <div className="mr-auto">
                <p>
                  {ROLE_LABELS[invite.role]}
                  {invite.datagen_permission && ", with the datagen permission"}
                </p>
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
      <Pager page={invites} size={INVITES_PAGE} onOffset={onOffset} newestFirst />
    </div>
  );
}
