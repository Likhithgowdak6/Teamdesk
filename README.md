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

**OpenWA.** Start the stack with `docker compose --env-file .env.saas -f compose.saas.yaml --profile openwa up -d --build`. The private gateway generates its bootstrap credential. Teamdesk provisions a session and a scoped key for each workspace and registers its signed webhook. Go to **Settings → Connect OpenWA**, then scan the code under **WhatsApp → Linked devices → Link a device**. The public HTTPS endpoint must be reachable from the gateway. The gateway uses the Baileys engine, which can send buttons. Setting `OPENWA_ENGINE=whatsapp-web.js` switches back to messages that say what to type. Each engine keeps its own link, so scan the code again after changing it.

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

## Tap instead of typing

Messages that expect an answer come with buttons to tap: **Start**, **Done** and **Write an update** or **Checklist** on a task, **Approve** and **Request changes** on a review, **Assign** and **Cancel** on a draft, and similar choices for attendance, reminders and agendas. Send `Menu` to see what you can do now. Typed commands keep working.

A phone linked through OpenWA needs the gateway in `gateway/`, which `compose.saas.yaml` and `compose.openwa.yaml` build. It adds a button route to OpenWA 0.41.2, runs it on the Baileys engine, and includes two later Baileys fixes: one that makes phones show the buttons, and one that stops a caller passing for someone else's number. WhatsApp doesn't officially support buttons from linked phones, so an app update could hide them. If the gateway can't send buttons, the message says what to type instead. Numbers on Meta's API get the same buttons, or a list when there are more than three choices or a long label.

WhatsApp shows up to three buttons on a message. With more choices it shows the first two and **See all options**.

An answer counts only from the person it was sent to. One about an older draft, review or day is refused with an explanation. Checking out before the shift ends asks first, because it can't be undone.

## Walkthrough commands

| Send in WhatsApp | Result |
| --- | --- |
| `In`, `Lunch break`, `Back from break`, `Out` | Record your shift and breaks. |
| `Ask Rahul to finish the revised proposal by 5 tomorrow` | Draft an assignment. Reply `confirm` to notify Rahul. For times, include AM or PM when the meaning matters. |
| `Task 5 started`, `Task 5 update: Draft sent`, `Task 5 paused`, `Task 5 done` | Update progress and track the time spent in Started. A plain `complete` works when you have one open task. |
| `Ask Rahul to send the stock report by Friday at 5 pm weekly` | Create a weekly schedule. The task detail view lets a manager stop future occurrences. Daily and monthly schedules also work. |
| `My agenda`, `Team agenda` | See what is overdue, due today and awaiting review. The team version is for managers and owners. |
| `Reassign task 5 to Rahul Sharma` | Check who the task moves from and to, then reply `confirm`. |
| `Task 5` | See a task and what you can do with it. |
| `Task 5 checklist`, `Task 5 check 2`, `Task 5 uncheck 2` | Read a checklist, or tick items on your own task. |
| `Approve task 5`, `Request changes on task 5: Attach the revised file` | Decide on work sent to you for review. |
| `Stop updates`, `Start updates` | Turn automatic WhatsApp messages to you off or on. |
| `Daily summary`, `My attendance last week`, `Team attendance this month` | Read current work and attendance summaries. Use `for YYYY-MM-DD to YYYY-MM-DD` for a custom attendance range. |
| `Remind me to call the client at 10 tomorrow` | Set a personal reminder. Weekdays and relative times such as `in 30 minutes` also work. |
| `Get document GST certificate` | Retrieve an owner-only PDF by name. Use `My documents` to list IDs. |
| `Record received INR 2500 from Acme` | Draft an owner-only ledger entry. Reply `confirm` to save it or request `Ledger this month` to review entries. |

At shift end, Teamdesk can send the owner a daily summary and prompt staff to update older open tasks. Both options are configurable under **Settings**. **Attendance** lets managers record leave, half days, or short leave. The summary export includes hours and attendance categories for payroll preparation. Absences are counted from each person's first recorded shift and exclude weekly days off and holidays.

Upload PDFs up to 4 MB in **Documents**, or forward a PDF to the WhatsApp bot with the caption `Save document as GST certificate`. OpenWA must include the PDF inline for a WhatsApp upload. Larger or omitted files can be uploaded through the dashboard. Documents are available to the owner only.

For optional AI bookkeeping, set `TEAMDESK_AI_BOOKKEEPING=1` and `OPENAI_API_KEY` in live mode, then send a message starting with `Book`. For example, send `Book I spent 850 rupees on stationery`. Teamdesk sends that statement to OpenAI to extract a draft, and saves the ledger entry after your confirmation. The ledger records INR receipts and payments and exports CSV. It does not calculate tax or run payroll.

## Projects, checklists and reviews

- **Projects** group tasks, with an optional client label. Owners and managers create, edit and archive them. An archived project keeps its tasks and takes no new ones. Tasks without a project work as before.
- **Tasks** has a board, a filtered list and, for managers, a workload view. Each open task is counted once at most as awaiting review, overdue or due today, so the counts agree on every screen, in exports and in agendas. The task export keeps its original columns first and adds the new ones after them.
- **Checklists** belong to one task. Managers edit the items, and only the person assigned ticks them. Ticking never completes the task. Each occurrence of a recurring task starts with a clear checklist.
- **Templates** save a task name, instructions, priority and checklist to start new tasks from. Changing a template leaves existing tasks alone.
- **Review** is chosen per task by naming an owner or manager. When the work is marked done, its timer stops and it waits for that person. Approving completes it. Requesting changes needs a note and sends it back. The status values stay the same, and the review state is shown and exported separately.
- **Reassigning** an open task keeps its history and the time already recorded. If the timer was running, it pauses until the new person starts.

