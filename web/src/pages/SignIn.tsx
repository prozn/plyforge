import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useRouter } from "@tanstack/react-router";
import { type FormEvent, useId } from "react";
import { getGetMeQueryKey, signIn, useGetRegistration } from "@/api/generated";
import type { SignInRequest } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { inlineLink } from "@/components/ui/link";
import { cn } from "@/lib/utils";
import { AuthCard, FormError } from "./AuthCard";
import { GitHubButton, GitHubError } from "./GitHubButton";
import { githubErrorMessage } from "./githubSignIn";

const route = getRouteApi("/sign-in");

export function SignIn() {
  const { redirect, github_error } = route.useSearch();
  const router = useRouter();
  const queryClient = useQueryClient();
  const usernameId = useId();
  const passwordId = useId();
  const registration = useGetRegistration().data;
  const mutation = useMutation({
    mutationFn: (body: SignInRequest) => signIn(body),
    onSuccess: async (me) => {
      queryClient.setQueryData(getGetMeQueryKey(), me);
      await router.navigate({ href: redirect ?? "/" });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({
      username: String(form.get("username")),
      password: String(form.get("password")),
    });
  }

  return (
    <AuthCard title="Sign in" description="Sign in to your account on this instance.">
      <form onSubmit={submit} className="grid gap-4">
        <GitHubError message={githubErrorMessage(github_error)} />
        <div className="grid gap-2">
          <Label htmlFor={usernameId}>Username</Label>
          <Input id={usernameId} name="username" autoComplete="username" required autoFocus />
        </div>
        <div className="grid gap-2">
          <Label htmlFor={passwordId}>Password</Label>
          <Input
            id={passwordId}
            name="password"
            type="password"
            autoComplete="current-password"
            required
          />
        </div>
        <FormError error={mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Sign in
        </Button>
        {registration?.github && <GitHubButton>Sign in with GitHub</GitHubButton>}
        {registration?.open && (
          <p className="text-muted-foreground text-center text-sm">
            New here?{" "}
            <Link to="/register" search={{}} className={cn(inlineLink, "text-foreground")}>
              Create an account
            </Link>
          </p>
        )}
      </form>
    </AuthCard>
  );
}
