import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { signOut, signOutEverywhere } from "@/api/generated";

/**
 * Signing out: this browser's session, or with `everywhere` every one of the account's
 * browser sessions, this one included. Either way this browser returns to sign-in.
 */
export function useSignOut() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ everywhere }: { everywhere: boolean }) =>
      everywhere ? signOutEverywhere() : signOut(),
    onSuccess: async () => {
      queryClient.clear();
      await navigate({ to: "/sign-in", search: {} });
    },
  });
}
