"""Pick intake, screenshot OCR and flat-stake statistics for PT CAPPERS RANKING.

OCR is best-effort. Every detected pick remains pending until reviewed; results are
settled by an admin or by a future trusted sports-results integration.
"""
import os, re, sqlite3, logging, asyncio
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram import Bot

router = Router(name="pick_tracking")
DB_PATH = os.getenv("DB_PATH", "ptcr.sqlite3")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}

try:
    import pytesseract
    from PIL import Image
    import tempfile
    OCR_AVAILABLE = True
except Exception:
    OCR_AVAILABLE = False


def now(): return datetime.now(timezone.utc).isoformat()
def db():
    c = sqlite3.connect(DB_PATH); c.row_factory = sqlite3.Row; return c
def admin(uid): return uid in ADMIN_IDS

def init_tracking_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS channel_links(
          member_id INTEGER PRIMARY KEY, channel_id INTEGER UNIQUE NOT NULL,
          channel_title TEXT, channel_username TEXT, linked_at TEXT NOT NULL,
          FOREIGN KEY(member_id) REFERENCES members(id));
        CREATE TABLE IF NOT EXISTS pick_submissions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL,
          source TEXT NOT NULL, source_chat_id INTEGER, source_message_id INTEGER,
          submitter_id INTEGER, file_id TEXT, caption TEXT, ocr_text TEXT,
          market TEXT, odds REAL, event_start TEXT, published_at TEXT,
          pick_type TEXT NOT NULL DEFAULT 'FREE', status TEXT NOT NULL DEFAULT 'pending',
          result TEXT NOT NULL DEFAULT 'pending', stake REAL NOT NULL DEFAULT 1,
          net_profit REAL NOT NULL DEFAULT 0, review_note TEXT,
          created_at TEXT NOT NULL, reviewed_by INTEGER, reviewed_at TEXT,
          settled_by INTEGER, settled_at TEXT, legacy_pick_id INTEGER,
          FOREIGN KEY(member_id) REFERENCES members(id));
        CREATE INDEX IF NOT EXISTS idx_pick_member_status ON pick_submissions(member_id,status,result);
        CREATE INDEX IF NOT EXISTS idx_channel_links_channel ON channel_links(channel_id);
        """)
        cols = {r['name'] for r in c.execute('PRAGMA table_info(pick_submissions)').fetchall()}
        if 'legacy_pick_id' not in cols: c.execute('ALTER TABLE pick_submissions ADD COLUMN legacy_pick_id INTEGER')
        if 'fixture_id' not in cols: c.execute('ALTER TABLE pick_submissions ADD COLUMN fixture_id TEXT')
        if 'market_code' not in cols: c.execute('ALTER TABLE pick_submissions ADD COLUMN market_code TEXT')
        if 'market_line' not in cols: c.execute('ALTER TABLE pick_submissions ADD COLUMN market_line REAL')
        if 'provider_status' not in cols: c.execute('ALTER TABLE pick_submissions ADD COLUMN provider_status TEXT')
        if 'provider_checked_at' not in cols: c.execute('ALTER TABLE pick_submissions ADD COLUMN provider_checked_at TEXT')


def ocr_file(bot: Bot, file_id: str):
    if not OCR_AVAILABLE: return ""
    # OCR is optional and requires the Tesseract binary on the host.
    import asyncio
    async def _read():
        f = await bot.get_file(file_id)
        with tempfile.NamedTemporaryFile(suffix='.jpg') as tmp:
            await bot.download_file(f.file_path, destination=tmp.name)
            try: return pytesseract.image_to_string(Image.open(tmp.name))[:5000]
            except Exception: return ""
    try: return asyncio.get_event_loop().run_until_complete(_read())
    except RuntimeError: return ""
    except Exception: return ""


def parse_odds(text):
    if not text: return None
    # Recognizes common decimal odds labels and standalone values >= 1.01.
    patterns = [r'(?i)(?:odds?|коэфф(?:ициент)?)\s*[:=@-]?\s*(\d{1,2}[.,]\d{1,3})', r'(?<!\d)([1-9]\d?[.,]\d{1,3})(?!\d)']
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            try:
                value = float(m.group(1).replace(',', '.'))
                if 1.01 <= value <= 100: return value
            except ValueError: pass
    return None


async def create_submission(message: Message, member_id: int, source: str, channel_id=None, source_message_id=None):
    file_id = message.photo[-1].file_id if message.photo else None
    caption = (message.caption or message.text or "")[:4000]
    ocr = ""
    if file_id and OCR_AVAILABLE:
        # Download via the bot's active event loop; run only OCR in a worker thread.
        import asyncio, io
        try:
            tg_file = await message.bot.get_file(file_id)
            image_buffer = io.BytesIO()
            await message.bot.download_file(tg_file.file_path, destination=image_buffer)
            ocr = await asyncio.to_thread(_ocr_bytes, image_buffer.getvalue())
        except Exception as exc:
            logging.warning('Could not OCR screenshot: %s', exc)
    combined = (caption + "\n" + ocr).strip()
    odds = parse_odds(combined)
    published = None
    if source == 'channel' and message.date:
        published = message.date.astimezone(timezone.utc).isoformat()
    elif getattr(message, 'forward_origin', None) and getattr(message.forward_origin, 'date', None):
        published = message.forward_origin.date.astimezone(timezone.utc).isoformat()
    with db() as c:
        cur = c.execute("""INSERT INTO pick_submissions(member_id,source,source_chat_id,source_message_id,
          submitter_id,file_id,caption,ocr_text,odds,published_at,created_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
          (member_id,source,channel_id,source_message_id,message.from_user.id if message.from_user else None,
           file_id,caption,ocr,odds,published,now()))
        pid = cur.lastrowid
    status = "OCR found odds: %.2f" % odds if odds else "Odds not confidently detected"
    timestamp_status = 'publication timestamp captured' if published else 'publication timestamp not available; admin verification required'
    if source != 'channel':
        await message.reply(f"Pick submission #{pid} saved as PENDING. {status}; {timestamp_status}. An admin must verify the pick and event start before it enters the ranking.")
    for aid in ADMIN_IDS:
        try: await message.bot.send_message(aid, f"New pick submission #{pid} from member #{member_id} ({source}). Review with /picks.")
        except Exception: pass


