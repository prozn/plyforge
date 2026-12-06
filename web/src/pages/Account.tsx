import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { useId } from "react";
import {
  getGetSignInMethodsQueryKey,
  linkGithub,
  unlinkGithub,
  useGetRegistration,
  useGetSignInMethods,
} from "@/api/generated";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
        <div className="flex items-center gap-4">
          <div>
            <p className="font-medium">Password</p>
            <p className="text-muted-foreground">
              {methods.password ? "Set" : "Not set. An admin can make you a password-reset link."}
            </p>
          </div>
        </div>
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
