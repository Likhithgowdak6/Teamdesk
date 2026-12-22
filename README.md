# Teamdesk

Teamdesk is a WhatsApp-first workspace for attendance, task delegation, personal reminders, and reports. Its browser dashboard runs directly from this folder using Python and SQLite.

## Hosted SaaS

Use `compose.saas.yaml` for a single-host deployment. Python serves the application and runs the scheduler, WhatsApp worker, account management, and business logic. Browser interactions use JavaScript and CSS. Each company receives its own SQLite database. The registry holds account sessions, invitations, plan expiry, and encrypted WhatsApp credentials.

### Deploy

1. Use a Linux host with Docker Compose and a domain pointing to the host. Allow inbound TCP 80 and 443 so Caddy can issue and renew the site certificate. The web server and worker stay on the private Compose network.
2. Copy `.env.saas.example` to a private `.env.saas` file on the host. Set `TEAMDESK_DOMAIN` to the domain alone. Generate a Fernet key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and set it as `TEAMDESK_SECRET_KEY`. Retain the key separately from database backups so encrypted connections can be recovered.
3. From this folder deploy the stack:

       docker compose --env-file .env.saas -f compose.saas.yaml up -d --build

4. Check `https://<domain>/healthz` and the Compose logs. Provision the first company with the operator command below. The startup config keeps public signup closed unless you set `TEAMDESK_SIGNUP=1`.

       docker compose --env-file .env.saas -f compose.saas.yaml exec app python -m production provision <slug> "<company>" "<owner>" <email> <phone>

5. Sign in as the owner using the workspace ID, email, and password. Register staff and generate one-time dashboard invitations in **Team directory**. Each invited user enters the code from the sign-in page and chooses a password. Employees can still use WhatsApp without a dashboard account.
6. Enable one or both providers using the instructions below. The workspace owner connects WhatsApp in **Settings**. Test a real check-in, task update, and scheduled reminder from a registered staff phone.

The starter deployment runs one web service and one worker. Keep the data volume on local disk and use one worker replica. Reassess the persistence and queue architecture before multi-host deployment. On shared hosting, disable public signup until provisioning, onboarding, provider testing, and operational monitoring are in place.

### Google sign-in

