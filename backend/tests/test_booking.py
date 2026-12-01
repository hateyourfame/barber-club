import os
from datetime import date, timedelta
os.environ['DATABASE_PATH'] = ':memory:' if False else '/tmp/barber-test-' + str(os.getpid()) + '.sqlite'
os.environ['ADMIN_EMAIL'] = 'admin@example.com'
os.environ['ADMIN_PASSWORD'] = 'test-password'
os.environ['JWT_SECRET'] = 'x' * 40
from fastapi.testclient import TestClient
from app.main import app

def test_booking_and_admin():
    with TestClient(app) as c:
        day=(date.today()+timedelta(days=1)).isoformat()
        base={'service_id':2,'barber_id':1,'day':day,'time':'10:00','name':'Иван','phone':'+7 999 123 45 67'}
        assert c.get('/api/catalog').status_code==200
        assert '10:00' in c.get('/api/slots',params={'service_id':2,'barber_id':1,'day':day}).json()
        assert c.post('/api/bookings',json=base).status_code==201
        assert c.post('/api/bookings',json=base).status_code==409
        assert c.post('/api/bookings',json={**base,'time':'11:00'}).status_code==409
        assert c.post('/api/bookings',json={**base,'time':'11:30'}).status_code==201
        assert c.get('/api/admin/bookings').status_code==401
        assert c.post('/api/admin/login',json={'email':'admin@example.com','password':'bad'}).status_code==401
        assert c.post('/api/admin/login',json={'email':'admin@example.com','password':'неверный пароль'}).status_code==401
        token=c.post('/api/admin/login',json={'email':'admin@example.com','password':'test-password'}).json()['token']
        headers={'Authorization':'Bearer '+token}
        rows=c.get('/api/admin/bookings',headers=headers).json(); assert len(rows)==2
        first=next(r for r in rows if r['time']=='10:00')
        assert c.patch('/api/admin/bookings/'+str(first['id']),headers=headers,json={'status':'cancelled'}).status_code==200
        assert c.post('/api/bookings',json=base).status_code==201
        assert c.patch('/api/admin/bookings/'+str(first['id']),headers=headers,json={'status':'confirmed'}).status_code==409
        assert c.post('/api/bookings',json={**base,'phone':'x'}).status_code==422
