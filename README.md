# PT CAPPERS RANKING — Telegram MVP

Starter implementation for a Telegram-only tipster directory with manual monthly payments and team moderation.

## Included
- Public `/start` menu and ranking view
- Tipster application flow
- Starter / Pro / Featured plan selection (€29 / €49 / €79)
- Manual payment instructions and receipt submission
- Admin application review via `/admin` and `/pending`
- Manual approval activates a 30-day membership
- Basic SQLite records for members, subscriptions, picks, payment proofs and audit events

## Not yet production-ready
This is a functional starter, not a fully audited commercial platform. Before public launch:
- Have a Portugal-qualified lawyer review the business model, advertising, links to paid betting channels, age controls, consumer terms and GDPR.
- Add expiry enforcement and renewal reminders (the schema stores end dates; this starter does not yet automatically suspend expired profiles).
- Add secure pick submission and result verification workflows. The current ranking reads recorded picks, but no public pick-entry/admin settlement interface is included yet.
- Add admin roles, rate limiting, backup/restore, error monitoring and database migration tooling.
- Review privacy notices, retention periods and secure handling of payment receipts.
- Never store card data. This version uses manual bank-transfer/payment instructions only.

## Setup
1. Create a Telegram bot with BotFather and copy its token.
2. Obtain Telegram numeric user IDs for each admin.
3. Copy `.env.example` to `.env` and fill in `BOT_TOKEN`, `ADMIN_IDS`, and payment instructions.
4. Install Python 3.11+.
5. Run:
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   python bot.py
   ```
6. Open the bot and send `/start`.

## Admin commands
- `/admin` — dashboard counts
- `/pending` — review applications and payment proofs
- Use the inline Approve or Reject buttons. Approval starts a 30-day period.

## Applicant flow
- `/start` → Become a Tipster
- Complete the application
- Select plan
- Follow payment instructions
- Send `/proof APPLICATION_ID`, then attach receipt
- Wait for admin review

## Important operational note
The current receipt handler associates a submitted receipt with the applicant's most recent pending application. For a live launch, replace this with an explicit proof-upload state tied to the exact application ID, and add admin role permissions. Do not use this starter with real customer data until those controls and the legal review are complete.

## Pick tracking module (v2)

The `tracking.py` module adds screenshot intake and flat-stake tracking:

- **Direct intake:** an active tipster sends/forwards a screenshot to the bot in private chat.
- **Automatic channel intake:** tipster adds the bot as a channel administrator, then runs `/bindchannel @public_channel` in a private chat. Photo posts in that channel are collected automatically.
- **OCR:** optional Tesseract OCR extracts text and attempts to detect decimal odds. Install the Tesseract system binary on the server; Python packages alone are not sufficient. OCR is best-effort and must not be treated as proof.
- **Review:** admins use `/picks`, then approve/reject. A pick cannot be approved until odds, publication timestamp and event start are present and publication precedes event start.
- **Manual metadata:** `/setodds PICK_ID 1.95`, `/setpublished PICK_ID 2026-12-15T17:00:00+00:00`, `/setevent PICK_ID 2026-12-15T19:00:00+00:00`, `/settype PICK_ID FREE|PAID`.
- **Settlement:** `/settle PICK_ID WIN|LOSS|VOID`. Each non-void pick has 1 unit stake. WIN profit = odds - 1; LOSS = -1; VOID = 0 and zero effective stake.
- **Stats:** `/pickstats` gives admins a flat-stake summary.

### Important limitations

1. Telegram channel collection works only after the bot is added as an administrator and only for posts delivered to it after connection. It cannot retroactively read old channel history.
2. Direct screenshots without Telegram forward metadata do not prove their original publication time. An admin must only enter a publication timestamp when there is supporting evidence.
3. OCR may misread odds, team names and markets. Every submission stays pending until an admin checks it.
4. Results are settled manually in this version. Automatic settlement requires a selected sports-results data provider, sport/league coverage, event matching and a correction policy.
5. The public ranking uses the existing results table; the module keeps a link to the exact row so settlement cannot accidentally update a different pick.
6. Configure a backup and retention policy for original screenshots. Do not promise fully automated verification from screenshots alone.

## Automatic football results (v3 module)

The bot can poll API-Football v3 every 5 minutes for linked football fixtures. Configure `API_FOOTBALL_KEY` in `.env` and install the requirements. This is optional; without the key, manual `/settle` remains available. Provider subscription limits and coverage apply.

Admin workflow for each approved pick:

1. `/setmarket PICK_ID HOME|DRAW|AWAY|OVER|UNDER|BTTS_YES|BTTS_NO [LINE]`
2. `/linkfixture PICK_ID FIXTURE_ID` (fixture ID is from API-Football)
3. The background poller checks the fixture. You can also run `/syncresults` manually.

Supported settlement:
- `HOME`, `DRAW`, `AWAY` for 1X2 outcomes.
- `OVER` / `UNDER` with a numeric total-goals line (e.g. 2.5).
- `BTTS_YES` / `BTTS_NO` for both teams to score.

Only full-time statuses FT/AET/PEN are considered. For a total-goals line that lands exactly on the line, the pick is settled as `VOID`. The module uses the final score returned by the provider; it does not yet support player props, corners, cards, handicaps, accumulators, tennis, basketball, or other sports. Those markets must remain manual until a sport-specific evaluator is implemented. Fixture IDs and market mapping are deliberately admin-confirmed; OCR must not guess them. The API key is a secret and must never be posted in Telegram or shared in chat.

Automatic result settlement is not a substitute for an audited data feed. Check the provider's competition coverage, settlement rules (especially extra time/penalties), terms, and rate limits before public launch.