def _ocr_bytes(data: bytes):
    if not OCR_AVAILABLE: return ""
    import io
    try: return pytesseract.image_to_string(Image.open(io.BytesIO(data)))[:5000]
    except Exception as exc:
        logging.warning('OCR failed: %s', exc); return ""


@router.message(Command("bindchannel"))
async def bind_channel(m: Message):
    if not m.from_user: return
    parts = (m.text or '').split(maxsplit=1)
    if len(parts) != 2 or not parts[1].startswith('@'):
        return await m.answer("Usage: /bindchannel @your_public_channel\nFirst add this bot as an administrator in that channel with permission to post/read channel updates.")
    with db() as c:
        member = c.execute("SELECT id FROM members WHERE telegram_id=? AND status='active'", (m.from_user.id,)).fetchone()
    if not member: return await m.answer("Only active listed tipsters can connect a channel.")
    try:
        chat = await m.bot.get_chat(parts[1])
        bot_member = await m.bot.get_chat_member(chat.id, (await m.bot.get_me()).id)
        if bot_member.status not in ('administrator','creator'):
            return await m.answer("The bot is not an administrator in that channel. Add it as an administrator, then retry.")
    except Exception:
        return await m.answer("Could not access that channel. Check the public @username and bot administrator permissions.")
    with db() as c:
        c.execute("INSERT INTO channel_links(member_id,channel_id,channel_title,channel_username,linked_at) VALUES(?,?,?,?,?) ON CONFLICT(member_id) DO UPDATE SET channel_id=excluded.channel_id,channel_title=excluded.channel_title,channel_username=excluded.channel_username,linked_at=excluded.linked_at",
                  (member['id'],chat.id,chat.title,chat.username,now()))
    await m.answer(f"Connected: {chat.title}. New photo posts in this channel will be collected as pending pick submissions.")


