# Throttle password sign-in by client address

[Issue #95](https://github.com/prozn/plyforge/issues/95) amends #39's “No rate
limiting in v1” decision for `/auth/sign-in` only. Allow five failed password
sign-ins per client IP in a one-minute window, across all usernames, then refuse
attempts until that window expires with HTTP 429, `sign-in-throttled` problem
details and `Retry-After`. Unknown usernames count the same as wrong passwords.
Successful sign-ins do not count; attempts in flight reserve capacity so concurrent
requests cannot bypass the limit. Refused requests do not extend the window.

We choose client addresses over account backoff or lockout: guessing a known
username must not prevent its owner signing in from another address. People behind
the same NAT or proxy share a limit, including correct-password attempts once it
is exhausted. Existing sessions and GitHub sign-in are unaffected. This deliberately
does not stop a distributed attack using many client addresses.

Keep counters in memory, consistent with ADR 0002's single process. Restarting the
instance clears them; accepting that bypass avoids database writes on every failed
guess. Expired windows are removed on the next attempt. Keep at most 10,000 client
windows; when full, refuse new clients until capacity expires rather than evicting
an attacker's counter or growing memory without bound.

Use the ASGI client address. Forwarded headers are ignored by default; operators
behind a proxy must explicitly set `PLYFORGE_TRUSTED_PROXIES` to its addresses or
networks. Uvicorn resolves forwarded addresses only from those peers. The proxy
must sanitize client-supplied forwarding headers, and direct access to the app
must be restricted when trusting a network or `*`. Without this configuration,
everyone behind the proxy shares its limit. The remaining proxy deployment work
belongs to #69.

The SPA's existing form-error display shows the problem detail, including how long
to wait. No general API limiter, account lockout, or throttling of Invite,
password-reset or GitHub flows is introduced.

References: [OWASP login throttling](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html#login-throttling),
[Uvicorn proxy settings](https://uvicorn.dev/settings/#http).
