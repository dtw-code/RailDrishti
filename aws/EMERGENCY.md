# Emergency: take the public endpoint down

The A3 endpoint is public and unauthenticated. CORS does not restrict it —
CORS is a browser rule, not authentication, and anything that is not a browser
ignores it entirely. Throttling does not cap spend either. So there has to be a
way to stop it in one command, and it must not depend on remembering anything.

Run this first. Everything else is detail.

```powershell
py -3.11 scripts\a3_kill_endpoint.py
```

## What that does, and why that order

| step | effect | reversible |
| --- | --- | --- |
| 1. delete the `$default` stage | the URL stops routing immediately: every request gets 404 from the gateway and **no Lambda is invoked** | yes — re-run `scripts/21_deploy_a3.py`, which recreates the stage and auto-deploys |
| 2. remove the gateway's invoke permission | even a surviving route cannot reach the function | yes — same script re-adds it |

Deleting the stage is first because it is the only step that stops requests
reaching anything at all. Removing the invoke permission alone would leave the
gateway answering **500** — the function is unreachable but every request is
still received, and a received request is a billable request.

## If you want it gone rather than stopped

```powershell
aws apigatewayv2 delete-api --api-id <apiId> --region ap-southeast-2 --profile gatetime
```

That takes the routes, integration and stage with it. The function, the bucket
and the artefacts are untouched, so A1 and A2 keep working and
`scripts/21_deploy_a3.py` rebuilds the endpoint from scratch.

## What NOT to rely on

- **Setting the throttle to 0.** The gateway then answers 429, and a 429 is a
  request it received. AWS meters calls received; the documentation does not
  exempt 4xx. Throttling shapes traffic, it does not stop billing.
- **Deleting the Lambda.** The endpoint stays up and answers 500, still metered,
  and A2 has to be redeployed to recover.
- **The budgets.** $0.01 and $20 are alerts. An alert tells you afterwards.

## Find the API id

```powershell
aws apigatewayv2 get-apis --region ap-southeast-2 --profile gatetime --query "Items[?Name=='gatetime-http'].ApiId" --output text
```
