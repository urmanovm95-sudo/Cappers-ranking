# PT CAPPERS RANKING — MVP Technical Specification

## Product scope
Telegram-only English-language directory for sports tipsters operating in Portugal. Tipsters pay a monthly listing fee. Visitors browse public profiles and open the tipster's own Telegram channel.

## Roles
- Visitor: view ranking and profiles; follow outbound Telegram links.
- Applicant: submit a listing application and payment proof.
- Active tipster: maintain a paid listing; statistics are displayed with explicit verification labels.
- Moderator: review applications and payment proofs.
- Administrator: manage moderators, plans, records and audit trail.

## Commercial rules
- Starter: €29 / 30 days
- Pro: €49 / 30 days
- Featured: €79 / 30 days
- No free trial.
- Manual payment confirmation.
- Listing payment never determines ranking position.
- Sponsored exposure is labelled and excluded from organic ranking calculations.
- All paying members may have a directory profile, but unverified statistics must be labelled unverified.

## Member lifecycle
Draft → Pending application → Awaiting payment → Payment review → Active (30 days) → Renewal due → Expired / Cancelled / Suspended.
Rejection and suspension reasons are recorded. Historical picks and results are retained according to an approved retention policy.

## Public profile fields
Display name, public Telegram username, operating-country declaration, sports, channel URL, plan-independent statistics, pick count, ROI, net profit, average odds, tracking period, verification status, membership status and last-updated timestamp.

## Ranking rules
- Separate Free and Paid pick datasets.
- Store pick publication timestamp and event start timestamp.
- Only picks published before event start can be counted.
- Preserve losses, voids and corrections.
- Calculate ROI = net profit / total stake × 100.
- Show sample size and tracking period beside ROI.
- Membership tier and payment amount do not change organic rank.
- Until verified, mark statistics as Unverified / Self-reported.
- Corrections create audit events; no silent overwrites.

## Manual payment workflow
1. Applicant selects a plan.
2. Bot displays payment instructions and unique application reference.
3. Applicant submits receipt.
4. Moderator reviews receipt against bank/payment records.
5. Moderator approves or rejects.
6. Approval creates a 30-day subscription record.
7. Renewal is manually reviewed; expired listings are hidden or labelled expired.
8. Refunds, disputes and cancellation policy are documented before accepting money.

## Data model
Members, Plans, Subscriptions, Payments, Picks, Results, Promotions, AdminUsers, AuditLog.
Use unique application IDs and explicit payment-to-application relationships.

## Security and operations
- Restrict moderation commands to configured Telegram user IDs.
- Separate moderator and administrator permissions.
- Keep bot token in environment secrets, never source control.
- Use HTTPS webhook or secure polling host, backups, logs and monitoring.
- Minimize personal data; do not publish identity documents.
- Set retention and deletion procedures under GDPR.
- Do not store payment-card information.

## Deployment gates
Legal review in Portugal; privacy notice and terms; age/eligibility controls; moderation staffing; payment reconciliation process; expiry enforcement; backup/restore test; admin access test; ranking calculation test; anti-fraud review.

## Pick intake and flat-stake tracking (v2)
- Intake sources: private bot submission/forward and connected Telegram channel posts.
- A channel connection is made by an active member using `/bindchannel @channel` after granting the bot administrator access.
- Channel photo posts are collected prospectively; old channel history is not imported.
- OCR is optional, best-effort and non-authoritative. Original Telegram file IDs and source message identifiers are retained.
- Every candidate is pending until moderator review. Approval requires odds, publication timestamp and event start timestamp; publication must precede event start.
- Stake unit is fixed at 1. WIN profit = decimal odds - 1; LOSS = -1; VOID = 0 profit and excluded from effective stake/ROI denominator.
- Admin commands: `/picks`, `/setodds`, `/setpublished`, `/setevent`, `/settype`, `/settle`, `/pickstats`.
- Result settlement is manual in v2. A future sports-data integration must be independently tested for event matching, postponed events, abandoned events, dead heats, void rules and corrections.

## v3 — Automatic football result settlement

- Optional API-Football v3 integration via `API_FOOTBALL_KEY`.
- Background polling every five minutes for approved picks with admin-linked fixture IDs and explicit market codes.
- Supported markets: HOME/DRAW/AWAY, OVER/UNDER (total goals line), BTTS_YES/BTTS_NO.
- Only FT/AET/PEN statuses settle. Unsupported/ambiguous markets remain pending.
- Commands: `/linkfixture PICK_ID FIXTURE_ID`, `/setmarket PICK_ID CODE [LINE]`, `/syncresults`.
- Manual `/settle` remains available as fallback.
- Provider ID, market code, line, provider status, and last checked timestamp are stored on each submission.
