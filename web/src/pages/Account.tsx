import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { type FormEvent, useId, useState } from "react";
import {
  changePassword,
  getGetMeQueryKey,
  getGetSignInMethodsQueryKey,
  linkGithub,
  unlinkGithub,
  useGetRegistration,
  useGetSignInMethods,
} from "@/api/generated";
import type { PasswordChange } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NewPasswordFields, newPassword } from "./AccountFields";
import { FormError } from "./AuthCard";
import { PageHeader } from "./Field";
import { GitHubError } from "./GitHubButton";
import { githubErrorMessage } from "./githubSignIn";
import { useSignOut } from "./useSignOut";

const route = getRouteApi("/_app/account");

/** The signed-in member's own settings. */
export function Account() {
  return (
    <>
      <PageHeader title="Account" />
      <div className="grid max-w-xl gap-6">
        <SignInMethods />
        <Sessions />
      </div>
    </>
  );
}

/** How the account signs in. It keeps at least one way, so GitHub unlinks only beside a
 * password. */
function SignInMethods() {
  const { github_error } = route.useSearch();
  const methods = useGetSignInMethods().data;
  const offersGitHub = useGetRegistration().data?.github ?? false;
  const queryClient = useQueryClient();
  const unlink = useMutation({
    mutationFn: () => unlinkGithub(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: getGetSignInMethodsQueryKey() }),
  });
  // GitHub sends the browser back here once the link is made.
  const link = useMutation({
    mutationFn: () => linkGithub(),
    onSuccess: ({ url }) => window.location.assign(url),
  });
  if (!methods) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Sign-in methods</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4 text-sm">
        <PasswordMethod hasPassword={methods.password} />
        <div className="flex items-center gap-4">
          <div>
            <p className="font-medium">GitHub</p>
            <p className="text-muted-foreground" data-testid="github-link">
              {methods.github === null ? "Not linked" : `Linked as ${methods.github}`}
            </p>
          </div>
          <div className="ml-auto">
            {methods.github !== null ? (
              <Button
                variant="outline"
                size="sm"
                disabled={!methods.password || unlink.isPending}
                title={methods.password ? undefined : "Set a password before you unlink GitHub"}
                onClick={() => unlink.mutate()}
              >
                Unlink
              </Button>
            ) : (
              offersGitHub && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={link.isPending}
                  onClick={() => link.mutate()}
                >
                  Link GitHub
                </Button>
              )
            )}
          </div>
        </div>
        <GitHubError message={githubErrorMessage(github_error)} />
        <FormError error={unlink.error ?? link.error} />
      </CardContent>
    </Card>
  );
}

/** The account's password: changing it when one is set. Without one, only an admin's
 * password-reset link sets it. */
function PasswordMethod({ hasPassword }: { hasPassword: boolean }) {
  const [open, setOpen] = useState(false);
  const [changed, setChanged] = useState(false);
  const [mismatch, setMismatch] = useState<Error | null>(null);
  const currentId = useId();
  const queryClient = useQueryClient();
  const change = useMutation({
    mutationFn: (body: PasswordChange) => changePassword(body),
    onSuccess: (me) => {
      queryClient.setQueryData(getGetMeQueryKey(), me);
      setOpen(false);
      setChanged(true);
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = newPassword(form);
    if (password instanceof Error) {
      setMismatch(password);
      return;
    }
    setMismatch(null);
    change.mutate({ current_password: String(form.get("current")), new_password: password });
  }

  return (
    <div className="grid gap-4">
      <div className="flex items-center gap-4">
        <div>
          <p className="font-medium">Password</p>
          <p className="text-muted-foreground">
            {hasPassword ? "Set" : "Not set. Ask an admin for a password-reset link to set one."}
          </p>
        </div>
        {hasPassword && !open && (
          <Button
            variant="outline"
            size="sm"
            className="ml-auto"
            onClick={() => {
              setOpen(true);
              setChanged(false);
              setMismatch(null);
              change.reset();
            }}
          >
            Change password
          </Button>
        )}
      </div>
      {changed && <p role="status">Password changed. Every other browser is signed out.</p>}
      {open && (
        <form onSubmit={submit} className="grid gap-4" aria-label="Change password">
          <div className="grid gap-2">
            <Label htmlFor={currentId}>Current password</Label>
            <Input
              id={currentId}
              name="current"
              type="password"
              autoComplete="current-password"
              required
              autoFocus
            />
          </div>
          <NewPasswordFields label="New password" confirmLabel="Confirm new password" />
          <FormError
            error={mismatch ?? change.error}
            labels={{ current_password: "Current password", new_password: "New password" }}
          />
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={change.isPending}>
              Change password
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}

/** The account's browser sessions: ending this one, or every one after a confirmation. */
function Sessions() {
  const signOut = useSignOut();
  const heading = useId();
  return (
    <section aria-labelledby={heading}>
      <Card>
        <CardHeader>
          <CardTitle>
            <h2 id={heading}>Sessions</h2>
          </CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 text-sm">
          <div className="flex items-center gap-4">
            <p className="text-muted-foreground">End this browser's session.</p>
            <Button
              variant="outline"
              size="sm"
              className="ml-auto"
              disabled={signOut.isPending}
              onClick={() => signOut.mutate({ everywhere: false })}
            >
              Sign out
            </Button>
          </div>
          <div className="flex items-center gap-4">
            <p className="text-muted-foreground">
              End every browser session for this account, this one included.
            </p>
            <Button
              variant="outline"
              size="sm"
              className="ml-auto shrink-0"
              disabled={signOut.isPending}
              onClick={() => {
                if (
                  window.confirm(
                    "Sign out of every browser, including this one? You'll need to sign in again everywhere.",
                  )
                ) {
                  signOut.mutate({ everywhere: true });
                }
              }}
            >
              Sign out everywhere
            </Button>
          </div>
          <FormError error={signOut.error} />
        </CardContent>
      </Card>
    </section>
  );
}
