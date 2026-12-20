# error-of paid plan via GitHub Marketplace — runbook

Goal: a paid **Teams** plan for error-of, billed by GitHub (GitHub takes the money and pays you out). The free CLI/MCP/Action stays free; the paid plan unlocks the hosted team features (cross-machine pattern sync, custom invariant packs).

## Why parts of this are yours, not Claude's

GitHub only lets an **organization** sell paid Marketplace plans, and only after:
- the org passes **publisher verification** (org profile, 2FA for all members), and
- for paid plans, you submit **financial / tax / bank** details for payouts, and
- the listing passes **GitHub review**.

Org is ready: **emptycenter**. The rest below marked (YOU) needs your GitHub login and identity/finance; Claude cannot do them. Everything marked (DONE/READY) is built.

## Steps

1. (YOU) Create a GitHub App under the **emptycenter** org: org Settings → Developer settings → GitHub Apps → New GitHub App.
   - Name: `error-of`
   - Homepage URL: https://0x-auth.github.io/error-of/
   - Webhook URL: `https://api.bitsabhi.com/gh/marketplace`  (handler is READY below)
   - Webhook secret: generate one; put it in the worker as secret `GH_MARKETPLACE_SECRET`.
   - Permissions: Repository → Metadata (read). That is enough.
   - Event: subscribe to **Marketplace purchase**.
2. (YOU) List the App on the Marketplace: define plans — Free, and Team (suggest per-seat/month, e.g. $12–20/seat or a flat $49–99/mo team). Accept the Marketplace Developer Agreement.
3. (YOU) Publisher verification for emptycenter: enable 2FA for all org members, complete the org profile, submit financial/tax info for payouts.
4. (YOU) Submit the listing for review. Once approved, it is live and GitHub bills + pays out.
5. (READY) Backend: the webhook handler (below) receives purchase events and records account → plan, so the paid tools can gate on it.

## READY — Marketplace webhook handler (drop into the lambda-g-api worker)

Add a route `/gh/marketplace` that verifies GitHub's signature and stores the plan. Preserve existing bindings on deploy.

```js
// in the worker: handle GitHub Marketplace purchase webhooks
async function handleGhMarketplace(request, env) {
  const raw = await request.text();
  const sig = request.headers.get('X-Hub-Signature-256') || '';
  const key = await crypto.subtle.importKey(
    'raw', new TextEncoder().encode(env.GH_MARKETPLACE_SECRET),
    { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const mac = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(raw));
  const expect = 'sha256=' + [...new Uint8Array(mac)].map(b => b.toString(16).padStart(2, '0')).join('');
  // constant-time compare
  if (sig.length !== expect.length) return new Response('bad sig', { status: 401 });
  let ok = 0; for (let i = 0; i < sig.length; i++) ok |= sig.charCodeAt(i) ^ expect.charCodeAt(i);
  if (ok !== 0) return new Response('bad sig', { status: 401 });

  const e = JSON.parse(raw);                 // marketplace_purchase event
  const mp = e.marketplace_purchase || {};
  const account = mp.account && (mp.account.login || mp.account.id);
  const plan = mp.plan && mp.plan.name;      // e.g. "Free" / "Team"
  const action = e.action;                   // purchased | changed | cancelled | pending_change
  if (account) {
    const active = action !== 'cancelled';
    await env.KV.put('ghplan:' + account, JSON.stringify({ plan, active, at: Date.now() }));
  }
  return new Response('ok');
}
// route: if (url.pathname === '/gh/marketplace' && request.method === 'POST') return handleGhMarketplace(request, env);
```

Then the paid error-of cloud tools check `ghplan:<account>` (or the eo_live_ key's plan) before serving team features. Secret to set: `wrangler secret put GH_MARKETPLACE_SECRET`.

## Status
- Free Action: released (v0.4.0). Marketplace listing of the Action = one toggle on the release (YOU).
- Paid App: org ready (emptycenter); app registration + verification + listing + review = YOU; webhook backend = READY above.
