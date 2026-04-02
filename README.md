# SecureVision - Web giam sat camera an ninh bang Python

Ung dung nay cung cap:

- Dang ky, dang nhap va luu nguoi dung trong SQLite hoac PostgreSQL.
- Dashboard giam sat camera voi giao dien hien dai, responsive.
- Ket noi webcam/RTSP camera bang OpenCV.
- Log realtime qua WebSocket.
- Tu dong quay video khi phat hien `unknown`, va dung quay sau 5 giay neu `unknown` bien mat.
- Luu video vao `storage/recordings/`.
- Tich hop engine nhan dien tu project `D:\phcdcmr`:
  - `YOLOv8 face` de detect mat.
  - `FaceNet embeddings` de nhan dien known/unknown.
  - Tai su dung `D:\phcdcmr\embeddings_khai_sen` neu ton tai.

## 1. Cai dat

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Neu ban dung GPU/torch rieng, co the cai `torch` theo dung ban phu hop truoc, sau do moi `pip install -r requirements.txt`.

Neu may dang bi loi `py` launcher, co the tao moi truong ao bang duong dan Python cu the, vi du:

```powershell
C:\Users\Admin\AppData\Local\Programs\Python\Python310\python.exe -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## 2. Chay ung dung

```powershell
python -m uvicorn app.main:app --reload
```

Mo trinh duyet tai [http://127.0.0.1:8000](http://127.0.0.1:8000)

## 3. Cau hinh PostgreSQL

Project uu tien `DATABASE_URL`. Neu bien nay trong, app se tu dong build chuoi ket noi tu `POSTGRES_*`.

1. Tao file `.env` tu `.env.example`.
2. Dien thong tin PostgreSQL:

```env
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=securevision
POSTGRES_USER=securevision_user
POSTGRES_PASSWORD=your_password
POSTGRES_ADMIN_USER=postgres
POSTGRES_ADMIN_PASSWORD=your_admin_password
POSTGRES_ADMIN_DB=postgres
```

3. Khoi tao role + database:

```powershell
.\.venv\Scripts\python.exe scripts\init_postgres.py
```

4. Chay app:

```powershell
python -m uvicorn app.main:app --reload
```

Khi app khoi dong, `Base.metadata.create_all()` se tu tao bang. Sau do moi thao tac tren web nhu dang ky, them camera, upload face, log su kien va OTP reset deu duoc `commit` vao PostgreSQL.

## 4. Su dung

1. Dang ky tai khoan moi.
2. Dang nhap vao dashboard.
3. Them camera:
   - Webcam may tinh: nhap `0`
   - RTSP: nhap URL vd `rtsp://user:pass@192.168.1.10:554/stream1`
4. Upload anh nguoi quen trong khu vuc `Known faces` de web tao embeddings rieng.
5. Web se uu tien dung engine AI cua `D:\phcdcmr` neu tim thay model + dependency:
   - Model: `D:\phcdcmr\yolov8n-face-lindevs.pt`
   - Embeddings: `D:\phcdcmr\embeddings_khai_sen\*.npy`
6. Khi camera phat hien khuon mat la, he thong se:
   - Tao log realtime.
   - Bat dau quay video.
   - Neu khuon mat la bien mat qua 5 giay, he thong tu dong dung quay va luu file.

## 5. Thu muc du lieu

- `surveillance.db`: database SQLite fallback.
- `storage/faces/<ten_nguoi>/`: anh goc upload tu web.
- `storage/embeddings/<ten_nguoi>.npy`: embeddings web tao sau khi train.
- `storage/recordings/camera_<id>/`: video ghi lai.

## 6. Cau hinh

Xem file `.env.example`:

- `DATABASE_URL`: chuoi ket noi database day du. Neu co gia tri, app se uu tien dung bien nay.
- `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`: thong tin ket noi PostgreSQL.
- `POSTGRES_ADMIN_USER`, `POSTGRES_ADMIN_PASSWORD`, `POSTGRES_ADMIN_DB`: duoc script `scripts/init_postgres.py` dung de tao database va role.
- `APP_BASE_URL`: dia chi web de dung cho luong OTP/reset.
- `PASSWORD_RESET_EXPIRE_MINUTES`: thoi gian het han OTP reset mat khau.
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`: cau hinh gui OTP qua Gmail SMTP.
- `EXTERNAL_FACE_PROJECT_DIR`: thu muc project AI goc, mac dinh la `D:\phcdcmr`.
- `FACE_SIMILARITY_THRESHOLD`: nguong cosine similarity de xac dinh known/unknown.
- `DEEP_FACE_DETECTION_CONFIDENCE`: nguong detect mat cua YOLO.

## 7. Ghi chu

- Neu may chua co `torch`, `ultralytics`, `facenet-pytorch` hoac khong load duoc model ngoai, app se fallback ve recognition local thay vi dung pipeline cua `phcdcmr`.
- Neu chua co khuon mat da biet, he thong se xem moi khuon mat phat hien duoc la `unknown`.
- Khi deploy that, hay doi `APP_SECRET_KEY` va thong so SMTP trong file `.env`.