## Client visits

A client visit is a task with a place and a time to be there. Plan one with **Plan a visit** on the overview, or in WhatsApp, for example `Ask Rahul to visit Sharma Residence at 9 pm`. A request to go somewhere becomes a visit by itself, and asks for a time if there isn't one.

- The person assigned taps each step: on the way, reached, start work, stopped midway, work finished, leaving, back. Every step is stored with the time it was tapped. Typing `Reached` or `Work started` does the same when only one visit fits.
- Half an hour before the visit they get a reminder. At the visit time Teamdesk asks “Have you reached the client location?”, and asks again after 10, 30 and 60 minutes.
- Until they answer, the visit is shown as **Not replied**. After the second question, whoever planned the visit is told, along with owners who agreed to optional notices. If the question couldn't be sent, the visit says **Not delivered** instead.
- `Running late` moves the question to the new time. `Stopped midway` and `Can’t go` ask for the reason and pass it on.
- Managers can record a step for someone who forgot, change the time or address, and cancel a visit nobody has reached yet.

`My visits` and `Team visits` list what is planned. Visits also appear in the daily summary.

## Work updates and the AI key

The overview shows messages from the team that are about work, and keeps personal chat apart. Greetings are filed as personal without asking anyone. For other messages the person is asked **Is this a work update for your manager?** and taps an answer.

In a hosted workspace the owner can instead save an API key under **Settings → AI assistant**. Teamdesk recognises keys from Anthropic, OpenAI, Google Gemini, xAI, Groq, OpenRouter, DeepSeek, Mistral and Together AI, checks the key with a sample message, and picks a small model that the account offers. A key it doesn't recognise is only sent to the provider the owner chooses. The provider then sorts and summarises messages, reads task requests that the rules can't, and writes down voice notes if it can. It never records a visit step without a tap.

The key is encrypted with `TEAMDESK_SECRET_KEY` and only its last four characters are shown. If the provider fails, messages are kept, the person is asked as above, and the message is sorted later. Each workspace can make up to 1,000 AI requests a day.

## Optional WhatsApp notices

The owner chooses these under **Settings → Optional WhatsApp notices**. All of them start off, and each goes only to people ticked there as having agreed.

| Notice | When it is sent |
| --- | --- |
| Morning agenda | Once each working day at the chosen time, to people with something due, overdue or awaiting review. |
| Reminder before a deadline | Once per deadline. It is skipped when the task or its deadline was given inside that window. The existing nudge at the deadline is separate. |
| Overdue alert | Once per missed deadline, during working hours, to the task's reviewer or else to the manager chosen in Settings. |

Anyone can send `Stop updates`. This also stops assignment and deadline messages to them, and an owner can't turn those back on. They still get answers to their own messages. On Meta connections, messages outside the 24-hour service window need the approved template described above.

## Writing tasks your own way

Commands are read by fixed rules on your own server. Task requests can also be informal, in English, Hindi or Kannada, typed in their own script or in English letters:

- `Meera should send the report by tomorrow at 5 pm`
- `मीरा को कल शाम 5 बजे तक रिपोर्ट भेजने के लिए कहो` or `Meera ko kal shaam 5 baje tak report bhejne ko bolo`
- `ಮೀರಾಗೆ ನಾಳೆ ಸಂಜೆ 5 ಗಂಟೆಗೆ ವರದಿ ಕಳುಹಿಸಲು ಹೇಳಿ` or `Meera ge naale sanje 5 gantege report kaluhisalu heli`

Every request becomes a draft. If a name, deadline or project is unclear, Teamdesk asks before it offers `confirm`, and checks the draft again when it is confirmed. A voice note goes through the same steps once it is transcribed, and the reply starts with what was heard.

For requests the rules can't read, set `TEAMDESK_AI_TASKS=1` together with `OPENAI_API_KEY`. Teamdesk then sends that one message and the current time to OpenAI, without the team list, and accepts only a title, name, deadline, priority and project, which it checks like typed ones. It is off by default. `OPENAI_TASK_MODEL` defaults to `gpt-6-luna`.

## Tests

    python -m unittest -v test_saas test_visits

The tests need the packages in `requirements-production.txt`. They run offline, with WhatsApp, transcription and AI replies replaced by samples.

## Existing single-company installations

Existing installations can keep receiving their signed webhooks while moving to the hosted deployment. Use **Settings** in hosted Teamdesk for new WhatsApp connections. Outbound work queued for an old connection stays scoped to that connection.

Optional WhatsApp voice notes use `OPENAI_API_KEY` and `OPENAI_TRANSCRIBE_MODEL`, which defaults to `gpt-transcribe`. OpenWA must include the audio in its webhook for Teamdesk to transcribe it. Otherwise, Teamdesk asks for the command as text.

Open tasks stay on the board until completed. The scheduler queues one follow-up for the assignee when an unfinished task reaches its deadline.