In [Google Auth Platform](https://console.cloud.google.com/auth/overview), configure an **External** audience and create a **Web application** OAuth client. Add `https://<domain>/connect/google/callback` as an authorized redirect URI. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the private deployment configuration, then rebuild and recreate the SaaS app service. Publish the Google app to production to make it available outside the Google test-user list. Follow [Google's OpenID Connect setup](https://developers.google.com/identity/openid-connect/openid-connect) for the consent screen and client.

Once configured, **Continue with Google** lets users with a verified Google email create a seven-day trial workspace after entering their company name, workspace ID, name, and WhatsApp number. Returning users go directly to the workspace they created with Google. This signup option is independent of the password signup toggle. Existing password accounts and staff invitations continue to use their existing sign-in methods.

### WhatsApp connections

**OpenWA.** Start the stack with `docker compose --env-file .env.saas -f compose.saas.yaml --profile openwa up -d --build`. The private gateway generates its bootstrap credential. Teamdesk provisions a session and a scoped key for each workspace and registers its signed webhook. Go to **Settings → Connect OpenWA**, then scan the code under **WhatsApp → Linked devices → Link a device**. The public HTTPS endpoint must be reachable from the gateway. The optional `OPENWA_ENGINE=baileys` selects the Baileys engine for new sessions on the bundled gateway.

**Official Meta WhatsApp.** The operator sets up a dedicated Meta app with WhatsApp and Facebook Login for Business Embedded Signup v4. Authorize `https://<domain>/connect/meta/callback` as an OAuth redirect URI. Supply `META_APP_ID`, `META_LOGIN_CONFIG_ID`, `META_APP_SECRET`, and `META_WEBHOOK_VERIFY_TOKEN` through deployment configuration and keep the secret values private. In the Meta App Dashboard, configure `https://<domain>/webhook/whatsapp` using that verification token and subscribe to `messages`. Meta requires this app-level configuration in its dashboard. For customer onboarding, enable Live mode and obtain the required permissions and approvals from Meta.

The workspace owner clicks **Settings → Connect Meta**, approves access in Meta, and chooses an authorized number. Teamdesk exchanges the authorization code and subscribes the WhatsApp Business Account automatically. Enable `META_REGISTER_NEW_NUMBERS=1` only when onboarding new Cloud API numbers that require registration. Set `META_NOTIFICATION_TEMPLATE` and `META_NOTIFICATION_LANGUAGE` for an approved template with one positional body argument when sending reminders outside the customer-service window.

Both providers deliver incoming chats to Teamdesk over signed webhooks. Teamdesk sends replies and reminders through each provider's message API from its durable outbox. The workspace owner never enters provider keys, tokens, or webhook URLs. Use the dashboard demo to try commands at localhost before connecting a real provider on HTTPS.

### Plans and account recovery

New companies start with a seven-day trial and five seats, including the owner. The available upgrades are Starter with 10 seats, Team with 50 seats, and Business with 150 seats. Expired companies can sign in and export records. Write actions and messaging pause until renewed.

For self-service billing, create Stripe recurring prices and set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and one or more of `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_TEAM`, and `STRIPE_PRICE_BUSINESS`. Enable the Stripe customer portal in the same Stripe account. Register `https://<domain>/webhook/stripe` for `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.expired`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.paid`, and `invoice.payment_failed`. Test checkout, renewal, and cancellation in Stripe test mode before switching both the keys and price IDs to live mode. Open **Billing** as the workspace owner to start checkout or manage a subscription. Stripe confirms payment before Teamdesk activates paid access.

For billing outside Stripe, record the plan and its duration after confirming payment:

    docker compose --env-file .env.saas -f compose.saas.yaml exec app python -m production plan <slug> starter 30

Use `python -m production reset-password <slug> <email>` inside the app container for operator-assisted recovery. It revokes existing sessions for that account.

### Backup and restore

Stop the proxy and worker, then create a backup of the registry and every workspace using the app container. The destination must be a new directory.

    docker compose --env-file .env.saas -f compose.saas.yaml stop proxy worker
    docker compose --env-file .env.saas -f compose.saas.yaml exec app python -m production backup /teamdesk-data/backups/<unique-name>
    docker compose --env-file .env.saas -f compose.saas.yaml exec app python -m production check-backup /teamdesk-data/backups/<unique-name>
    docker compose --env-file .env.saas -f compose.saas.yaml start proxy worker

Copy the verified backup to encrypted off-host storage. Back up the OpenWA volume separately if used. Restore with `python -m production restore <backup-directory> <new-directory>` using the original encryption key. The command requires a fresh destination and revokes copied sessions and invitations. Point a staging instance at the restored directory and verify sign-in, company data, and provider configuration before using it as the active volume.

After deployment, run `python -m production check-release` from an environment with the production settings and public HTTPS access. The check validates TLS, response headers, SaaS mode, worker readiness, and access without a session. Before opening signup, complete a real WhatsApp pilot and a hosted Stripe test if you will accept online subscriptions.

## Start on Windows

Double-click **Start-Teamdesk.cmd**. Keep its terminal open while using the app. You can also run the following command from this folder and visit http://127.0.0.1:8765/ in Chrome or Edge.

    python -B server.py

Use Python 3.11 or later. The demo creates its own database at data/demo.sqlite3 and needs no package installation or service credentials.

## Try the workflows

1. Open **WhatsApp** and select Likhith in the demo account switcher. Send “Assign Arjun to review the handoff by tomorrow at 3 pm”, then “confirm”. The reply gives you a task number.
2. Switch to Arjun and send “task 5 started”, using the returned number. Send “task 5 paused” or “task 5 done” to update progress. **Tasks** shows the status and its history.
3. Send “check in”, “start break”, “back from break”, and “check out”. The register records one shift per member per day, subtracts breaks, and shows tracked work time.
4. In the owner account, send “Remind me to call the client in 30 minutes”. Due reminders appear in **Reminders** and the chat. Open **Reports** to filter dates or export attendance and task CSVs.
5. Open **Settings** in the owner account to set start and end times, weekly days off, holidays, and automatic checkout. The demo starts with auto-checkout off so you can try the whole shift at any time.

Managers and owners can assign tasks and see team records. Employees have access to their own shifts and tasks. The simulator uses a role switcher for testing. “Help” shows available chat commands. Deadlines and work schedules use India Standard Time, with same-day shifts.

## Walkthrough commands

| Send in WhatsApp | Result |
| --- | --- |
| `In`, `Lunch break`, `Back from break`, `Out` | Record your shift and breaks. |
| `Ask Rahul to finish the revised proposal by 5 tomorrow` | Draft an assignment. Reply `confirm` to notify Rahul. For times, include AM or PM when the meaning matters. |
| `Task 5 started`, `Task 5 update: Draft sent`, `Task 5 paused`, `Task 5 done` | Update progress and track the time spent in Started. A plain `complete` works when you have one open task. |
| `Ask Rahul to send the stock report by Friday at 5 pm weekly` | Create a weekly schedule. The task detail view lets a manager stop future occurrences. Daily and monthly schedules also work. |
| `Daily summary`, `My attendance last week`, `Team attendance this month` | Read current work and attendance summaries. Use `for YYYY-MM-DD to YYYY-MM-DD` for a custom attendance range. |
| `Remind me to call the client at 10 tomorrow` | Set a personal reminder. Weekdays and relative times such as `in 30 minutes` also work. |
| `Get document GST certificate` | Retrieve an owner-only PDF by name. Use `My documents` to list IDs. |
| `Record received INR 2500 from Acme` | Draft an owner-only ledger entry. Reply `confirm` to save it or request `Ledger this month` to review entries. |

At shift end, Teamdesk can send the owner a daily summary and prompt staff to update older open tasks. Both options are configurable under **Settings**. **Attendance** lets managers record leave, half days, or short leave. The summary export includes hours and attendance categories for payroll preparation. Absences are counted from each person's first recorded shift and exclude weekly days off and holidays.

Upload PDFs up to 4 MB in **Documents**, or forward a PDF to the WhatsApp bot with the caption `Save document as GST certificate`. OpenWA must include the PDF inline for a WhatsApp upload. Larger or omitted files can be uploaded through the dashboard. Documents are available to the owner only.

For optional AI bookkeeping, set `TEAMDESK_AI_BOOKKEEPING=1` and `OPENAI_API_KEY` in live mode, then send a message starting with `Book`. For example, send `Book I spent 850 rupees on stationery`. Teamdesk sends that statement to OpenAI to extract a draft, and saves the ledger entry after your confirmation. The ledger records INR receipts and payments and exports CSV. It does not calculate tax or run payroll.

## Existing single-company installations

Existing installations can keep receiving their signed webhooks while moving to the hosted deployment. Use **Settings** in hosted Teamdesk for new WhatsApp connections. Outbound work queued for an old connection stays scoped to that connection.

Optional WhatsApp voice notes use `OPENAI_API_KEY` and `OPENAI_TRANSCRIBE_MODEL`, which defaults to `gpt-transcribe`. OpenWA must include the audio in its webhook for Teamdesk to transcribe it. Otherwise, Teamdesk asks for the command as text.

Open tasks stay on the board until completed. The scheduler queues one follow-up for the assignee when an unfinished task reaches its deadline.

