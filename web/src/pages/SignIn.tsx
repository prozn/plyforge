import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useRouter } from "@tanstack/react-router";
import { type FormEvent, useId } from "react";
import {
  getGetMeQueryKey,
  type SignInRequest,
  signIn,
  useGetRegistration,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { AuthCard, FormError } from "./AuthCard";

const route = getRouteApi("/sign-in");

export function SignIn() {
  const { redirect } = route.useSearch();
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
        {registration?.open && (
          <p className="text-muted-foreground text-center text-sm">
            New here?{" "}
            <Link
              to="/register"
              search={{}}
              className="text-foreground underline underline-offset-2"
            >
              Create an account
            </Link>
          </p>
        )}
      </form>
    </AuthCard>
  );
}
