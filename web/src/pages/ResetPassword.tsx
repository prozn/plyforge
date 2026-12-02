import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { getGetMeQueryKey, resetPassword } from "@/api/generated";
import type { PasswordResetRequest } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { NewPasswordFields, newPassword } from "./AccountFields";
import { AuthCard, FormError } from "./AuthCard";

const route = getRouteApi("/reset-password");

/** Setting a new password from an admin's one-time link. */
export function ResetPassword() {
  const { token } = route.useSearch();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [mismatch, setMismatch] = useState<Error | null>(null);
  const mutation = useMutation({
    mutationFn: (body: PasswordResetRequest) => resetPassword(body),
    onSuccess: async (me) => {
      queryClient.clear();
      queryClient.setQueryData(getGetMeQueryKey(), me);
      await navigate({ to: "/" });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = newPassword(new FormData(event.currentTarget));
    if (password instanceof Error) {
      setMismatch(password);
      return;
    }
    setMismatch(null);
    mutation.mutate({ token, password });
  }

  return (
    <AuthCard
      title="Set a new password"
      description="This one-time link signs your account out everywhere else."
    >
      <form onSubmit={submit} className="grid gap-4">
        <NewPasswordFields autoFocus />
        <FormError error={mismatch ?? mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Set password
        </Button>
      </form>
    </AuthCard>
  );
}
