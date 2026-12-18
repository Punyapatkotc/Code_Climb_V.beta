# Code Climb

เว็บแอปฝึกอ่านโค้ด Python แบบไต่เลเวล ง่าย → กลาง → ยาก (ผ่านเลเวลก่อนหน้าถึงจะปลดล็อกเลเวลถัดไป)

## ข้อมูลที่แอปเก็บ (ฐานข้อมูล Turso หรือ SQLite)
| ตาราง | เก็บอะไร |
|---|---|
| users | ชื่อผู้ใช้ + รหัสผ่านที่แฮชแล้ว |
| levels | ชื่อเลเวล, โจทย์, เฉลย |
| progress | เลเวลที่ผู้ใช้แต่ละคนผ่านแล้ว + จำนวนครั้งที่ลอง |

## ฐานข้อมูลถูกซ่อนอย่างไร
1. เบราว์เซอร์คุยได้แค่กับ API (`/api/...`) ไม่มีทางเข้าถึงไฟล์ฐานข้อมูลโดยตรง
2. เฉลยไม่เคยถูกส่งไปหน้าเว็บ ตรวจคำตอบที่ฝั่งเซิร์ฟเวอร์เท่านั้น
3. รหัสผ่านเก็บเป็นแฮช (`generate_password_hash`)
4. SQL ทุกคำสั่งใช้พารามิเตอร์ `?` กัน SQL injection
5. ลิงก์และ Token ของ Turso อยู่ใน `.env` เท่านั้น และ `.env` กับ `data.db` อยู่ใน `.gitignore` จึงไม่ถูกอัปขึ้น GitHub
6. โจทย์ของเลเวลที่ยังล็อกอยู่จะไม่ถูกส่งออกไป

## ตั้งค่า Turso (ฐานข้อมูลออนไลน์)
1. สมัครที่ app.turso.tech แล้วสร้างฐานข้อมูล
2. ติดตั้ง Turso CLI แล้วรัน `turso auth login`
3. ขอ **ลิงก์**: `turso db show <ชื่อฐานข้อมูล> --url`
4. ขอ **Token**: `turso db tokens create <ชื่อฐานข้อมูล>`
5. เปิดไฟล์ `.env` แล้วกรอกสองช่องนี้
```
TURSO_DATABASE_URL=libsql://ชื่อฐานข้อมูล-ชื่อองค์กร.turso.io
TURSO_AUTH_TOKEN=ค่า token ที่ได้
```
6. รัน `python app.py` ตอนเริ่มจะแสดงว่า "ฐานข้อมูล: Turso (...)" และสร้างตารางให้อัตโนมัติ

ถ้าเว้น `TURSO_DATABASE_URL` ว่าง แอปจะใช้ไฟล์ SQLite ในเครื่องแทน
ถ้า deploy (Vercel, Render ฯลฯ) ให้เพิ่มสองค่านี้ในหน้า Environment Variables ของบริการนั้นด้วย

## รัน
โปรเจกต์นี้จัดโครงสร้างไว้พร้อมแล้ว (`app.py`, `templates/index.html`, `.env`)
```
python -m venv .venv
.venv\Scripts\activate          # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py                    # เปิด http://127.0.0.1:5000
```
ไฟล์ `.env` มี SECRET_KEY สุ่มให้แล้ว เหลือแค่กรอก `TURSO_DATABASE_URL` และ `TURSO_AUTH_TOKEN`

## อัปขึ้น GitHub
สร้าง repo ว่างบน github.com ก่อน (ไม่ต้องติ๊กสร้าง README) แล้วรัน
```
git init
git add .
git commit -m "first commit"
git branch -M main
git remote add origin https://github.com/<ชื่อผู้ใช้>/code-climb.git
git push -u origin main
```

## เปิดให้คนอื่นใช้ (ขึ้นเว็บจริงบน Render)
เว็บนี้ใช้ Turso เก็บข้อมูล จึงขึ้นโฮสต์ที่ไม่มีดิสก์ถาวรได้โดยข้อมูลไม่หาย

1. อัปโปรเจกต์ขึ้น GitHub ตามหัวข้อด้านบน (ตรวจว่าไม่มีไฟล์ `.env` ใน repo)
2. สมัคร render.com ด้วยบัญชี GitHub แล้วกด **New > Web Service** เลือก repo นี้
3. ตั้งค่า
   - Language: `Python 3`
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app`
4. ในส่วน Environment Variables เพิ่ม 4 ค่า
   | ชื่อ | ค่า |
   |---|---|
   | `SECRET_KEY` | ข้อความสุ่มยาว ๆ สร้างด้วย `python -c "import secrets;print(secrets.token_hex(32))"` |
   | `TURSO_DATABASE_URL` | ลิงก์ฐานข้อมูล `libsql://...turso.io` |
   | `TURSO_AUTH_TOKEN` | Token ของฐานข้อมูล (ต้องเขียนได้ ห้ามใช้ `--read-only` เพราะแอปบันทึกผู้ใช้และความคืบหน้า) |
   | `COOKIE_SECURE` | `1` |
5. กด Create Web Service รอ build เสร็จ จะได้ลิงก์ `https://ชื่อ.onrender.com` ส่งให้คนอื่นเข้าได้เลย

หมายเหตุ: บริการฟรีของโฮสต์บางเจ้าจะพักเซิร์ฟเวอร์เมื่อไม่มีคนใช้ ทำให้ครั้งแรกที่เปิดอาจรอสักครู่ ตรวจเงื่อนไขล่าสุดในหน้าราคาของ Render
ถ้าเผลอเปิดเผย Token ให้ revoke แล้วสร้างใหม่ด้วย `turso db tokens create <ชื่อ>` แล้วอัปเดตค่าใน Render

## ต่อยอดเลเวลถัดไป
- เพิ่มโจทย์ในลิสต์ `LEVELS` ใน `app.py`
- เปลี่ยนเป็นโจทย์ "เขียนโค้ดเอง" แล้วรันในแซนด์บ็อกซ์
- ตารางคะแนน / ย้ายเป็น PostgreSQL
