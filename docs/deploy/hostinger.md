# Hostinger VPS

**Not available yet.** There is no one-click deploy for Hostinger, and nothing below has been tested there. This
note lists what one would need.

- **HTTPS in front, before anything else.** The browser sends the login password with every request, so over plain
  `http://` anyone on the network path can read it. An `http://SERVER-IP:8080` address is not acceptable, not even
  for a first test.
- **A domain name** that points to the VPS, for the certificate.
- **A reverse proxy that gets the certificate and renews it**, for example Caddy. It must pass the original `Host`
  header on, or OpenOSINT rejects the browser's requests as cross-site. Caddy does this by default; nginx needs
  `proxy_set_header Host $host;`.
- **The container port on loopback only** (`127.0.0.1:8080:8080`), so nobody can go around the proxy. Open only SSH, 80 and 443
  in the firewall. Docker can publish ports past the host's firewall rules, so the firewall alone is not enough.
- **The same settings as on Railway:** a volume on `/data`, an exact image version, the domain in
  `OPENOSINT_ALLOWED_HOSTS`, and a password that a non-expert can find.
- **Someone who installs updates**, for the system and for the image. Railway takes care of the system; a VPS does not.

A one-click version would have to set up the domain and the certificate too. Until it can, it should not be offered.
