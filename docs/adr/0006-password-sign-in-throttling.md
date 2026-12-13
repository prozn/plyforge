# Throttle password sign-in by client address

[Issue #95](https://github.com/prozn/plyforge/issues/95) amends #39's “No rate
limiting in v1” decision for `/auth/sign-in` only. Allow five failed password
sign-ins per IPv4 address or IPv6 `/64` in a one-minute window, across all usernames,
then refuse attempts until that window expires with HTTP 429, `sign-in-throttled` problem
details and `Retry-After`. Unknown usernames count the same as wrong passwords.
Successful sign-ins do not count; attempts in flight reserve capacity so concurrent
requests cannot bypass the limit. Refused requests do not extend the window.
Normalize address spelling and treat IPv4-mapped IPv6 addresses as IPv4. Grouping
IPv6 addresses prevents rotation within one `/64` from creating fresh budgets;
people sharing that subnet also share its limit.

We choose client addresses over account backoff or lockout: guessing a known
username must not prevent its owner signing in from another address group. People
behind the same NAT or proxy share a limit, including correct-password attempts once it
is exhausted. Existing sessions and GitHub sign-in are unaffected. This deliberately
does not stop attacks using many IPv4 addresses or multiple IPv6 `/64` subnets.
Five simultaneous sign-ins from one address group can temporarily refuse a sixth,
even if every password is correct: in-flight checks reserve the budget until they
finish. Successful checks release their reservations. The error says “Too many
sign-in attempts” because a refusal need not mean any password was wrong.

Keep counters in memory, consistent with ADR 0002's single process. Restarting the
instance clears them; accepting that bypass avoids database writes on every failed
guess. Expired windows are removed on the next attempt. Keep at most 10,000 client
windows; when full, refuse new clients until capacity expires rather than evicting
an attacker's counter or growing memory without bound. An attacker filling the
table can therefore prevent password sign-in from all address groups without an
existing window, including members using their usual browsers. We accept this
availability trade-off rather than allow saturation to disable throttling. Existing
windows keep their normal budgets; existing sessions and GitHub sign-in remain
usable. Expiry frees capacity without an instance restart.

Use the ASGI client address. Forwarded headers are ignored by default; operators
behind a proxy must explicitly set `PLYFORGE_TRUSTED_PROXIES` to its addresses or
networks. Uvicorn resolves forwarded addresses only from those peers. The proxy
must replace client-supplied forwarding headers. Prefer its exact peer addresses,
as seen by the app, and avoid `*`: wildcard trust lets Uvicorn accept an
attacker-controlled leftmost `X-Forwarded-For` value if a proxy appends to the
incoming header. Restrict direct app access when using a proxy, especially when
trusting a network or `*`. Without proxy trust configuration, everyone behind the
proxy shares its limit.

For a single public-facing nginx proxy, replace incoming forwarding headers inside
the proxying `location` with:

```nginx
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Forwarded-Proto $scheme;
```

Proxy chains need a deployment-specific trust configuration. The proxy setups are in
[`docs/deploy.md`](../deploy.md).

The SPA's existing form-error display shows the problem detail, including how long
to wait. No general API limiter, account lockout, or throttling of Invite,
password-reset or GitHub flows is introduced.

References: [OWASP login throttling](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html#login-throttling),
[Uvicorn proxy settings](https://uvicorn.dev/settings/#http),
[Uvicorn proxy trust](https://uvicorn.dev/deployment/#trust-everything),
[nginx forwarding headers](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_set_header).
