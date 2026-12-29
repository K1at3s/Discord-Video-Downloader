# Görevler

> **Not (29 Aralık 2026):** GitHub Actions iş akışları 28 Aralık'ta depodan kaldırıldı (#10).
> Aşağıda CI, CodeQL, dependency review ve Dependabot'tan söz eden maddeler geçmiş kaydıdır.
> Kontroller artık yerelde: `scripts/check.py` ve pre-push hook'u.

## Son tur (temizlik, hız, yeni özellikler) — 18 Aralık 2026

- [x] **Reddit gifv/imaj hostlarında yt-dlp atlaması** — `provider_skip()` artık
  `i.redd.it`, `preview.redd.it`, `external-preview.redd.it` ve doğrudan görsel
  uzantılarında yt-dlp'yi atlıyor; `v.redd.it` video yolu etkilenmiyor.
- [x] **HEAD/range probe erken eleme** — mevcut `direct_providers._stream()` ve
  `sizes._head_size()` zaten `Content-Length`/`Range` ile 404, özel ve boyut aşımını
  indirmeden eliyor; ek probe mükerrer istek olacağı için eklenmedi.
- [x] **Sunucu bazlı işlem günlüğü kanalı** — `!ayar log #kanal|kapat` ve `/ayar
  log_kanal:`; her indirme sonucu özet embed olarak kanala yazılır
  (`guild_settings.log_channel_id`).
- [x] **Ölü dosyalar temizlendi** — kökte takipli `phantom_threads_probe.py` ve
  `test_metrics.db` git'ten kaldırıldı; `CHANGELOG.md`'deki eski Docker satırı
  düzeltildi.
- [x] **Coverage eşiği %60 → %70** (`pyproject.toml`; ölçülen kapsam %74).
- [x] **Canlı duman testi** — `scripts/live_smoke.py` yeniden çalıştırıldı.
- [ ] **Spotify Music arama yedeği** — kurulu yt-dlp'de `ytmsearch:`/`ytsearchmusic:`
  öneği yok; sürüm değişmedikçe kapalı (önceki turlarla aynı gerekçe).
- [ ] **Yerel Cobalt güncellemesi** — `vendor/cobalt` çalışma ağacında özel Bun
  yamaları ve silinmiş `web/` dizini var; upstream'e güncelleme ayrı bir migrasyon
  işi olarak ertelendi (mevcut kurulum bozulmasın).
- [x] **Kalıcı iş kuyruğu / playlist / proaktif sıkıştırma** — sonradan eklendi
  (`job_queue.py`, `/playlist`, yükleme öncesi sıkıştırma). Kişisel `/stats` ihtiyacını
  `/info` karşılıyor.

## Sağlayıcı araştırması on üçüncü tur — 12 Aralık 2026

- [x] **weibovideo.com (Weibo, Douyin)** — `GET /api/parse.php?url=...` JSON döndürüyor (`data.video_url`/`formats`/`images`), anahtar/çerez/Turnstile yok. Weibo için doğrudan `f.video.weibocdn.com` MP4 (canlı 67 MB, 720p) ve Douyin için `aweme.snssdk.com` MP4 (canlı 6,28 MB) verdi. `direct` sonrası, Weibo'da gallery-dl/yt-dlp öncesi; Douyin'de snapdouyin öncesi rotaya eklendi. TikTok/X/FB/Reddit/Threads için aynı uç güvenilir sonuç vermediği için bağlanmadı.
- [x] **Diğer adaylar (bu tur)** — viddit.red Turnstile kapılı; redditsave.com=rapidsave ailesi (mevcut); threadsdownload.net/threadsdown.com basit uç yok; bskysave.com istemci tarafı; ripsave/redv/threadsmate/skyvid ölü.

## Sağlayıcı araştırması on ikinci tur — 12 Aralık 2026

