# Railway template

For the maintainer: the values of the published template in the Railway dashboard, and what was checked on a
real deploy. The public link, with the referral code, is in [`data/go_links.json`](../../data/go_links.json).

**Tested on Railway on 30 December 2026 with image 2.44.0, except two things:** how `X-Forwarded-For` arrives
(step 3) and saving a key from the web UI (step 6).

## Values

| Field | Value |
|---|---|
| Source (Docker image) | `ghcr.io/openosint/openosint:2.44.0` |
| Public networking | HTTP |
| Volume mount path | `/data` |
| Healthcheck path | `/api/health` |
| Start command | leave empty |

| Variable | Value |
|---|---|
| `OPENOSINT_SETUP_TOKEN` | `${{secret(64, "abcdef0123456789")}}` |
| `OPENOSINT_ALLOWED_HOSTS` | `${{RAILWAY_PUBLIC_DOMAIN}},healthcheck.railway.app` |

- **Image tag:** always an exact version, never `latest` or `2.44`, so that everyone gets the version that was
  tested. Railway does not notify users of a template about new Docker images
  ([docs](https://docs.railway.com/templates/updates)), so update the template at every release
  ([RELEASING.md](../../RELEASING.md)). Existing deployments keep their version unless their owner
  turns on [image auto-updates](https://docs.railway.com/deployments/image-auto-updates).
- **`OPENOSINT_SETUP_TOKEN`** is the login password; any user name works. The function makes 64 hex characters.
  Keep the alphabet: OpenOSINT refuses `+`, `/` and `=`, which Railway's base64 examples contain. Do not seal the
  variable: a sealed value is never shown again. Suggested description: "Your login password. The user name can be
  anything."
- **`OPENOSINT_ALLOWED_HOSTS`:** Railway's health check uses the host name `healthcheck.railway.app`
  ([docs](https://docs.railway.com/deployments/healthchecks)). Whoever adds a custom domain must add it here too,
  separated by a comma.
- **Do not set `PORT`:** Railway sets it and the image listens on it.
- **Do not set `OPENOSINT_TRUSTED_PROXY`** until step 3 below is done. The login works without it.
- **Kickback:** keep the template published in Railway's marketplace; unpublished and private templates earn
  nothing ([docs](https://docs.railway.com/templates/kickbacks)).

## First real deploy: checklist

A ticked step passed on the live test above. Repeat them on a deploy made from the template whenever its values change.

- [x] **0. The image is public and the health check passes.** Railway pulls the image and the deploy becomes healthy.
  To check the image alone, this prints `200`, not `401`:

  ```bash
  curl -s -o /dev/null -w '%{http_code}\n' 'https://ghcr.io/token?scope=repository:openosint/openosint:pull&service=ghcr.io'
  ```

- [x] **1. The password is visible in Variables.** Open the service, then Variables. `OPENOSINT_SETUP_TOKEN` shows
  64 characters (0-9, a-f), not the text `${{secret(...)}}`.
- [x] **2. The public domain exists at first start, and the login works.** `OPENOSINT_ALLOWED_HOSTS` contains the
  public domain on the first boot, without a redeploy. The public address answers 401 without the password and 200
  with it; the API answers 403 without the `X-OpenOSINT-Request` header. If the page says "Host not allowed", look at
  `OPENOSINT_ALLOWED_HOSTS`: the health check does not show this problem, because it uses its own host name.
- [ ] **3. How `X-Forwarded-For` arrives. Not tested.** OpenOSINT does not log this header, so use a throwaway
  service: in the same project add the Docker image `traefik/whoami` (it prints the headers it receives), generate a
  domain with target port 80, then run:

  ```bash
  curl -s -H 'X-Forwarded-For: 203.0.113.7' https://WHOAMI-DOMAIN/
  ```

  Write down the `X-Forwarded-For` line, then delete the service. With the trusted-proxy setting OpenOSINT takes
  the **first** address in it. If that is `203.0.113.7`, any visitor can choose the address OpenOSINT sees: do not
  recommend the setting. If it is your real address, Railway replaces the header and it can be reconsidered.
- [x] **4. `/data` is writable** by the container.
- [x] **5. Data in `/data` survives a redeploy** (a short interruption is normal with a volume).
- [ ] **6. Saving a key from the web UI. Not tested.** Sign in and save any key in Settings (a dummy value is enough).
  The page reports no error, the deploy log has no "Permission denied", and the key is still set after a redeploy.
  Then remove it.

## Before merging the deploy button

- [x] The real template URL is in `data/go_links.json`.
- [ ] The same two entries are in the redirect table of the private monitor repo, and the monitor is deployed.
- [ ] `python scripts/check_go_links.py` passes. A 302 alone proves nothing: the redirect service also answers 302,
  to the sponsors page, for a slug it does not know. The script compares the exact target.

## Open items

- **The container runs as root.** Railway mounts volumes as root, and `/data` is writable this way, but a non-root
  image would be safer. If the image changes to another user, Railway asks for `RAILWAY_RUN_UID=0`
  ([docs](https://docs.railway.com/volumes/reference)), which undoes it.
- **Steps 3 and 6 are untested.** Until step 3 is done, leave `OPENOSINT_TRUSTED_PROXY` unset.
