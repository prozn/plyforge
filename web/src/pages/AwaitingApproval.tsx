import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate, useRouter } from "@tanstack/react-router";
import { getGetMeQueryOptions, signOut } from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { AuthCard } from "./AuthCard";

const route = getRouteApi("/awaiting-approval");

/** All a pending account sees until an admin approves or rejects it. */
export function AwaitingApproval() {
  const { me } = route.useRouteContext();
  const router = useRouter();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const leave = useMutation({
    mutationFn: () => signOut(),
    onSuccess: async () => {
      queryClient.clear();
      await navigate({ to: "/sign-in", search: {} });
    },
  });

  // Fetched afresh: the route guard reads the cached account, which no page observes.
  async function checkAgain() {
    await queryClient.fetchQuery({ ...getGetMeQueryOptions(), staleTime: 0 });
    await router.invalidate();
  }

  return (
    <AuthCard
      title="Awaiting approval"
      description={`Your account, ${me.username}, is waiting for an admin to approve it.`}
    >
      <div className="flex gap-2">
        <Button onClick={checkAgain}>Check again</Button>
        <Button variant="outline" onClick={() => leave.mutate()} disabled={leave.isPending}>
          Sign out
        </Button>
      </div>
    </AuthCard>
  );
}