@router.message(Command("unbindchannel"))
async def unbind_channel(m: Message):
    with db() as c:
        member = c.execute("SELECT id FROM members WHERE telegram_id=?", (m.from_user.id,)).fetchone()
        if member: c.execute("DELETE FROM channel_links WHERE member_id=?", (member['id'],))
    await m.answer("Channel disconnected.")


@router.channel_post(F.photo)
async def channel_photo_post(m: Message):
    with db() as c:
        link = c.execute("SELECT member_id FROM channel_links WHERE channel_id=?", (m.chat.id,)).fetchone()
    if link:
        await create_submission(m, link['member_id'], 'channel', m.chat.id, m.message_id)


@router.message(F.photo)
async def direct_screenshot(m: Message):
    if not m.from_user or m.chat.type != 'private': return
    with db() as c:
        member = c.execute("SELECT id,status FROM members WHERE telegram_id=?", (m.from_user.id,)).fetchone()
    if member and member['status'] == 'active':
        await create_submission(m, member['id'], 'direct_forward')


@router.message(Command("picks"))
async def pending_picks(m: Message):
    if not admin(m.from_user.id): return
    with db() as c:
        rows = c.execute("SELECT p.*,m.name FROM pick_submissions p JOIN members m ON m.id=p.member_id WHERE p.status='pending' ORDER BY p.id LIMIT 20").fetchall()
    if not rows: return await m.answer("No pending pick submissions.")
    for r in rows:
        text = f"Pick #{r['id']} · {r['name']}\nSource: {r['source']}\nCaption: {(r['caption'] or '')[:900]}\nOCR: {(r['ocr_text'] or '')[:900]}\nDetected odds: {r['odds'] or 'not found'}\nStatus: PENDING"
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Approve',callback_data=f"pickapprove:{r['id']}"),InlineKeyboardButton(text='Reject',callback_data=f"pickreject:{r['id']}")]])
        await m.answer(text, reply_markup=kb)
        if r['file_id']: await m.answer_photo(r['file_id'], caption=f"Original screenshot · Pick #{r['id']}")


@router.callback_query(F.data.startswith('pickapprove:'))
async def approve_pick(q: CallbackQuery):
    if not admin(q.from_user.id): return await q.answer('Access denied',show_alert=True)
    pid=int(q.data.split(':')[1])
    with db() as c:
        p=c.execute("SELECT * FROM pick_submissions WHERE id=?",(pid,)).fetchone()
        if not p: return await q.answer('Not found')
        if not p['odds']:
            return await q.answer('Add/verify odds first; use /setodds ID ODDS',show_alert=True)
        if not p['published_at'] or not p['event_start']:
            return await q.answer('Missing publication/event time. Set with /setpublished ID ISO and /setevent ID ISO.',show_alert=True)
        if p['published_at'] >= p['event_start']:
            return await q.answer('Pick timestamp must be before event start.',show_alert=True)
        c.execute("UPDATE pick_submissions SET status='approved',reviewed_by=?,reviewed_at=? WHERE id=? AND status='pending'",(q.from_user.id,now(),pid))
        # Mirror the approved pick and retain its exact row ID for safe settlement.
        cur = c.execute("INSERT INTO picks(member_id,market,odds,stake,published_at,event_start,result,net_profit) VALUES(?,?,?,?,?,?, 'pending',0)",
                  (p['member_id'],(p['caption'] or p['ocr_text'] or f'Pick #{pid}')[:500],p['odds'],1.0,p['published_at'],p['event_start']))
        c.execute('UPDATE pick_submissions SET legacy_pick_id=? WHERE id=?',(cur.lastrowid,pid))
    await q.message.edit_reply_markup(reply_markup=None); await q.answer('Pick approved')


@router.callback_query(F.data.startswith('pickreject:'))
async def reject_pick(q: CallbackQuery):
    if not admin(q.from_user.id): return await q.answer('Access denied',show_alert=True)
    pid=int(q.data.split(':')[1])
    with db() as c: c.execute("UPDATE pick_submissions SET status='rejected',reviewed_by=?,reviewed_at=? WHERE id=? AND status='pending'",(q.from_user.id,now(),pid))
    await q.message.edit_reply_markup(reply_markup=None); await q.answer('Rejected')


