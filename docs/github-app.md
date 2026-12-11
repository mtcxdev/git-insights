# GitHub App setup and identity

Checkpoint 5 provides server-side Python authentication primitives. Web login routes, production credential storage and a live GitHub App are not yet deployed. Offline CLI installation remains dependency-free. Install the optional server extra with `python -m pip install '.[server]'` for RSA signing.

## Register a GitHub App

GitHub Settings → Developer settings → GitHub Apps → New GitHub App. Choose a public app if others should install it. Set the homepage to your hosted instance, the fixed HTTPS callback URL to the future OAuth callback route and webhook URL to the future verified webhook route. Enable expiring user access tokens. Generate a private key and client secret, and a high-entropy webhook secret.

Repository permissions: metadata read, contents read; pull requests read, issues read and actions read only if corresponding analytics are offered. No repository write permissions. Subscribe to push and applicable installation/repository lifecycle events.

Future deployment variables (not needed for local CLI):
- GITHUB_APP_ID: numeric app ID
- GITHUB_CLIENT_ID: OAuth client ID
- GITHUB_CLIENT_SECRET: secret
- GITHUB_PRIVATE_KEY: PEM RSA private key (secret)
- GITHUB_WEBHOOK_SECRET: random secret
- GITHUB_CALLBACK_URL: fixed HTTPS callback URL
- SESSION_SECRET: separate random secret for control plane

Never commit keys or use them in frontend code. Each self-hosted instance registers its own app.

## Authorization and session contract

Login generates random state and PKCE verifier with a ten-minute expiry. The supplied state store must atomically consume only a matching, unexpired state bound to a server-generated opaque browser session. The eventual web server must use secure HttpOnly SameSite cookies, rotate sessions after login, prevent CSRF, encrypt tokens and serialize refresh/replace operations. The library requires expiring user tokens. No tokens in URLs, logs, jobs or reports.

Identity and discovery use a GitHub App user access token. The user's ID must match the authenticated server session; the user must currently have access to the installation and selected repository. The app installation must still be active. Mint a token scoped to exactly one numeric repository ID and explicit read-only permissions. Reject unexpected token scope, permission or expiry. Revalidate before dispatch and serving private reports. Some enterprise installation types do not support scope narrowing; fail closed rather than granting broader access.

Webhook helper validates HMAC-SHA256 over original bytes and returns normalized event identity and repository IDs. Delivery headers themselves are not signed; the control plane must deduplicate body digests and delivery IDs transactionally, make processing idempotent, and treat events as invalidation hints rather than authorization. Durable deduplication, user authorization revocation, access invalidation and cancellation are pending checkpoints 7/12. Do not persist raw webhook bodies.

The transport uses fixed HTTPS endpoints, no redirects, and bounded response size. Errors are sanitized. Discovery fails on incomplete pagination. No real app or private-repository access is tested yet. Authentication helpers are Python reference implementations; the eventual Workers control plane must implement equivalent contracts or delegate to an authenticated server, with deployment parity tests.

References: https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app ; https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation ; https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
