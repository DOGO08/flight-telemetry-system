# Render'a Deploy Rehberi (Türkçe)

Bu rehber, projeyi **GitHub → Render** yoluyla internette canlı bir adreste yayınlamayı anlatır.
Ödev yönergesi, uygulamanın *canlı bir domain / hosting üzerinde çalışmasını* şart koşuyor.

> **Not:** Render'ın arayüzü ve ücretsiz plan koşulları zamanla değişebilir. Aşağıdaki adımlar projedeki
> `render.yaml` dosyasına göre yazıldı. Bir menü adı farklıysa Render'ın kendi dokümantasyonuna
> (https://render.com/docs) bakın.

## Başlamadan önce

- [ ] Ücretsiz bir **GitHub** hesabı
- [ ] Ücretsiz bir **Render** hesabı (https://render.com, "Sign up with GitHub" ile açabilirsiniz)
- [ ] Bilgisayarınızda **Git** kurulu (`git --version` ile kontrol edin)
- [ ] Proje klasörü açılmış durumda (zip'ten çıkarılmış)

## Adım 1 — Projeyi GitHub'a yükleyin

1. https://github.com/new adresinde yeni bir depo (repository) oluşturun. Örnek ad: `flight-telemetry-system`.
   **"Add a README" gibi seçenekleri işaretlemeyin**, depo boş olmalı. Private veya public olabilir.
2. Proje klasöründe bir terminal açın ve sırayla çalıştırın (`KULLANICI` yerine GitHub kullanıcı adınızı yazın):

```bash
git init -b main
git add .
git commit -m "Flight telemetry system"
```
```bash
git remote add origin https://github.com/KULLANICI/flight-telemetry-system.git
git push -u origin main
```

3. GitHub'da depoyu yenileyin; dosyaları görmelisiniz. `.env`, `db.sqlite3` ve `.venv` yüklenmemiş olmalı
   (`.gitignore` bunları dışarıda bırakır). **Parola veya gizli anahtar içeren hiçbir dosya yüklemeyin.**

## Adım 2 — Render'da Blueprint oluşturun

1. https://dashboard.render.com adresinde **New +** → **Blueprint** seçin.
2. GitHub hesabınızı Render'a bağlayın ve `flight-telemetry-system` deposunu seçin.
3. Render, depodaki `render.yaml` dosyasını okur ve şunları oluşturmayı önerir:
   - `flight-telemetry-db` adlı bir **PostgreSQL** veritabanı
   - `flight-telemetry` adlı bir **web servisi**
4. Sizden iki değer isteyecektir:

| Alan | Ne yazmalı |
|---|---|
| `DJANGO_SUPERUSER_EMAIL` | Kendi e-posta adresiniz (yönetici hesabı için) |
| `DJANGO_SUPERUSER_PASSWORD` | **Güçlü, size özel bir parola.** Bunu not edin, kimseyle paylaşmayın |

5. **Apply** (veya Deploy Blueprint) düğmesine basın.

Render şimdi sırayla bağımlılıkları kurar, statik dosyaları toplar, veritabanı tablolarını oluşturur,
yönetici hesabını açar ve demo verileri yükler. **İlk deploy birkaç dakika sürebilir** (5–10 dk).
Servis sayfasındaki **Logs** sekmesinden ilerlemeyi izleyebilirsiniz.

## Adım 3 — Siteyi açın ve doğrulayın

Deploy bitince servis sayfasının üstünde `https://flight-telemetry-XXXX.onrender.com` gibi bir adres çıkar.

Kontrol listesi:

- [ ] Adres açılıyor ve giriş sayfası görünüyor
- [ ] `demo` / `demo12345` ile giriş yapınca Dashboard'da grafikler ve 10 uçuş görünüyor
- [ ] Bir uçuşu açınca telemetri grafiği çiziliyor
- [ ] "Generate report" ile PDF rapor indiriliyor
- [ ] Kendi yönetici hesabınızla (`admin` ve belirlediğiniz parola) `/admin/` sayfasına girebiliyorsunuz
- [ ] Yeni bir kullanıcı kaydı (Register) çalışıyor
- [ ] Bir `.ulg` veya `.csv` dosyası yüklenebiliyor

## Adım 4 — Teslimden önce güvenlik

- `demo` kullanıcısının parolası (`demo12345`) README'de herkese açık yazıyor. Canlı sitede
  bu hesap normal bir kullanıcıdır (yönetim paneline erişemez), ama içindeki verileri herkes görebilir ve silebilir.
  Teslimden sonra bu hesabı silmeyi veya parolasını `/admin/` üzerinden değiştirmeyi düşünün.
- Yönetici parolanızı kimseyle paylaşmayın ve GitHub'a yazmayın.

## Sık karşılaşılan sorunlar

| Belirti | Olası neden / çözüm |
|---|---|
| Build hatası: `pip install` başarısız | **Logs**'taki hata satırını okuyun. Python sürümü `render.yaml`'daki `PYTHON_VERSION` (3.12.7) ile uyumlu olmalı |
| `DisallowedHost` hatası | `ALLOWED_HOSTS` değerini servis ortam değişkenlerinden kontrol edin: `.onrender.com` olmalı |
| Giriş yaparken "CSRF verification failed" | `CSRF_TRUSTED_ORIGINS` içine sitenizin tam adresini yazın, örn. `https://flight-telemetry-XXXX.onrender.com` |
| Sayfa çok yavaş açılıyor (ilk istek 30–60 sn) | Ücretsiz plan, bir süre kullanılmayan servisi uyutur. Sunumdan önce siteyi bir kez açıp ısıtın |
| Site stilsiz, çirkin görünüyor | Statik dosyalar toplanmamış. Logs'ta `collectstatic` adımını kontrol edin |
| Demo veri yok | Ortam değişkeni `SEED_DEMO` değerinin `1` olduğunu kontrol edip **Manual Deploy → Deploy latest commit** yapın |
| Admin ile giriş yapamıyorum | Build log'unda `createsuperuser` satırına bakın. Parolayı yanlış yazdıysanız ortam değişkenini düzeltip yeniden deploy edin; hesap zaten varsa parola değişmez, bu durumda parolayı Render üzerinden değil `/admin/` içinden değiştirin |
| PX4 `.ulg` yükleme hata veriyor / zaman aşımı | Ücretsiz planda kaynaklar kısıtlıdır. Büyük dosyalarda importer'daki "Max sample rate (Hz)" alanını düşürün (örn. 2) |

## Ücretsiz planın sınırlamaları (önemli)

- **Uyku modu:** Kullanılmayan servis uyur, ilk açılış yavaştır.
- **Veritabanı süresi:** Render'ın ücretsiz PostgreSQL veritabanları sınırlı bir süre sonra silinebiliyor
  (bilgim bu yönde, güncel süreyi Render'ın fiyatlandırma sayfasından kontrol edin). Dönem sonu teslimi için
  tarihleri takip edin ve gerekirse ücretli plana geçin veya veritabanını yeniden oluşturun.
- **Dosya sistemi geçicidir:** Üretilen PDF raporlar yeniden deploy'da silinebilir. Uygulama bu durumda
  PDF'i veritabanındaki özetten **otomatik olarak yeniden üretir**, yani veri kaybı olmaz.
- **Shell erişimi:** Ücretsiz planda genelde yoktur. Bu yüzden yönetici hesabı ve demo veri,
  yukarıdaki ortam değişkenleriyle deploy sırasında otomatik oluşturulur.

## Güncelleme yapmak

Kodda değişiklik yaptığınızda:

```bash
git add .
git commit -m "Açıklama"
git push
```

Render, `main` dalındaki yeni commit'i otomatik algılar ve yeniden deploy eder.

## Kendi alan adınızı bağlamak (isteğe bağlı)

`onrender.com` adresi çoğu zaman "canlı hosting" şartı için yeterlidir, ancak **hocanızdan veya asistandan teyit alın**.
Kendi alan adınız varsa servis sayfasında **Settings → Custom Domains** bölümünden ekleyin, DNS kayıtlarını Render'ın
verdiği şekilde ayarlayın, sonra `ALLOWED_HOSTS` ve `CSRF_TRUSTED_ORIGINS` değerlerine yeni alan adınızı ekleyin.

## Alternatifler

Render olmazsa aynı proje şu şekilde de yayınlanabilir: **Railway** (`Procfile` hazır), **Fly.io** veya
herhangi bir VPS üzerinde **Docker** (`Dockerfile` hazır). Hepsinde aynı ortam değişkenleri gerekir:
`SECRET_KEY`, `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `DATABASE_URL`.
