import os, sqlite3, logging
from datetime import datetime, timedelta, timezone
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from dotenv import load_dotenv
from tracking import router as tracking_router, init_tracking_db, results_polling_loop

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
PAYMENT_INSTRUCTIONS = os.getenv("PAYMENT_INSTRUCTIONS", "Contact the project administrator for payment instructions.")
DB_PATH = os.getenv("DB_PATH", "ptcr.sqlite3")
PLANS = {"STARTER": 29, "PRO": 49, "FEATURED": 79}

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()
dp.include_router(tracking_router)

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS members(
          id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER UNIQUE,
          name TEXT NOT NULL, username TEXT, country TEXT, sport TEXT,
          channel_url TEXT NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
          verification TEXT NOT NULL DEFAULT 'unverified', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS subscriptions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL,
          plan TEXT NOT NULL, amount_eur INTEGER NOT NULL, status TEXT NOT NULL,
          starts_at TEXT, ends_at TEXT, created_at TEXT NOT NULL,
          FOREIGN KEY(member_id) REFERENCES members(id)
        );
        CREATE TABLE IF NOT EXISTS payment_proofs(
          id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL,
          file_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
          created_at TEXT NOT NULL, reviewed_by INTEGER, reviewed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS picks(
          id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL,
          market TEXT NOT NULL, odds REAL NOT NULL, stake REAL NOT NULL,
          published_at TEXT NOT NULL, event_start TEXT NOT NULL,
          result TEXT NOT NULL DEFAULT 'pending', net_profit REAL DEFAULT 0,
          FOREIGN KEY(member_id) REFERENCES members(id)
        );
        CREATE TABLE IF NOT EXISTS audit_log(
          id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER NOT NULL,
          action TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER,
          details TEXT, created_at TEXT NOT NULL
        );
        """)

def log_action(actor, action, entity, entity_id=None, details=""):
    with db() as c:
        c.execute("INSERT INTO audit_log(actor_id,action,entity,entity_id,details,created_at) VALUES(?,?,?,?,?,?)",
                  (actor, action, entity, entity_id, details, datetime.now(timezone.utc).isoformat()))

def is_admin(uid): return uid in ADMIN_IDS

def main_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏆 View Ranking", callback_data="ranking")],
        [InlineKeyboardButton(text="👤 Become a Tipster", callback_data="apply")],
        [InlineKeyboardButton(text="ℹ️ How it works", callback_data="how")]
    ])

class Apply(StatesGroup):
    name = State()
    username = State()
    country = State()
    sport = State()
    channel = State()
    plan = State()
    proof = State()

@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(
        "🏆 <b>PT CAPPERS RANKING</b>\n\nIndependent directory and performance ranking of sports tipsters operating in Portugal.\n\nBrowse profiles or apply to become a listed tipster.",
        reply_markup=main_kb()
    )

@dp.message(Command("admin"))
async def admin_cmd(m: Message):
    if not is_admin(m.from_user.id):
        return await m.answer("Access denied.")
    with db() as c:
        pending = c.execute("SELECT COUNT(*) n FROM members WHERE status='pending'").fetchone()["n"]
        proofs = c.execute("SELECT COUNT(*) n FROM payment_proofs WHERE status='pending'").fetchone()["n"]
    await m.answer(f"<b>Admin dashboard</b>\nPending applications: {pending}\nPending payment proofs: {proofs}\n\nUse /pending to review applications and payments.")

@dp.message(Command("pending"))
async def pending_cmd(m: Message):
    if not is_admin(m.from_user.id): return
    with db() as c:
        rows = c.execute("""SELECT m.id,m.name,m.username,m.plan,m.channel_url,p.id proof_id,p.file_id
          FROM members m LEFT JOIN payment_proofs p ON p.member_id=m.id AND p.status='pending'
          WHERE m.status='pending' ORDER BY m.id""").fetchall()
    if not rows: return await m.answer("No pending applications.")
    for r in rows:
        kb = InlineKeyboardMarkup(inline_keyboard=[
          [InlineKeyboardButton(text="Approve & activate 30 days", callback_data=f"approve:{r['id']}"),
           InlineKeyboardButton(text="Reject", callback_data=f"reject:{r['id']}")]
        ])
        await m.answer(f"Application #{r['id']}\nName: {r['name']}\nTelegram: @{r['username'] or 'not set'}\nPlan: {r['plan']} (€{PLANS.get(r['plan'],0)})\nChannel: {r['channel_url']}", reply_markup=kb)
        if r["file_id"]:
            await m.answer_document(r["file_id"], caption=f"Payment proof for application #{r['id']}")

@dp.callback_query(F.data == "ranking")
async def ranking(q: CallbackQuery):
    with db() as c:
        rows = c.execute("""SELECT m.id,m.name,m.sport,m.channel_url,m.verification,
          COUNT(CASE WHEN p.result IN ('win','loss','void') THEN p.id END) picks,
          SUM(CASE WHEN p.result='win' THEN 1 ELSE 0 END) wins, SUM(CASE WHEN p.result='loss' THEN 1 ELSE 0 END) losses,
          COALESCE(SUM(CASE WHEN p.result!='pending' THEN p.net_profit ELSE 0 END),0) profit,
          COALESCE(SUM(CASE WHEN p.result IN ('win','loss') THEN p.stake ELSE 0 END),0) stakes
          FROM members m LEFT JOIN picks p ON p.member_id=m.id AND p.result!='pending'
          WHERE m.status='active' GROUP BY m.id ORDER BY
          CASE WHEN SUM(CASE WHEN p.result IN ('win','loss') THEN p.stake ELSE 0 END)>0 THEN SUM(p.net_profit)/SUM(CASE WHEN p.result IN ('win','loss') THEN p.stake ELSE 0 END) ELSE -999 END DESC""").fetchall()
    if not rows:
        await q.message.answer("The public ranking is being prepared. No active tipsters yet.")
    else:
        text = "<b>🇵🇹 PUBLIC TIPSTER RANKING</b>\n\n"
        for i,r in enumerate(rows,1):
            roi = (100*r["profit"]/r["stakes"]) if r["stakes"] else 0
            wr = (100*r['wins']/(r['wins']+r['losses'])) if (r['wins']+r['losses']) else 0
            text += f"{i}. <b>{r['name']}</b> — ROI {roi:+.2f}% | Profit {r['profit']:+.2f}u | Win rate {wr:.1f}% | {r['picks']} picks\n"
            text += f"   {r['sport']} · {r['verification'].title()}\n"
            text += f"   <a href='{r['channel_url']}'>Visit Telegram channel</a>\n\n"
        await q.message.answer(text, disable_web_page_preview=True)
    await q.answer()

@dp.callback_query(F.data == "how")
async def how(q: CallbackQuery):
    await q.message.answer("Tipsters pay a monthly listing fee. Payment does not buy a ranking position. Public profiles show tracked results, and visitors can open each tipster's own Telegram channel. Statistics are marked as unverified until reviewed.")
    await q.answer()

@dp.callback_query(F.data == "apply")
async def apply_start(q: CallbackQuery, state: FSMContext):
    await state.set_state(Apply.name)
    await q.message.answer("Application 1/6\nEnter your public tipster or brand name:")
    await q.answer()

@dp.message(Apply.name)
async def apply_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text[:100])
    await state.set_state(Apply.username)
    await m.answer("Application 2/6\nEnter your Telegram username (without @), or type none:")

@dp.message(Apply.username)
async def apply_username(m: Message, state: FSMContext):
    await state.update_data(username="" if m.text.lower()=="none" else m.text.lstrip("@")[:64])
    await state.set_state(Apply.country)
    await m.answer("Application 3/6\nConfirm your connection to Portugal (e.g. based in Portugal / operating in Portugal):")

@dp.message(Apply.country)
async def apply_country(m: Message, state: FSMContext):
    await state.update_data(country=m.text[:120])
    await state.set_state(Apply.sport)
    await m.answer("Application 4/6\nMain sport (Football, Tennis, Basketball, Multiple sports):")

@dp.message(Apply.sport)
async def apply_sport(m: Message, state: FSMContext):
    await state.update_data(sport=m.text[:80])
    await state.set_state(Apply.channel)
    await m.answer("Application 5/6\nSend your public Telegram channel link (https://t.me/...):")

@dp.message(Apply.channel)
async def apply_channel(m: Message, state: FSMContext):
    url = (m.text or "").strip()
    if not (url.startswith("https://t.me/") or url.startswith("http://t.me/")):
        return await m.answer("Please send a valid public Telegram link starting with https://t.me/")
    await state.update_data(channel=url)
    await state.set_state(Apply.plan)
    kb = InlineKeyboardMarkup(inline_keyboard=[
      [InlineKeyboardButton(text="STARTER — €29/month", callback_data="plan:STARTER")],
      [InlineKeyboardButton(text="PRO — €49/month", callback_data="plan:PRO")],
      [InlineKeyboardButton(text="FEATURED — €79/month", callback_data="plan:FEATURED")]
    ])
    await m.answer("Application 6/6\nChoose your monthly listing plan:", reply_markup=kb)

@dp.callback_query(F.data.startswith("plan:"))
async def choose_plan(q: CallbackQuery, state: FSMContext):
    plan = q.data.split(":")[1]
    if plan not in PLANS: return await q.answer("Invalid plan.", show_alert=True)
    data = await state.get_data()
    if not data.get("name"):
        await state.clear()
        return await q.message.answer("Application expired. Please start again using /start.")
    with db() as c:
        cur = c.execute("""INSERT INTO members(telegram_id,name,username,country,sport,channel_url,plan,status,created_at)
          VALUES(?,?,?,?,?,?,?,'pending',?)""",
          (q.from_user.id,data["name"],data.get("username"),data["country"],data["sport"],data["channel"],plan,datetime.now(timezone.utc).isoformat()))
        member_id = cur.lastrowid
    await state.clear()
    await q.message.answer(f"Application #{member_id} received.\n\nPlan: {plan} — €{PLANS[plan]}/month\n\nPayment instructions:\n{PAYMENT_INSTRUCTIONS}\n\nAfter paying, send a screenshot or PDF receipt here using /proof {member_id} followed by the file.")
    for aid in ADMIN_IDS:
        try: await q.bot.send_message(aid, f"New tipster application #{member_id}: {data['name']} — {plan}. Review with /pending.")
        except Exception: pass
    await q.answer("Application submitted.")

@dp.message(Command("proof"))
async def proof_cmd(m: Message):
    parts = (m.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await m.answer("Usage: send /proof APPLICATION_ID, then attach your payment receipt as a document or photo.")
    member_id = int(parts[1])
    with db() as c:
        row = c.execute("SELECT id FROM members WHERE id=? AND telegram_id=?", (member_id,m.from_user.id)).fetchone()
    if not row: return await m.answer("Application not found.")
    await m.answer(f"Now attach your payment receipt as a photo or document for application #{member_id}.")

@dp.message(F.photo | F.document)
async def receive_proof(m: Message):
    with db() as c:
        row = c.execute("SELECT id FROM members WHERE telegram_id=? AND status='pending' ORDER BY id DESC LIMIT 1",(m.from_user.id,)).fetchone()
        if not row: return
        file_id = m.photo[-1].file_id if m.photo else m.document.file_id
        c.execute("INSERT INTO payment_proofs(member_id,file_id,created_at) VALUES(?,?,?)",(row["id"],file_id,datetime.now(timezone.utc).isoformat()))
    await m.answer("Payment proof received. The admin team will review it.")
    for aid in ADMIN_IDS:
        try: await m.bot.send_message(aid, f"Payment proof received for application #{row['id']}. Use /pending.")
        except Exception: pass

@dp.callback_query(F.data.startswith("approve:"))
async def approve(q: CallbackQuery):
    if not is_admin(q.from_user.id): return await q.answer("Access denied.",show_alert=True)
    mid = int(q.data.split(":")[1])
    now = datetime.now(timezone.utc); end = now + timedelta(days=30)
    with db() as c:
        m = c.execute("SELECT * FROM members WHERE id=?",(mid,)).fetchone()
        if not m: return await q.answer("Not found.")
        c.execute("UPDATE members SET status='active' WHERE id=?",(mid,))
        c.execute("INSERT INTO subscriptions(member_id,plan,amount_eur,status,starts_at,ends_at,created_at) VALUES(?,?,?,'active',?,?,?)",
          (mid,m["plan"],PLANS[m["plan"]],now.isoformat(),end.isoformat(),now.isoformat()))
        c.execute("UPDATE payment_proofs SET status='approved',reviewed_by=?,reviewed_at=? WHERE member_id=? AND status='pending'",
          (q.from_user.id,now.isoformat(),mid))
    log_action(q.from_user.id,"activate","member",mid,"Manual payment approved; 30-day term")
    try: await q.bot.send_message(m["telegram_id"],f"Your PT CAPPERS RANKING profile is now active for 30 days. Welcome!")
    except Exception: pass
    await q.message.edit_reply_markup(reply_markup=None)
    await q.answer("Activated.")

@dp.callback_query(F.data.startswith("reject:"))
async def reject(q: CallbackQuery):
    if not is_admin(q.from_user.id): return await q.answer("Access denied.",show_alert=True)
    mid = int(q.data.split(":")[1])
    with db() as c:
        row = c.execute("SELECT telegram_id FROM members WHERE id=?",(mid,)).fetchone()
        c.execute("UPDATE members SET status='rejected' WHERE id=?",(mid,))
        c.execute("UPDATE payment_proofs SET status='rejected',reviewed_by=?,reviewed_at=? WHERE member_id=? AND status='pending'",
                  (q.from_user.id,datetime.now(timezone.utc).isoformat(),mid))
    log_action(q.from_user.id,"reject","member",mid)
    if row:
        try: await q.bot.send_message(row["telegram_id"],"Your application was not approved. Please contact the project team for details.")
        except Exception: pass
    await q.message.edit_reply_markup(reply_markup=None)
    await q.answer("Rejected.")

async def main():
    if not TOKEN:
        raise RuntimeError("Set BOT_TOKEN in .env before starting.")
    init_db()
    init_tracking_db()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    poll_task = asyncio.create_task(results_polling_loop(bot))
    try:
        await dp.start_polling(bot)
    finally:
        poll_task.cancel()
        await bot.session.close()

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