@router.message(Command('setodds'))
async def set_odds(m: Message):
    if not admin(m.from_user.id): return
    p=(m.text or '').split()
    if len(p)!=3: return await m.answer('Usage: /setodds PICK_ID DECIMAL_ODDS')
    try: pid=int(p[1]); odds=float(p[2].replace(',','.'))
    except ValueError: return await m.answer('Invalid ID or odds.')
    if not 1.01 <= odds <= 100: return await m.answer('Odds must be between 1.01 and 100.')
    with db() as c: c.execute("UPDATE pick_submissions SET odds=? WHERE id=? AND status='pending'",(odds,pid))
    await m.answer(f'Odds for pick #{pid} set to {odds:.2f}.')


@router.message(Command('settype'))
async def set_pick_type(m: Message):
    if not admin(m.from_user.id): return
    p=(m.text or '').split()
    if len(p)!=3 or p[2].upper() not in ('FREE','PAID'):
        return await m.answer('Usage: /settype PICK_ID FREE|PAID')
    pid=int(p[1]); kind=p[2].upper()
    with db() as c: c.execute("UPDATE pick_submissions SET pick_type=? WHERE id=? AND status='pending'",(kind,pid))
    await m.answer(f'Pick #{pid} classified as {kind}.')


@router.message(Command('setevent'))
async def set_event(m: Message):
    if not admin(m.from_user.id): return
    p=(m.text or '').split(maxsplit=2)
    if len(p)!=3: return await m.answer('Usage: /setevent PICK_ID YYYY-MM-DDTHH:MM:SS+00:00')
    try: pid=int(p[1]); dt=datetime.fromisoformat(p[2].replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
    except Exception: return await m.answer('Invalid ID/date. Use ISO 8601, e.g. 2026-12-15T19:00:00+00:00')
    with db() as c: c.execute("UPDATE pick_submissions SET event_start=? WHERE id=? AND status='pending'",(dt,pid))
    await m.answer(f'Event start for pick #{pid} saved.')


@router.message(Command('setpublished'))
async def set_published(m: Message):
    if not admin(m.from_user.id): return
    p=(m.text or '').split(maxsplit=2)
    if len(p)!=3: return await m.answer('Usage: /setpublished PICK_ID YYYY-MM-DDTHH:MM:SS+00:00')
    try: pid=int(p[1]); dt=datetime.fromisoformat(p[2].replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
    except Exception: return await m.answer('Invalid ID/date. Use ISO 8601 with timezone.')
    with db() as c: c.execute("UPDATE pick_submissions SET published_at=? WHERE id=? AND status='pending'",(dt,pid))
    await m.answer(f'Publication time for pick #{pid} saved. Use only a timestamp supported by channel/forward evidence.')


@router.message(Command('settle'))
async def settle_pick(m: Message):
    if not admin(m.from_user.id): return
    p=(m.text or '').split()
    if len(p)!=3 or p[2].upper() not in ('WIN','LOSS','VOID'):
        return await m.answer('Usage: /settle PICK_ID WIN|LOSS|VOID')
    pid=int(p[1]); result=p[2].upper()
    with db() as c:
        row=c.execute("SELECT * FROM pick_submissions WHERE id=? AND status='approved'",(pid,)).fetchone()
        if not row: return await m.answer('Approved pick not found.')
        profit = row['odds']-1 if result=='WIN' else (-1.0 if result=='LOSS' else 0.0)
        c.execute("UPDATE pick_submissions SET result=?,net_profit=?,settled_by=?,settled_at=? WHERE id=?",(result.lower(),profit,m.from_user.id,now(),pid))
        # Update the corresponding legacy pick row by member and unique pick description/order.
        if row['legacy_pick_id']:
            c.execute("UPDATE picks SET result=?,net_profit=?,stake=? WHERE id=?",(result.lower(),profit,0.0 if result=='VOID' else 1.0,row['legacy_pick_id']))
    await m.answer(f'Pick #{pid}: {result}. Net result: {profit:+.2f} units.')




# --- Automatic football result settlement (API-Football v3) -----------------
API_FOOTBALL_KEY = os.getenv('API_FOOTBALL_KEY', '').strip()
API_FOOTBALL_URL = os.getenv('API_FOOTBALL_URL', 'https://v3.football.api-sports.io').rstrip('/')

@router.message(Command('linkfixture'))
async def link_fixture(m: Message):
    if not admin(m.from_user.id): return
    parts=(m.text or '').split()
    if len(parts)!=3: return await m.answer('Usage: /linkfixture PICK_ID FIXTURE_ID')
    try: pid=int(parts[1]); fid=str(int(parts[2]))
    except ValueError: return await m.answer('Pick ID and fixture ID must be numbers.')
    with db() as c:
        row=c.execute("SELECT id,status,result FROM pick_submissions WHERE id=?",(pid,)).fetchone()
        if not row: return await m.answer('Pick not found.')
        if row['status']!='approved' or row['result']!='pending': return await m.answer('Only approved, unsettled picks can be linked.')
        c.execute('UPDATE pick_submissions SET fixture_id=? WHERE id=?',(fid,pid))
    await m.answer(f'Pick #{pid} linked to football fixture {fid}.')

@router.message(Command('setmarket'))
async def set_market_code(m: Message):
    if not admin(m.from_user.id): return
    parts=(m.text or '').split()
    allowed={'HOME','DRAW','AWAY','OVER','UNDER','BTTS_YES','BTTS_NO'}
    if len(parts) not in (3,4) or parts[2].upper() not in allowed:
        return await m.answer('Usage: /setmarket PICK_ID HOME|DRAW|AWAY|OVER|UNDER|BTTS_YES|BTTS_NO [LINE]\nFor OVER/UNDER, LINE is required, e.g. /setmarket 12 OVER 2.5')
    try:
        pid=int(parts[1]); code=parts[2].upper(); line=float(parts[3]) if len(parts)==4 else None
    except ValueError: return await m.answer('Invalid pick ID or line.')
    if code in ('OVER','UNDER') and line is None: return await m.answer('OVER/UNDER requires a line, e.g. 2.5.')
    if code not in ('OVER','UNDER') and line is not None: return await m.answer('A line is only used for OVER/UNDER.')
    with db() as c:
        cur=c.execute("UPDATE pick_submissions SET market_code=?,market_line=? WHERE id=? AND status='approved' AND result='pending'",(code,line,pid))
        if not cur.rowcount: return await m.answer('Approved, unsettled pick not found.')
    await m.answer(f'Pick #{pid} market set to {code}'+(f' {line:g}' if line is not None else '')+'.')

def _evaluate_market(code, line, home, away):
    total=home+away
    if code=='HOME': return 'win' if home>away else 'loss'
    if code=='DRAW': return 'win' if home==away else 'loss'
    if code=='AWAY': return 'win' if away>home else 'loss'
    if code=='OVER': return 'win' if total>line else ('loss' if total<line else 'void')
    if code=='UNDER': return 'win' if total<line else ('loss' if total>line else 'void')
    if code=='BTTS_YES': return 'win' if home>0 and away>0 else 'loss'
    if code=='BTTS_NO': return 'win' if home==0 or away==0 else 'loss'
    return None

async def sync_football_results(bot, notify=True):
    """Poll API-Football for explicitly linked fixtures and settle supported markets only."""
    if not API_FOOTBALL_KEY:
        return {'checked':0,'settled':0,'error':'API_FOOTBALL_KEY is not configured'}
    try:
        import aiohttp
    except ImportError:
        return {'checked':0,'settled':0,'error':'Install aiohttp'}
    with db() as c:
        rows=c.execute("""SELECT p.*,m.name,m.telegram_id FROM pick_submissions p JOIN members m ON m.id=p.member_id
          WHERE p.status='approved' AND p.result='pending' AND p.fixture_id IS NOT NULL
          AND p.market_code IS NOT NULL""").fetchall()
    settled=0; checked=0; errors=[]
    timeout=aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout,headers={'x-apisports-key':API_FOOTBALL_KEY}) as session:
        for row in rows:
            checked+=1
            try:
                async with session.get(f'{API_FOOTBALL_URL}/fixtures',params={'id':row['fixture_id']}) as resp:
                    if resp.status!=200:
                        errors.append(f"pick {row['id']}: provider HTTP {resp.status}"); continue
                    payload=await resp.json()
                fixtures=payload.get('response') or []
                if not fixtures: continue
                fx=fixtures[0]; status=(fx.get('fixture') or {}).get('status',{}).get('short')
                if status not in ('FT','AET','PEN'): continue
                goals=fx.get('goals') or {}; home=goals.get('home'); away=goals.get('away')
                if home is None or away is None: continue
                result=_evaluate_market(row['market_code'],row['market_line'],int(home),int(away))
                if not result: continue
                profit=(float(row['odds'])-1.0) if result=='win' else (-1.0 if result=='loss' else 0.0)
                with db() as c:
                    cur=c.execute("""UPDATE pick_submissions SET result=?,net_profit=?,settled_by=NULL,settled_at=?,provider_status=?,provider_checked_at=?
                      WHERE id=? AND result='pending' AND status='approved'""",(result,profit,now(),status,now(),row['id']))
                    if cur.rowcount and row['legacy_pick_id']:
                        c.execute("UPDATE picks SET result=?,net_profit=?,stake=? WHERE id=?",(result,profit,0.0 if result=='void' else 1.0,row['legacy_pick_id']))
                if cur.rowcount:
                    settled+=1
                    if notify:
                        try: await bot.send_message(row['telegram_id'],f"Automatic result for pick #{row['id']}: {result.upper()} ({home}-{away}). Profit: {profit:+.2f}u. Provider: API-Football.")
                        except Exception: pass
            except Exception as exc:
                logging.exception('Fixture sync failed for pick %s',row['id']); errors.append(f"pick {row['id']}: {type(exc).__name__}")
    return {'checked':checked,'settled':settled,'errors':errors[:5]}

@router.message(Command('syncresults'))
async def sync_results_command(m: Message):
    if not admin(m.from_user.id): return
    result=await sync_football_results(m.bot)
    if result.get('error'): return await m.answer(result['error'])
    await m.answer(f"Football results sync complete. Checked: {result['checked']}; newly settled: {result['settled']}." + (('\n'+ '\n'.join(result['errors'])) if result.get('errors') else ''))

async def results_polling_loop(bot):
    """Background polling every 5 minutes. API provider plan/rate limits still apply."""
    while True:
        try:
            result=await sync_football_results(bot,notify=True)
            if result.get('error'): logging.warning('Result polling: %s',result['error'])
        except Exception:
            logging.exception('Background results polling failed')
        await asyncio.sleep(300)


@router.message(Command('pickstats'))
async def pick_stats(m: Message):
    if not admin(m.from_user.id): return
    with db() as c:
        rows=c.execute("""SELECT m.name,COUNT(*) n,SUM(CASE WHEN p.result='win' THEN 1 ELSE 0 END) wins,
          SUM(CASE WHEN p.result='loss' THEN 1 ELSE 0 END) losses,
          SUM(CASE WHEN p.result='void' THEN 1 ELSE 0 END) voids,
          SUM(p.net_profit) profit,SUM(CASE WHEN p.result IN ('win','loss') THEN 1 ELSE 0 END) settled
          FROM pick_submissions p JOIN members m ON m.id=p.member_id
          WHERE p.status='approved' AND p.result!='pending' GROUP BY m.id ORDER BY profit DESC""").fetchall()
    if not rows: return await m.answer('No settled picks yet.')
    out=['<b>FLAT-STAKE PICK STATS</b>']
    for r in rows:
        roi=100*r['profit']/r['settled'] if r['settled'] else 0
        wr=100*r['wins']/(r['wins']+r['losses']) if (r['wins']+r['losses']) else 0
        out.append(f"{r['name']}: {r['n']} settled · W/L/V {r['wins']}/{r['losses']}/{r['voids']} · Win rate {wr:.1f}% · Profit {r['profit']:+.2f}u · ROI {roi:+.1f}%")
    await m.answer('\n'.join(out))
