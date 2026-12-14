
# Security audit — Git Insights V2
Scope: hosted pilot, source at 731839e, native auth/jobs Workers, Pages gateway, Render runner, D1/R2, interpretation path. Targeted source/configuration audit and regression review, not a penetration test or security certification.

## Findings and remediation
- High (residual risk): the persistent scanner supervisor and short-lived scanner share a UID. The latter does not inherit service credentials, but Linux same-UID process inspection is a residual exposure. Supervisor now sets PR_SET_DUMPABLE=0 before reading credentials; Git verifies fetched objects, disallows file protocol and refuses redirects. This is not a sandbox. Public multi-tenant onboarding remains blocked until separate disposable identities/containers, enforced aggregate resources, restricted egress and credential isolation are verified.
- Medium: unauthenticated OAuth initiation could grow D1 state without a bound, especially when cron is missing. Atomically prune expired rows and cap live attempts at 256. Bound callback code size. A global capacity limit is not per-IP bot protection; edge rate limiting is still recommended before public onboarding.
- Medium: a scanner-controlled V2 evidence envelope could include a fabricated interpretation or excessive nesting. Reject reserved interpretation field and malformed/unbounded JSON; cap document tables; strip any preexisting narrative before export and retrieve only authorized independently stored interpretations.
- Medium: exported Markdown could produce automatic links from untrusted text. Encode link punctuation; disallow model URLs and raw HTML. React rendering remains text-only; HTML export uses escape/CSP.
- Low: authenticated dashboard document should receive explicit CSP, frame denial, permissions policy, HSTS and no-store from the gateway rather than relying on static header inheritance.

## Existing controls verified
Canonical origin, browser-bound PKCE/OAuth state, HttpOnly Secure SameSite cookies, encrypted tokens, current GitHub repository authorization, workspace scoping, narrow read-only installation grants, no public Workers endpoints, private R2, service-token-only scanner Access policy, request/job/AI caps, explicit private AI consent, allowlisted aggregate inputs and evidence-hash validation. Existing R2 records and database remain intact. AI narratives are advisory and evidence IDs are not proof of semantic correctness.

## Remaining work
Full dependency and OS advisory scanning, third-party penetration testing, per-job isolation, per-IP edge abuse controls, review of all repository disclosure/privacy flows, session revocation races and concurrent access changes, load and adversarial fuzz testing. Do not represent this pilot as ready for unrestricted private repository processing.

## AI operational hardening
A successful comprehensive scan and a user-requested interpretation now notify the existing queue; the maintenance cron remains the recovery path. The existing durable lease, authorization, consent and 20-call daily budget still govern inference. The output limit is 4096 tokens; concise structured responses are requested. Failure diagnostics identify only the stage (provider, parse, validation or authorization), never prompts, responses or credentials.

## Live report quality follow-up
The first production interpretation completed on its second attempt. Cross-checking the evidence confirmed 73 commits, one contributor, 137 files, 122 completed workflows, 74 successes and 9 failures (89.16% of decisive runs), and 25 documentation files. The two credential-path candidates were .env.example and .env.native.example, not verified secrets. Literal PEM markers in authentication code/tests and a synthetic credential fixture were heuristic matches, not evidence of exposure. Updated static inspection separates templates, requires a multiline PEM body, and labels test/fixture matches. Prompt v2 explicitly distinguishes candidates from exposure and clarifies workflow-rate denominators and review/test limitations.
