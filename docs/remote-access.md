# Private remote access

The Mac Mini runs the web UI and FastAPI on the same origin. PostgreSQL and
Ollama stay on Mac Mini loopback. Tailscale provides the private network and
HTTPS proxy. The DataOps bearer token protects the application separately and
grants access to all conversation history.

## Set up the devices

1. Install the [standalone Tailscale client for macOS](https://tailscale.com/docs/install/mac)
   on the Mac Mini and MacBook. Open it and follow the prompts to connect both
   devices to the same tailnet. Approve the VPN configuration when macOS asks.
2. Install [Tailscale for iOS](https://tailscale.com/docs/install/ios) from the
   App Store on the iPhone, sign in to the same tailnet, and connect the VPN.
3. On the Mac Mini, use the Tailscale menu or run `tailscale status` and
   `tailscale ip -4`. The [Machines page](https://login.tailscale.com/admin/machines)
   also shows the device name and addresses. Use the HTTPS URL printed by Serve.
4. Enable [MagicDNS](https://tailscale.com/docs/features/magicdns) and HTTPS
   certificates for the tailnet if prompted. Configure tailnet policy to allow
   only the intended users or devices to reach the Mac Mini on TCP 443.

## Start DataOps AI

Generate a high-entropy token locally with `openssl rand -hex 32` and put its
output in the existing `.env` on the Mac Mini. Keep the file private with
`chmod 600 .env`. Use these settings and replace the token placeholder:

```dotenv
DATAOPS_API_HOST=127.0.0.1
DATAOPS_API_PORT=8000
DATAOPS_API_AUTH_ENABLED=true
DATAOPS_API_TOKEN=<generated-token>
DATAOPS_API_PUBLIC_HEALTH=false
```

On the Mac Mini:

```sh
make infra-up
make db-migrate
make serve
```

In a separate terminal:

```sh
tailscale serve --bg http://127.0.0.1:8000
tailscale serve status
```

Open the printed `https://<mac-mini>.<tailnet>.ts.net/` URL on the MacBook and
in Safari on the iPhone. Enter the token into the UI. Verify that a wrong token
is rejected, then open System status and ask “What machine are you running on?”
Reopen that conversation after reloading the page. Tailscale Serve is private
to the tailnet. Keep Funnel and router port forwarding disabled.
See the [Tailscale Serve command reference](https://tailscale.com/docs/reference/tailscale-cli/serve).

Keep the API on loopback for this deployment. A bind of `0.0.0.0`
would also listen on Wi-Fi and Ethernet and is unnecessary with Serve.
Run `uv run dataops security-check` from the Mac Mini checkout after setup.
See the [security guide](security.md) for token rotation, device approval,
tailnet grants, backup handling, and incident response.

## Start after macOS login

Use a per-user LaunchAgent. This starts after login, including the first login
after a reboot. Docker Desktop and the native Ollama service must also start
for database and model readiness. Run the migration manually before enabling
the agent and after upgrades that add schema revisions. PostgreSQL already uses
a container restart policy. Exit any foreground `make serve` first.

Save the following as `~/Library/LaunchAgents/local.dataops-ai.plist`.
Replace `/absolute/path/to/dataops-ai` with your checkout path in both places.
Use the path to your bootstrapped environment and keep secrets in `.env`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.dataops-ai</string>
  <key>WorkingDirectory</key><string>/absolute/path/to/dataops-ai</string>
  <key>ProgramArguments</key>
  <array>
    <string>/absolute/path/to/dataops-ai/.venv/bin/python</string>
    <string>-m</string><string>apps.api.server</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
</dict>
</plist>
```

```sh
plutil -lint "$HOME/Library/LaunchAgents/local.dataops-ai.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/local.dataops-ai.plist"
launchctl print "gui/$(id -u)/local.dataops-ai"
# Stop and unload the service
launchctl bootout "gui/$(id -u)/local.dataops-ai"
```

This setup requires a macOS login. A FileVault-protected Mac Mini may require
local action after a power cycle. Rotate the API token by replacing it in
`.env` and restarting the API. All authorized clients share a single token and
history, so share access only with trusted operators.
