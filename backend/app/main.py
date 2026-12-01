import os, sqlite3, hmac, re, asyncio
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from contextlib import asynccontextmanager
import httpx, jwt
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
DB = os.getenv("DATABASE_PATH", str(Path(__file__).resolve().parents[1] / "barber.db"))
SERVICES = [{"id":1,"name":"Мужская стрижка","price":2200,"duration":60},{"id":2,"name":"Стрижка + борода","price":3200,"duration":90},{"id":3,"name":"Моделирование бороды","price":1500,"duration":30},{"id":4,"name":"Стрижка машинкой","price":1400,"duration":30}]
BARBERS = [{"id":1,"name":"Александр","role":"Классические стрижки"},{"id":2,"name":"Михаил","role":"Стрижки и оформление бороды"},{"id":3,"name":"Даниил","role":"Современные формы"}]
SLOTS = [f"{h:02d}:{m:02d}" for h in range(10,20) for m in (0,30)]
def db():
    c=sqlite3.connect(DB, timeout=10); c.row_factory=sqlite3.Row; return c
def init():
    with db() as c: c.execute("CREATE TABLE IF NOT EXISTS bookings (id INTEGER PRIMARY KEY, service_id INTEGER NOT NULL, barber_id INTEGER NOT NULL, day TEXT NOT NULL, time TEXT NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new')")
@asynccontextmanager
async def lifespan(app):
    init(); yield
app=FastAPI(title="BARBER CLUB API", lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=["http://localhost:5173","http://127.0.0.1:5173"],allow_credentials=True,allow_methods=["*"],allow_headers=["*"])
class Booking(BaseModel):
    service_id:int; barber_id:int; day:date; time:str; name:str=Field(min_length=2,max_length=80); phone:str=Field(min_length=7,max_length=30)
class Login(BaseModel):
    email:str; password:str
class Status(BaseModel):
    status:str
def service(sid):
    return next((s for s in SERVICES if s['id']==sid),None)
def available(c, barber, day, slot, duration):
    start=int(slot[:2])*60+int(slot[3:]); end=start+duration
    if slot not in SLOTS or end>20*60: return False
    rows=c.execute("SELECT service_id,time FROM bookings WHERE barber_id=? AND day=? AND status != 'cancelled'",(barber,day)).fetchall()
    return all(end<=int(r['time'][:2])*60+int(r['time'][3:]) or start>=int(r['time'][:2])*60+int(r['time'][3:])+service(r['service_id'])['duration'] for r in rows)
def validate_choice(sid,bid,day):
    s=service(sid)
    if not s or bid not in [b['id'] for b in BARBERS]: raise HTTPException(422,'Выберите услугу и мастера')
    if day < date.today() or day > date.today()+timedelta(days=90): raise HTTPException(422,'Выберите дату в ближайшие 90 дней')
    return s
def auth(authorization):
    secret=os.getenv('JWT_SECRET','')
    if len(secret)<32: raise HTTPException(503,'Настройте JWT_SECRET в backend/.env')
    try:
        if not authorization or not authorization.startswith('Bearer '): raise ValueError()
        jwt.decode(authorization[7:],secret,algorithms=['HS256'])
    except Exception: raise HTTPException(401,'Требуется вход администратора')
@app.get('/api/catalog')
def catalog(): return {'services':SERVICES,'barbers':BARBERS}
@app.get('/api/slots')
def slots(service_id:int,barber_id:int,day:date):
    s=validate_choice(service_id,barber_id,day)
    with db() as c: return [t for t in SLOTS if available(c,barber_id,day.isoformat(),t,s['duration']) and (day>date.today() or t>datetime.now().strftime('%H:%M'))]
async def notify(b,s):
    token=os.getenv('TELEGRAM_BOT_TOKEN'); chat=os.getenv('TELEGRAM_CHAT_ID')
    if token and chat:
        try:
            async with httpx.AsyncClient(timeout=5) as client: await client.post(f'https://api.telegram.org/bot{token}/sendMessage',json={'chat_id':chat,'text':f"Новая запись: {s['name']}, {b.day} {b.time}\n{b.name}, {b.phone}"})
        except httpx.HTTPError: pass
@app.post('/api/bookings',status_code=201)
async def book(b:Booking):
    s=validate_choice(b.service_id,b.barber_id,b.day)
    if not re.fullmatch(r'[+0-9 ()-]{7,30}',b.phone) or len(re.sub(r'\D','',b.phone))<7 or not b.name.strip(): raise HTTPException(422,'Проверьте имя и телефон')
    if b.day==date.today() and b.time<=datetime.now().strftime('%H:%M'): raise HTTPException(422,'Выберите будущее время')
    c=db()
    try:
        c.execute('BEGIN IMMEDIATE')
        if not available(c,b.barber_id,b.day.isoformat(),b.time,s['duration']): raise HTTPException(409,'Это время уже занято')
        cur=c.execute('INSERT INTO bookings(service_id,barber_id,day,time,name,phone) VALUES(?,?,?,?,?,?)',(b.service_id,b.barber_id,b.day.isoformat(),b.time,b.name.strip(),b.phone)); c.commit(); ident=cur.lastrowid
    finally: c.close()
    await notify(b,s)
    return {'id':ident,'message':'Вы записаны'}
@app.post('/api/admin/login')
def login(data:Login):
    secret=os.getenv('JWT_SECRET',''); email=os.getenv('ADMIN_EMAIL',''); password=os.getenv('ADMIN_PASSWORD','')
    if len(secret)<32 or not email or not password or password=='change-me-please': raise HTTPException(503,'Задайте данные администратора в backend/.env')
    if not hmac.compare_digest(data.email.encode(),email.encode()) or not hmac.compare_digest(data.password.encode(),password.encode()): raise HTTPException(401,'Неверный email или пароль')
    return {'token':jwt.encode({'sub':email,'exp':datetime.now(timezone.utc)+timedelta(hours=8)},secret,algorithm='HS256')}
@app.get('/api/admin/bookings')
def bookings(authorization:str|None=Header(default=None)):
    auth(authorization)
    with db() as c: return [dict(r) for r in c.execute('SELECT * FROM bookings ORDER BY day DESC,time DESC')]
@app.patch('/api/admin/bookings/{booking_id}')
def update(booking_id:int, data:Status, authorization:str|None=Header(default=None)):
    auth(authorization)
    if data.status not in ('new','confirmed','cancelled','completed'): raise HTTPException(422,'Неизвестный статус')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT * FROM bookings WHERE id=?',(booking_id,)).fetchone()
        if not row: raise HTTPException(404,'Запись не найдена')
        if row['status']=='cancelled' and data.status!='cancelled' and not available(c,row['barber_id'],row['day'],row['time'],service(row['service_id'])['duration']): raise HTTPException(409,'Время уже занято')
        c.execute('UPDATE bookings SET status=? WHERE id=?',(data.status,booking_id))
    return {'ok':True}
