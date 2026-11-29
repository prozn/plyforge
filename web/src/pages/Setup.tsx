import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useId, useState } from "react";
import { completeSetup, getGetMeQueryKey, type SetupRequest } from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { AuthCard, FormError } from "./AuthCard";

const route = getRouteApi("/setup");

/** Creating the first admin, from the one-time link the instance logs on first start. */
export function Setup() {
  const { token } = route.useSearch();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [mismatch, setMismatch] = useState<Error | null>(null);
  const usernameId = useId();
  const passwordId = useId();
  const confirmId = useId();
  const mutation = useMutation({
    mutationFn: (body: SetupRequest) => completeSetup(body),
    onSuccess: async (me) => {
      queryClient.setQueryData(getGetMeQueryKey(), me);
      await navigate({ to: "/" });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password"));
    if (password !== String(form.get("confirm"))) {
      setMismatch(new Error("The passwords don't match."));
      return;
    }
    setMismatch(null);
    mutation.mutate({ token, username: String(form.get("username")), password });
  }

  return (
    <AuthCard
      title="Create the admin account"
      description="This one-time link sets up the first admin of this instance."
    >
      <form onSubmit={submit} className="grid gap-4">
        <div className="grid gap-2">
          <Label htmlFor={usernameId}>Username</Label>
          <Input
            id={usernameId}
            name="username"
            autoComplete="username"
            required
            maxLength={39}
            pattern="[A-Za-z0-9][A-Za-z0-9_\-]*"
            autoFocus
          />
        </div>
        <div className="grid gap-2">
          <Label htmlFor={passwordId}>Password</Label>
          <Input
            id={passwordId}
            name="password"
            type="password"
            autoComplete="new-password"
            minLength={8}
            required
          />
        </div>
        <div className="grid gap-2">
          <Label htmlFor={confirmId}>Confirm password</Label>
          <Input
            id={confirmId}
            name="confirm"
            type="password"
            autoComplete="new-password"
            minLength={8}
            required
          />
        </div>
        <FormError error={mismatch ?? mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Create admin account
        </Button>
      </form>
    </AuthCard>
  );
}
