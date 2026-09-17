# Fennec AI DJ — yeniden başlangıç notları

Bu klasör, `~/Desktop/Fennec_HerŞey/denemeYeni/fennec_ai_dj_service` içindeki **en güncel çalışan sürümün** temiz kopyası (8 Eylül 2026).
GitHub'daki `AtakanKeser/FennecAI_DJ` deposu Nisan 2025'te kalmış; buradaki kopya ondan daha yeni
(`main.py` 238 satır / GitHub 154, `spotify_api.py` 291 / 174, `app.js` 336 / 248, ayrıca `local_ml/add_genres.py` ve `trying.py` yalnızca burada var).
`venv`, `node_modules`, `__pycache__`, `.cache` ve `.DS_Store` kopyalanmadı; `.env` dosyaları yerinde duruyor ve `.gitignore` ile korunuyor.

## Yapı

| Parça | Ne yapıyor | Port |
|---|---|---|
| `fennec_ai_dj/` (FastAPI) | Asıl beyin: Spotify OAuth, öneriler, geri bildirim, doğal dil komutları (`/login`, `/callback`, `/recommendations`, `/feedback`, `/command`) | 8000 |
| `frontend/` (statik HTML/JS) | Arayüz; tüm istekleri `http://localhost:8000` adresine atıyor, çalmayı Spotify Web Playback SDK ile tarayıcıda yapıyor | 5501 (VS Code Live Server) |
| `backend/` (Node/Express) | Eski Spotify OAuth + öneri denemesi. **Ön yüz bunu hiç çağırmıyor**, muhtemelen artık gereksiz | 3000 |
| `fennec_ai_dj/local_ml/` | KMeans modeli (`kmeans_model.pkl`, `scaler.pkl`) ve 50 MB'lık `cleaned_tracks.csv`; `hybrid_recommender.py`, `local_song_recommender.py` | — |
| `docs/reference/` | Mayıs 2025'teki arayüzün ekran görüntüleri (hatırlatma için) | — |

## Çalıştırma

```bash
# 1) Python servisi (proje kökünde)
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
pip install openai          # requirements.txt'de eksik, gpt_command_interpreter.py kullanıyor
uvicorn fennec_ai_dj.main:app --reload --port 8000

# 2) Ön yüz: VS Code'da frontend/index.html'i Live Server ile aç (port 5501, .vscode/settings.json ayarlı)
#    Spotify uygulamasında Redirect URI olarak .env'deki SPOTIFY_REDIRECT_URI kayıtlı olmalı.

# 3) (İsteğe bağlı, eski) Node backend
cd backend && npm install && npm start
```

`.env` (proje kökü): `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_REDIRECT_URI`, `OPENAI_API_KEY`, isteğe bağlı `OPENAI_MODEL` (varsayılan `gpt-4o-mini`).
`backend/.env`: `PORT`, `FASTAPI_URL`.

## Bilinen sorunlar / yeniden yaparken bakılacaklar

- **Güvenlik:** `backend/server.js` içinde Spotify client ID ve client secret düz metin olarak yazılı ve aynı dosya herkese açık GitHub deposunda da var. Yeni sürüme başlamadan Spotify Developer Dashboard'dan **client secret'ı yenile**; anahtarları yalnızca `.env`'den oku.
- `requirements.txt` içinde `openai` paketi yok; `gpt_command_interpreter.py` onu içe aktarıyor.
- `fennec_ai_dj/init.py` dosyasının adı büyük ihtimalle `__init__.py` olmalıydı; namespace paket sayesinde şu an çalışıyor ama düzeltmekte fayda var.
- `README.md` boş.
- `cleaned_tracks.csv` 50 MB; depoya push edeceksen Git LFS ya da ayrı bir veri klasörü düşün (`.gitignore`'a şimdilik ekli).
- `user_feedback.json` kişisel geri bildirim verisi içeriyor; sıfırdan başlamak istersen boş `{}` yapabilirsin.

## Eski materyaller

- Demo videoları (Mayıs 2025 ekran kayıtları, toplam ~1,3 GB) hâlâ `~/Desktop/Fennec_HerŞey/` içinde; `FennecDemo.MOV` en derli toplu olanı.
- Portfolyo sitesindeki 30 saniyelik klip: `~/Desktop/PortfolioWebsite/public/media/fennec-demo.mp4`.

## 2026-09-17: Spotify tarama betikleri kaldırıldı

`fennec_ai_dj/spotify_api.py`, `local_ml/add_genres.py` ve `local_ml/trying.py` depodan çıkarıldı (git geçmişinde duruyorlar). Üçü de Spotify Web API'sine geliştirici kimlik bilgileriyle bağlanıyordu; `add_genres.py` sanatçı türlerini toplu çekip `data/raw/add_genres_state.json` dosyasına yazan betikti. Spotify Geliştirici Koşulları (bölüm IV) bu içeriğin saklanmasını ve veritabanına dönüştürülmesini yasaklıyor ve kısıt sözleşme bittikten sonra da sürüyor. `spotify_api.py` gidince bu klasördeki eski prototip artık içe aktarılamıyor; zaten çalışmıyordu (Spotify uçları kapattı) ve eski geliştirici uygulaması panelden silinince hiç çalışmayacak.