- [x] **iiilab / weibo.iiilab.com (Weibo, Threads, çoklu platform) elendi** — `POST https://webapi.iiilab.com/api/web/extract` JSON `{url, site}`; `G-Timestamp` + `G-Footer = MD5(url+site+timestamp+KEY)` imzası (anahtar site JS'inde açık). Weibo için imzalı `su27.net` proxy MP4 (90,9 MB, `ftypisom`) döndü, ancak birkaç denemeden sonra `400 ShowSponsorAds` ("işlem çok sık, yarın tekrar gelin") günlük kotası tetiklendi. Girişsiz ama kota duvarlı; bot sağlayıcısı olamaz.
- [x] **Diğer Weibo/evrensel adaylar** — `weibomiaopai.com` API ücretli/kapalı (`video.justyy.workers.dev` 401), dlpanda yalnızca TikTok/Douyin, `xiazaitool.com`/`savevideo.me` Weibo desteklemiyor, 9xbuddy/savethevideo Weibo sonucuz. Yeni rota eklenmedi.

## Sağlayıcı araştırması on birinci tur — 12 Aralık 2026

- [x] **snapdouyin.com (Douyin)** — Laravel `_token` + `POST /download`; `data.downloads` içinden doğrudan douyinvod MP4. Ses atlanır, fotoğraf gönderileri galeri olarak iner. SSR sonrası, TikDownloader öncesi. Canlı doğrulandı (3,68 MB MP4); 429 hız sınırı yüzünden yalnızca yedek.
- [x] **Bluesky adayları elendi** — bskydownloader.com/blueskydl.com istemci tarafı sarmalayıcı (resmî `public.api.bsky.app` + tarayıcıda HLS birleştirme); yeni sağlayıcı değil. Diğer alan adları park edilmiş.
- [x] **Douyin/Threads diğer adayları** — douyindl.com PoW kapılı, douyinvideodownloader.com istemci tarafı, Threads adayları canlı video örneği olmadan doğrulanamıyor.

## Sağlayıcı araştırması onuncu tur — 12 Aralık 2026

- [x] **streamabledl.com (Streamable)** — `POST /api/streamable`, gövde düz JSON string (video kodu); yanıt `result.files` içinde imzalı `cdn-cf-*.streamable.com` MP4'leri. Tam boy `mp4` tercih edilir, `mp4-mobile` yalnızca yedek. Doğrudan resmî API sonrası, yt-dlp öncesi. Canlı doğrulandı (82,6 MB MP4, `ftypisom`).
- [x] **SnapAny (çok platformlu) elendi** — `api.snapany.com/v1/extract/post` HMAC-SHA256 imzası (`G-Footer` = HMAC(link+locale+timestamp), anahtar site JS'inde) ile anahtarsız çalışıyor ve Weibo/Douyin için medya döndürüyor; ancak birkaç istekten sonra `401 free_limit_exceeded` ("reached your free usage limit. Log in to get more"). Giriş duvarlı kotalı SaaS olduğu için bağlanmadı.
- [x] **Cobalt topluluk örnekleri** — `api.cobalt.tools` JWT istiyor (`error.api.auth.jwt.missing`), `cobalt.canine.tools` yalnızca statik ön yüz (POST 405), `cobalt.aeong.one` Cloudflare 520. Kendi barındırılan kurulum kararı değişmedi.
- [x] **Spotify Music arama yedeği kapandı** — CLI'de de `ytsearchmusic:`/`ytmsearch:` önekleri yok (`Unsupported url scheme`); `music.youtube.com/search` sayfası giriş döndürüyor ama süreler `None`. Düz `ytsearch` süre veriyor ve zaten kullanılıyor; görev sürüm değişene kadar kapalı.

## Sağlayıcı araştırması dokuzuncu tur — 12 Aralık 2026

- [x] **Yeni rota eklenmedi — doygunluk doğrulandı** — alan adı yoklaması, ctweb ürün listesi ve GitHub taraması aynı sonuca vardı: bakımlı, anahtarsız, barındırılan yeni hizmet kalmadı.
- [x] **Spotify alan adları elendi** — spotify-downloader.com/spotifydownloader.com bozuk sertifika + yönlendirme sayfası.
- [x] **Diğer adaylar elendi** — ssyoutube.com (obfuscate akış, açık uç yok), easydown.org (ücretli API), fdown.isuru.eu.org (fdown ailesi, kapsama yeterli).
- [ ] **Spotify Music arama yedeği** — yt-dlp sürümünde Music önekleri yok; sürüm değişmedikçe ertelendi. Bunun dışında açık görev kalmadı.

## Sağlayıcı araştırması sekizinci tur — 12 Aralık 2026

- [x] **Yeni rota eklenmedi** — kalan ince platformlar ve ertelenmiş görevler yeniden yoklandı; adaylar tükendi.
- [x] **snapweibo.com elendi** — weibodownloader.com ile aynı SaaS; `/api/videos/parse` ilk kullanımda çalıştı, ikincisinde 429 kota (`freeQuotaExhaustedSignin`). Bot sağlayıcısı olamayacağı için bağlanmadı.
- [x] **ctweb.in incelendi** — yalnızca betik satışı; Weibo/Streamable için yeni frontend yok.
- [x] **Streamable adayları elendi** — alan adları DNS'siz; doğrudan yol resmî API kullanıyor.
- [ ] **Spotify Music arama yedeği** — kurulu yt-dlp'de `ytmsearch:`/`ytsearchmusic:` önekleri yok (`NoSupportingHandlers` ile doğrulandı); düz `ytsearch` çalışıyor. Sürüm değişmedikçe ertelendi.

## Sağlayıcı araştırması yedinci tur — 12 Aralık 2026

- [x] **ctweb (Threads)** — `threads-video-downloader.com` ana sayfasındaki `key_h`/`api_` alanları + `postUrl` ile `api.ctweb.in` ucuna POST; doğrudan CDN bağlantıları uzantıya göre sınıflandırılır. Threadster sonrası. Fotoğraf canlı doğrulandı (632 KB JPEG); video ayrımı birim testleriyle doğrulandı, canlı video örneği bulunamadı.
- [x] **Ölü/koşullu adaylar elendi** — threadsdownloader.com (bırakılmış), threadsdownloader.app (`error_video`, doğrulanamadı), weibodownloader.com (giriş istiyor), ytmp3.mobi (init ucu 404), fdownloader.net (Turnstile), streamabledownloader.com (Cloudflare), weibo alan adları (DNS yok). Ayrıntılar `PROVIDERS.md` yedinci tur bölümünde.
- [ ] **Spotify Music arama yedeği** — `ytmsearch:` öneki kurulu yt-dlp'de yok; Music URL sonuçlarında süre eksik. Daha iyi bir eşleştirme tasarımı gerek; ertelendi.

## Sağlayıcı araştırması altıncı tur — 12 Aralık 2026

- [x] **TikDownloader + Savetik (Douyin)** — beşinci tur rotaları Douyin'de de `ok` dönüyor; snapcdn JWT'leri `zjcdn.com` adresine çözülüp filigransız MP4 iniyor. SSR sonrası, yt-dlp öncesi. Canlı doğrulandı (6,3 MB MP4). SSSTik'in Douyin ucu boş döndüğü için kullanılmadı.
- [x] **GetVid (Facebook)** — `_token` + `/downloader` formu; HD `btn-download` bağlantısı fbcdn MP4. SnapSave sonrası. Canlı doğrulandı (4,8 MB MP4).
- [x] **redditdownloader (Reddit)** — `csrf_token` formu; sonuçtaki acxcdn akışı birleştirilmiş MP4 veriyor (asıl adres HLS olduğu için unwrap edilmez), fotoğraflar redd.it adresine çözülür. RapidSave sonrası; 60 sn istek / 120 sn toplam zaman aşımı. Canlı doğrulandı (13,0 MB MP4).
- [x] **Ölü adaylar elendi** — fdown.net (403 + captcha token), fbdown.net/fdown.id (DNS yok), bağımsız Threads hizmeti bulunamadı. Ayrıntılar `PROVIDERS.md` altıncı tur bölümünde.
- [ ] **Spotify Music arama yedeği** — `ytmsearch:` öneki kurulu yt-dlp'de yok; Music URL sonuçlarında süre eksik. Daha iyi bir eşleştirme tasarımı gerek; ertelendi.

## Sağlayıcı araştırması beşinci tur — 12 Aralık 2026

- [x] **TweeLoad (X)** — oturum çerezli `/en/download` akışı; acxcdn vekil JWT'si çözülüp doğrudan twimg adresinden indirilir. Video + fotoğraf + karusel. SaveTWT sonrası. Canlı doğrulandı (293 KB MP4; 7/7 JPEG karusel).
- [x] **TikDownloader (TikTok)** — Cloudflare nedeniyle `curl_cffi` Chrome taklidiyle ajaxSearch; HD düğmesi seçilip snapcdn JWT'si TikTok CDN adresine çözülür. SnapTik sonrası. Canlı doğrulandı (12,0 MB HD MP4).
- [x] **Savetik (TikTok)** — aynı arka uç, `k_exp`/`k_token` çiftli varyant; aynı düğme seçimi ve JWT çözme. TikDownloader sonrası. Canlı doğrulandı (12,0 MB HD MP4).
- [x] **Ölü adaylar elendi** — SnapInsta (Turnstile + geçersiz token), SoundLoaders (Spotimate kopyası), ytmp3/ytmp3gg (Convert1s kopyası). Ayrıntılar `PROVIDERS.md` beşinci tur bölümünde.
- [ ] **Spotify Music arama yedeği** — `ytmsearch:` öneki kurulu yt-dlp'de yok; Music URL sonuçlarında süre eksik. Daha iyi bir eşleştirme tasarımı gerek; ertelendi.

## Sağlayıcı araştırması dördüncü tur — 12 Aralık 2026

- [x] **SaveTWT (X)** — ikinci turda elenmişti; doğru token akışıyla çalışıyor. `_token` + `/download`, sonuç sayfasından Best kalite `dl.savetwt.com` bağlantısı; fotoğraflar 422 verdiği için video-only. TVD sonrası. Canlı doğrulandı (293 KB MP4).
- [x] **SnapSave (Facebook)** — Dean Edwards paket çözücü (JS çalıştırmadan) ile 720p sesli rapidcdn bağlantısı. Üçüncü turda zaman aşımı diye elenmişti. GenDownload sonrası. Canlı doğrulandı (12,5 MB MP4).
- [x] **SnapSave (Instagram)** — aynı çözücüyle yalın `action.php` ucu; JWT yükünden tür sınıflandırması, karusel desteği, reel'de video-only filtre. FastDL sonrası. Canlı doğrulandı (6 fotoğraf).
- [x] **Ölü adaylar elendi** — Savetik/TikDownloader (Cloudflare/tarayıcı taklidi şart), Douyin `iteminfo` (şifreli yanıt), Spotisaver/Spotmate (çok adımlı imzalı akış; Spotmate bölümde `error_url`). Ayrıntılar `PROVIDERS.md` dördüncü tur bölümünde.
- [ ] **Spotify Music arama yedeği** — `ytmsearch:` öneki kurulu yt-dlp'de yok; Music URL sonuçlarında süre eksik. Daha iyi bir eşleştirme tasarımı gerek; ertelendi.

## Sağlayıcı araştırması üçüncü tur — 11 Aralık 2026

- [x] **SnapTik (TikTok)** — AES challenge + JS semantikli cevap, `X-Verify` başlığı; doğrudan rapidcdn bağlantısı, SSSTik sonrası. Canlı doğrulandı (3,9 MB MP4). HD vekili 403 verdiği için son çare alanı olarak duruyor.
- [x] **Weibo direct yolu** — ziyaretçi çerez akışı (`genvisitor2`/`visitor`) ile `statuses/show`; karışık medya, fotoğraf ve playback_list varyantları, küçük limitte 720p tercihi, Referer'lı CDN. Artık ilk rota. Canlı doğrulandı (gerçek video eksiksiz indi).
- [x] **cryptography bağımlılığı** — SnapTik AES çözümü için `requirements.txt`'e eklendi.
- [x] **Ölü adaylar elendi** — Savetik (Puppeteer), SnapInsta/FDown (Cloudflare), MusicalDown (medya bağlantısı yok), Spotimate (bölümde `error_url`), Reddit alternatif hostları (curl_cffi ile de 403). Ayrıntılar `PROVIDERS.md` üçüncü tur bölümünde.
- [ ] **Spotify Music arama yedeği** — `ytmsearch:` öneki kurulu yt-dlp'de yok; Music URL sonuçlarında süre eksik. Daha iyi bir eşleştirme tasarımı gerek; ertelendi.

## Sağlayıcı araştırması ikinci tur — 11 Aralık 2026

- [x] **SSSTik (TikTok)** — filigransız tikcdn bağlantısı; TikWM sonrası ikinci rota. Canlı doğrulandı.
- [x] **FastDL (Instagram)** — snapcdn vekiliyle karusel/reel; InDown sonrası. Canlı doğrulandı (6 fotoğraf).
- [x] **Threadster (Threads)** — JWT içindeki orijinal CDN adresi çözülüp doğrudan indirilir; threadsdl sonrası. Canlı doğrulandı.
- [x] **TVD (X)** — CSRF'li form akışı, en iyi kalite MP4; doğrudan X yolu sonrası. Canlı doğrulandı.
- [x] **Douyin SSR doğrudan yolu** — ttwid çerezli paylaşım sayfası `_ROUTER_DATA` ayrıştırması; `/note/` görsel gönderileri ve filigransız `play` adresi destekleniyor. Canlı doğrulandı.
- [x] **Convert1s (YouTube/Spotify)** — iş + durum yoklama akışı; yalnızca başlangıç yanıtındaki `domain` ana makinesi kabul edilir. GenDownload sonrası, yt-dlp öncesi. Canlı doğrulandı (MP3 + 720p).
- [x] **Ölü adaylar elendi** — TikTokIO (301), SaveTWT (422), TweeLoad (bağlantı yok), TikDownloader (Cloudflare), SpotiDown (podcast + reCAPTCHA), Weibo ajax (ok:-100), Reddit alternatif hostları (403), SnapSave FB (paketli JS). Ayrıntılar `PROVIDERS.md` ikinci tur bölümünde.
- [ ] **Spotify `ytmsearch:` yedek motoru** — üçüncü turda yoklandı: önek kurulu yt-dlp'de yok, Music URL düz sonuçları süre içermiyor. Uygun tasarım bulunursa yeniden açılacak.

## Sağlayıcı araştırması güncellemesi — 11 Aralık 2026

- [x] **Tüm platformlar tarandı** — güncel rota envanteri, destek listeleri (gallery-dl/yt-dlp/Cobalt upstream) ve canlı uç yoklamaları `PROVIDERS.md` "Aralık 2026 güncellemesi" bölümünde.
- [x] **yt-dlp EJS varsayılan oldu** — `yt-dlp[default]` (EJS çözümleyici paketi dahil) + Deno çalışma zamanı; `doctor.ps1` Deno'yu denetliyor. Cookie'siz YouTube çıkarımı canlı doğrulandı.
- [x] **Cobalt topluluk örnekleri değerlendirildi** — API'lar JWT/Turnstile kapılı; self-hosted politika sürüyor. Yerel örnek 11.7.1 (yamalı), güncelleme ayrı operasyon işi.
- [~] **Douyin ağır adayları kurulmadı** — Evil0ctal Docker API (ağır) ve f2 (çerezli) aday olarak kayıtlı; TikWM Douyin ucu yok (404). İkinci turda çerezsiz SSR doğrudan yolu bağlandı (yukarı bakınız).
- [x] **Bluesky yedekleri doğrulandı** — yt-dlp/gallery-dl canlı çalışıyor; resmî API ana yol kaldığı için bağlanmadı.

## Hızlandırma — 17 Kasım 2026

Aşağıdaki maddeler tamamlandı; her biri testlerle doğrulandı
(`python -m unittest discover -s tests -q`).

- [x] **Windows Defender istisnaları** — `scripts/defender-exclusions.ps1`
  proje, `data`, `.venv`, `vendor` klasörlerini ve python/ffmpeg/ffprobe/bun
  süreçlerini muaf tutuyor. Geçici indirmeler artık `data/tmp` altında; 24 saatten
  eski klasörler açılışta siliniyor.
- [x] **Paylaşılan `httpx.AsyncClient`** — `media_bot/http.py`; aynı timeout/header/
  cookie/transport imzası için bağlantı havuzu yeniden kullanılıyor, bot kapanışında
  `close_shared_clients()` çağrılıyor. 19 istek başına client oluşturma kaldırıldı.
- [x] **Ölçülen hıza göre sağlayıcı sıralaması** — `ProviderMetrics.p95_ms` ve
  `successful_latencies`; `provider_memory.ranked()` son 24 saatte ≥4 başarılı
  denemesi olan sağlayıcıları p95'e göre öne alıyor, veri yoksa sabit sıra korunuyor.
- [x] **Uyarlanabilir hedge** — `hedge_seconds()` boşsa tercih edilen sağlayıcının
  p95'inin ~1.2 katını 3–20 sn aralığına sıkıştırıyor; `PROVIDER_HEDGE_SECONDS`
  verilirse sabit değer kullanılıyor.
- [x] **Story/highlight ilk deneme zaman aşımı** — 90 sn → 18 sn
  (`STORY_FIRST_TIMEOUT`); ardından normal yarışa düşüyor.
- [x] **Mesajdaki linkleri paralel işleme** — tek mesajda birden çok link varsa
  ikisi aynı anda indiriliyor, hazır olan hemen yükleniyor. Tek linkte davranış
  aynı; durum mesajı yarışını önlemek için paralel modda statik metin kullanılıyor.
- [x] **yt-dlp bayrakları** — `--concurrent-fragments 4`, `--no-part`,
  `--retries 3`, `--fragment-retries 3` (genel indirici ve YouTube). YouTube video
  seçiminde 1080 → 720 → 480 → 360 kalite merdiveni eklendi; yalnızca boyut/format
  kaynaklı başarısızlıkta bir alt kalite deneniyor.
- [x] **413 otomatik kalite düşürme** — Discord yüklemeyi reddederse video 480p ve
  daha düşük bit hızıyla yeniden kodlanıp bir kez tekrar gönderiliyor
  (`fit_video(force=True)`).
- [x] **Teslim önbelleği süresi** — `MEDIA_CACHE_TTL_MINUTES` varsayılanı 20 → 360
  dakika (en fazla 7 gün). Aynı gönderi tekrar istendiğinde indirme atlanıyor.
- [x] **SQLite WAL** — `media_bot/sqlite_util.open_db()` tüm store'larda
  `journal_mode=WAL`, `busy_timeout=5000`, `synchronous=NORMAL` uyguluyor.
- [x] **Linux/uvloop (opsiyonel)** — `requirements.txt` içine Windows dışı için
  `uvloop` eklendi; `main()` mevcutsa politikayı kuruyor.
- [x] **İndirme/yükleme örtüşmesi** - çok linkli mesajlarda tamamlandı. Tek linkte çok dosyalı galeriler için `download_media` dosya-bazlı akış (`on_file`) ve tek-kazanan garanti modeliyle kazanan sağlayıcının hazır dosyalarını indirme sürerken gönderir; tek dosyalı videolarda örtüşme sınırlı kalabilir.

## Ölçüm kontrol listesi

- `!metrics 24s` → platform/sağlayıcı p50–p95 ve kazanan sayıları.
- `!stats 24s` → ortalama işlem süresi, dosya boyutu.
- Aynı üç link (Instagram reel, YouTube 720p, X video) için uçtan uca süre:
  ilk istek + 30 dk sonraki tekrar (önbellek etkisi).
- Değişiklik başına ayrı commit; testler: `python -m unittest discover -s tests -q`.

## Operasyon paketi — 17 Kasım 2026

- [x] **Dönen günlük dosyası** — `LOG_FILE` (varsayılan `data/bot.log`), `LOG_LEVEL`;
  10 MB × 7 dosya. Boş/`0` değeri yalnızca konsolu bırakır.
- [x] **Sağlık uç noktası** — `media_bot/health.py`, stdlib `http.server`;
  `HEALTH_HOST`/`HEALTH_PORT` (varsayılan kapalı). `/healthz` durum, uptime,
  sunucu sayısı, gecikme, açık devre kesiciler, Cobalt, bakım ve çerez özeti döner.
- [x] **Günlük SQLite yedeği** — `media_bot/backup.py`,
  `sqlite3.Connection.backup` ile `data/backups/<tarih>/`; `BACKUP_KEEP`
  (varsayılan 7) eski klasör silinir. `BACKUP_ENABLED=0` kapatır.
- [x] **Çerez izleme** — `cookie_report`/`cookie_warning`; süresi dolmuş, 3 gün
  içinde dolacak veya Netscape olmayan dosya için sahibine DM + günlük uyarısı.
- [x] **Otomatik başlatma** — `scripts/install-autostart.ps1` oturum açılışında
  `run-bot-loop.ps1` görevini kurar; mutex ikinci kopyayı engeller, çökmede
  5–60 sn artan beklemeyle yeniden dener, `data/autostart.log` tutar.
- [x] **Testler** — `tests/test_ops.py` (15 test): yedek/geri yükleme, saklama
  sınırı, çerez raporu, devre kesici anlık görüntüsü, `/healthz` ve bot payload'ı.

## Discord UX paketi — tamamlandı

- [x] **Sunucu ayarları** — `media_bot/guild_settings.py`: `auto_thread` ve `youtube_quality` (`sor`/`mp3`/`360`/`720`/`1080`) per-sunucu SQLite'da; `!ayar` prefix komutu ve `/ayar` slash komutu, `manage_guild`/sahip ile sınırlı.
- [x] **Otomatik thread** — `media_bot/bot.py`: `ThreadMessage` dönüştürücü, mesajı thread içinde yanıtlar; `guild_settings.auto_thread` ile açılır/kapanır.
- [x] **Varsayılan YouTube kalitesi** — `youtube_view.deliver_youtube` yeniden kullanılabilir teslimat yolu; `sor` olduğunda düğme penceresi gösterilir, diğer seçeneklerde direkt indirilir.
- [x] **Testler** — `tests/test_guild_settings.py` (15 test): ayar kalıcılığı, yetki kontrolü, thread oluşturma, varsayılan kalite yönlendirmesi.

## CI + benchmark paketi — tamamlandı

- [x] **GitHub Actions CI** *(28 Aralık 2026'da kaldırıldı.)* — `.github/workflows/ci.yml`: `push`/`pull_request`'te `ruff check` + tam test paketi (`windows-latest`, `ubuntu-latest`, Python 3.12).
- [x] **Ruff yapılandırması** — `pyproject.toml`: `E` (pycodestyle hataları) ve `F` (pyflakes) kural kümesi; `E501` hariç, `vendor`/`data`/`.venv` hariç.
- [x] **Benchmark aracı** — `scripts/benchmark.py`: `links.txt` dosyasındaki bağlantıları `download_media` ile ölçer, sağlayıcı/platform bazlı p50/p95 raporu üretir (`rapor.json`). Discord'a bağlanma gerekmez.
- [x] **Testler** — her push öncesinde `scripts/check.py` ile yerelde çalışır.

## Sağlayıcı dayanıklılığı — tamamlandı

- [x] **YouTube bot-check algılama** — `download.py` içinde "Sign in to confirm you're not a bot" vb. hatalar tespit edilince kullanıcıya güncel `COOKIE_FILE` (Netscape, oturum açık) kullanması öneriliyor; metriklerde `bot_check` sonucu kaydediliyor.
- [x] **`!metrics` devre kesici durumu** — açık devreler ve kalan soğuma süreleri metrik özetine ekleniyor (`BREAKERS.snapshot()`).
- [~] **Merkezi kota koordinasyonu** — highlight'lar için mevcut bucket/kullanıcı kotası korunuyor; ek global koordinasyon şimdilik gerekmiyor.

## Yüksek etki / kullanılabilirlik iyileştirmeleri

- [x] **Canlı indirme/gönderim ilerlemesi** — genel medya akışında indirme sırasında `⏳ İndiriliyor… N dosya hazır/hazırlanıyor`, gönderim sırasında `📤 X/Y grup gönderiliyor…` ve bitişte `✅ N dosya gönderildi` durumları gösteriliyor; Bluesky çoklu batch gönderiminde de grup ilerlemesi var.
- [x] **İndirme öncesi YouTube kalite tahmini** — `youtube.suggest_choice()` yükleme limitine göre istenen kaliteyi önceden sınırlar (örn. küçük limitte 1080p→720p/360p), gereksiz indirme ve 413 denemelerini azaltır.
- [x] **İndirme→yükleme akışını tam birleştirme** — `download_media` dosya-bazlı akış (`on_file` callback) ve tek-kazanan garanti modeliyle yeniden tasarlandı: yarışan sağlayıcılarda ilk kararlı medyayı üreten deneme kazanan ilan edilip diğer denemeler iptal edilir; kazananın yeni hazır dosyaları indirme sürerken Discord’a gönderilir. Genel bot akışı bu akışı kullanıyor; metrik/önbellek/breaker/kota/temizlik davranışı korunuyor. Tek dosyalı videolarda örtüşme sınırlı olabilir, çok dosyalı galerilerde asıl UX kazanımı sağlanır.

## Yüksek/orta etki paketi — 19 Kasım 2026

- [x] **X/Reddit kart önbelleği** — `media_bot/card_cache.py`; `CARD_CACHE_TTL_MINUTES`
  (varsayılan 30) ve `CARD_CACHE_MAX_MB` (varsayılan 256). `/cache` ve `/cachetemizle`
  kart istatistiklerini de gösterir/temizler.
- [x] **Kullanıcı kotası** — `media_bot/user_quota.py`; `USER_HOURLY_LIMIT` (30) ve
  `USER_DAILY_LIMIT` (200), `0` ilgili pencereyi kapatır. +18 kotası ayrı kalır,
  bot sahibi muaftır; kota dolduğunda kalan süre yerelleştirilmiş mesajla bildirilir.
- [x] **URL/SSRF güvenliği** — `media_bot/safety.py`; şema, kimlik bilgisi, port,
  localhost/özel IP ve DNS cevapları kontrol edilir. Bağlantı ayrıştırma ve önizleme/
  altyazı istekleri bu kontrolden geçer.
- [x] **Hata UX** — `media_bot/errors.py`; sağlayıcı hataları özel/giriş, bot doğrulaması,
  hız sınırı, zaman aşımı, boyut, bulunamadı ve desteklenmeyen olarak sınıflanır;
  kullanıcıya ham hata yerine kısa TR/EN mesaj ve tekrar dene düğmesi gösterilir.
- [x] **i18n (TR/EN)** — `media_bot/i18n.py`; sunucu bazlı `dil` ayarı (`tr`/`en`/`auto`,
  varsayılan `tr`), durum/kota/hata/ayar metinleri ve `/ayar dil:` seçeneği.
- [x] **X/Reddit ilerleme + boyut tahmini** — `media_bot/progress.py` ve
  `media_bot/sizes.py`; `Content-Length`/`Content-Range` üzerinden yaklaşık toplam
  boyut, indirilen dosya sayısı ve grup yükleme durumu canlı gösterilir.
- [x] **Uzun işler için iptal** — `media_bot/cancel_view.py`; durum mesajındaki
  `İptal` düğmesi yalnızca bağlantıyı paylaşan kullanıcı ve bot sahibi tarafından
  kullanılabilir; görev iptal edilir ve mesaj güncellenir.
- [x] **Test/CI genişletmesi** — kart önbelleği, kullanıcı kotası, SSRF kontrolleri,
  hata sınıflandırma, ilerleme biçimlendirme ve dil ayarları için testler eklendi;
  `ruff check` ve tüm test paketi push öncesinde yerelde çalışır.

## Hızlı kazanımlar — 19 Kasım 2026

- [x] **Yerelleştirilmiş yardım** — `!yardim` / `!help` artık sunucunun dil ayarına
  göre `i18n.help_text()` kullanıyor; sabit `HELP_TEXT` kaldırıldı.
- [x] **Güvenlik CI'ı** *(28 Aralık 2026'da kaldırıldı.)* — `.github/workflows/ci.yml` içinde ayrı `security` işi
  `pip-audit -r requirements.txt` çalıştırıyor. `Pillow>=13,<14` güncellendi,
  kullanılmayan `discord.py[voice]`/PyNaCl bağımlılığı kaldırıldı.
- [x] **Dependabot** — `.github/dependabot.yml` pip ve GitHub Actions güncellemelerini
  haftalık, gruplanmış PR'larla takip ediyor.
- [x] **Pre-commit** — `.pre-commit-config.yaml`; YAML/TOML doğrulaması, büyük dosya
  kontrolü, boşluk düzeltmesi ve `ruff --fix`.
- [x] **`/metrics` zenginleştirmesi** — kart önbelleği kayıt/dosya/boyut/isabet oranı
  ve bu saat/gün toplam kota doluluğu özete eklendi (`UserQuota.summary()`).

## Operasyon görünürlüğü — 19 Kasım 2026

- [x] **Kurulum doktoru** — `scripts/doctor.ps1`; Python sürümü, temel paketler,
  `ffmpeg`/`ffprobe`, `.env`/token, `data/` yazma izni, disk alanı, çerez süresi,
  Cobalt ve açıksa `/healthz` durumunu denetler; kritik sorunda `1` ile çıkar.
- [x] **Zengin `/healthz`** — iş kuyruğu (çalışan/bekleyen/kapasite), boş disk ve
  eşik, son yedek yaşı; `JobSlots.snapshot()` ile canlı sayaçlar.
- [x] **Disk koruması** — `media_bot/disk.py`; `MIN_FREE_DISK_MB` (varsayılan 512)
  altında yeni indirmeler yerelleştirilmiş hata ile reddedilir, sahibe 12 saatte bir
  DM gider. `/metrics` boş disk ve kuyruk satırlarını gösterir.
- [x] **Temiz kapanış** — `close()` sağlık/yedek döngülerini ve arka plan
  görevlerini iptal edip bekler; yarım kalan görevler sessizce bırakılmaz.

## UX/i18n ve kod sağlığı — 19 Kasım 2026

- [x] **Yerelleştirilmiş slash komutları** — `BotTranslator` ile komut adları ve
  açıklamaları EN istemcilerde çevriliyor (`/help`, `/settings`, `/errors`,
  `/maintenance`, `/clear-cache`, `/log-delete`, `/log-clear`); parametre ve
  seçenek açıklamaları da çevrildi.
- [x] **Eksik slash komutları** — `/platform`, `/logsil` ve `/logtemizle` eklendi;
  onay adımı `onay: True` seçeneğiyle slash akışına uyarlandı.
- [x] **i18n kapsam testi** — her anahtarın TR/EN karşılığı ve yer tutucu eşliği
  `tests/test_i18n.py` ile doğrulanıyor; yardım metni yeni komutları listeliyor.
- [x] **Coverage** — CI testleri `coverage run` ile çalışıyor, rapor basılıyor ve
  eşik `%60` (`pyproject.toml`). `requirements-dev.txt` geliştirme araçlarını toplar.
- [x] **CodeQL** *(28 Aralık 2026'da kaldırıldı.)* — `.github/workflows/codeql.yml` Python analizini push/PR ve
  haftalık zamanlamayla çalıştırıyor.
- [x] **Dependency review** *(28 Aralık 2026'da kaldırıldı.)* — `.github/workflows/dependency-review.yml` PR'larda
  yüksek önem dereceli bağımlılık risklerini reddediyor; Dependency graph kapalıyken
  iş sessizce atlanıyor, açıldığında otomatik devreye giriyor.

## CI hijyeni ve kapsam — 20 Kasım 2026

- [x] **Dependabot PR'ları** — actions ve python bağımlılığı grupları birleştirildi;
  yerel `.venv` yeni sürümlere yükseltilip testler doğrulandı.
- [x] **CI sertleştirme** *(28 Aralık 2026'da kaldırıldı.)* — `ci.yml`/`codeql.yml` için `concurrency` (aynı dalda
  eski çalıştırma iptal), `timeout-minutes` ve kökte `permissions: contents: read`.
- [x] **Dependency review kapısı** — depo ayarında Dependency graph kapalıyken
  denetim 403 alıyordu; iş artık grafiği yoklayıp yalnızca hazır olduğunda çalışıyor.
- [x] **İndirme yolu testleri** — `tests/test_video_fit.py`, `tests/test_youtube_flow.py`,
  `tests/test_youtube_view.py`, `tests/test_x_card.py`: ffmpeg sığdırma, sağlayıcı
  yarışı/önbellek, YouTube seçim akışı ve X kart normalizasyonu kapsandı.
  Kapsam `%59` → `%64`; `video_fit` `%98`, `youtube_view` `%93`, `youtube` `%82`,
  `x_card` `%77`.
- [x] **Durum metni** — bot Discord'da `idle` durumda, “Oynuyor: made by hakixld”
  etkinliğiyle görünür. Etkinlik IDENTIFY yüküne eklendiğinden yeniden
  bağlanmalarda korunur; `tests/test_discord_limits.py` bunu doğrular.
- [x] **Kapsam testleri (web/threads)** — `tests/test_web_providers_extra.py` ve
  `tests/test_threads_links_extra.py`: Threads sayfa/threadsdl ayrıştırması,
  share link çözümleme, çerez kapsamı ve sağlayıcı URL filtreleri kapsandı.
- [x] **Güvenlik sertleştirme** — Depoda secret scanning, push protection ve
  Dependabot security updates etkinleştirildi; GitHub Actions adımları commit
  SHA'larına sabitlendi.
- [x] **Ölçek/operasyon** — `/metrics` Prometheus text format döndürür;
  `DB_VACUUM_HOURS` ile periyodik SQLite `integrity_check`/`VACUUM` bakımı
  çalışır; `GUILD_HOURLY_LIMIT`/`GUILD_DAILY_LIMIT` ile sunucu bazlı kota
  uygulanır.
- [x] **Ürün/UX** — Hata mesajları `denenen sağlayıcılar` detayını korur;
  sunucu bazlı platform aç/kapat (`!ayar platform <ad> ac|kapat`, `/ayar`)
  eklendi; `!log/!stats` için `platform:` ve `sonuc:` filtreleri desteklenir.
- [x] **Güvenilirlik** — `scripts/restore_backup.ps1` ve README geri yükleme
  adımları eklendi; bozuk SQLite `integrity_check` sonrası bakım modu açılır ve
  sahibine uyarı gider; `BACKUP_MAX_AGE_DAYS` ve eski temp indirme klasörü
  temizliğiyle disk temizliği politikası uygulandı.

## Sıradaki paketler

- [⏸️] Docker/Compose paketleme (Cobalt + bot + ffmpeg tek komut). **Gelecekte değerlendirilecek.**

## İndirme hızı TODO (yarın)

- [x] **Metrik bazlı otomatik tuning (öncelik 1)**
  - `provider_metrics` p95/başarı oranına göre: başarısızlığı yüksek sağlayıcıyı platformda sona at; p95'i kötü olanı daha geç hedge et / erken kes.
  - TikTok/IG için "fast lane" (direct/web) vs "slow lane" (yt-dlp/gallery-dl) ayrımı.

- [~] **Erken eleme / skip kuralları** (kısmi)
  - [x] TikTok `/photo/` -> yt-dlp, Reddit `/gallery/` -> yt-dlp, Douyin `/note/` -> direct, Threads short link -> threads-page atlanıyor.
  - [x] Instagram story/highlight linklerinde post-only `embed`/`instaloader` atlanıyor.
  - [ ] Reddit `gifv`/image hostlarında gereksiz yt-dlp.

- [x] **Sağlayıcı bazlı hard fail-fast / cooldown**
  - `cobalt 400/401/404`, `tiktokio 301/404`, `unsupported platform` gibi kalıcı hatalarda aynı oturumda tekrar denemeyi kes + circuit breaker/cooldown süresini uzat.
  - Web sağlayıcılarında DNS/TLS/connect/read timeout’larını ayrı ve daha sıkı tut.

- [x] **yt-dlp/gallery-dl çağrı maliyetini düşürmek**
  - yt-dlp: format seçimini daralt (`-S res,ext:mp4:m4a`), gerekmedikçe `--no-write-info-json`/playlist kapatma; gereksiz metadata yazımını azalt.
  - gallery-dl: sadece gerekli extractor/option’lar; büyük albümlerde `--range`/limit daha erken.
  - (Büyük refactor) Windows’ta her deneme yeni Python process’i; kalıcı worker/pool değerlendir.

- [~] **Network/indirme yolu** (kısmi: çok dosyalı galeriler eşzamanlı indiriliyor)
  - [x] `direct_providers`, `web_providers`, `indownio`, `gendownload`, `cobalt` ve Bluesky galeri akışları 3-4 eşzamanlı bağlantıyla indiriliyor; tek dosyalı videolarda davranış aynı.
  - [ ] `direct_providers` / web indirmelerde HEAD veya küçük range probe ile 404/private/oversize erken tespiti.
  - [x] Cobalt akışı `Content-Length` ile limit üstü dosyayı indirmeden reddediyor; metin/JSON yanıtları da baştan eleniyor.
  - [x] Reddit boyut tahmini ile indirme aynı `.json` yanıtını 60 sn boyunca paylaşıyor; indirme ikinci kez Reddit API’sine gitmiyor.
  - [x] X gönderi meta verisi kart ve indirme için tek sefer çekiliyor; sonuç 45 sn cache’leniyor (8 sağlayıcılı birleştirme tekrarı yok).
  - [x] Büyük dosyada Discord limitine göre en küçük/uygun kaliteyi daha erken seç (IG/Reddit/X).
    - Reddit için `estimate_reddit_media_bytes` ile ön-tahmini ekledi; aşım durumunda COOKIE_FILE yönlendirmesi.
    - Instagram ve X için başarıksız tahmin atlama (providers kendi max_bytes guard'larını kullanır).
    - YouTube için `suggest_choice` zaten mevcut; genel `suggest_quality` util eklendi.
  - [x] Host bazlı retry/connection reuse: direct, Bluesky ve Cobalt istemcilerinde geçici bağlantı hatalarına 2 deneme, istemciler imza bazında yeniden kullanılıyor.

- [x] **Bot/UX tarafında algılanan hız**
  - İndirme sırasında “hangi sağlayıcı deneniyor / cache hit / sıra” gibi kısa durum güncellemesi (debug/owner modu).
  - Retry/başarısızlıkta neden kodunu (`private/login_required/unsupported/no_media`) metrik özetine çıkar.

- [ ] **Yapılandırma/ortam (kod dışı)**
  - Cobalt self-hosted yavaş/400 dönüyorsa kapatmak veya sağlıklı instance kullanmak.
  - IG/TikTok için güncel `COOKIE_FILE`.
  - SSD/temp dizini, DNS, IPv6/IPv4; gerekirse bölgesel proxy (config-only).

- [x] **Ölçüm**
  - `ProviderMetrics` SQLite DB başlatılıyor ( `DATABASE_PATH` env varı ile )
  - `ranked()` fonksiyonu p95 gecikme + hata oranı ile sağlayıcıları sıralar;
    düşüklü/arzısız sağlayıcılar otomatik olarak sıralamaya geriliyor
  - Bağlantı/Kullanım metrikleri `media_bot/youtube.py`, `media_bot/download.py`,
    `media_bot/bot.py` tarafından `METRICS.record()` ile toplanıyor
