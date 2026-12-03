import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { completeSetup, getGetMeQueryKey } from "@/api/generated";
import type { SetupRequest } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { NewPasswordFields, newPassword, UsernameField } from "./AccountFields";
import { AuthCard, FormError } from "./AuthCard";

const route = getRouteApi("/setup");

/** Creating the first admin, from the one-time link the instance logs on first start. */
export function Setup() {
  const { token } = route.useSearch();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [mismatch, setMismatch] = useState<Error | null>(null);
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
    const password = newPassword(form);
    if (password instanceof Error) {
      setMismatch(password);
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
        <UsernameField />
        <NewPasswordFields />
        <FormError error={mismatch ?? mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Create admin account
        </Button>
      </form>
    </AuthCard>
  );
}
