# Sağlayıcı araştırması

Bu belgede **rota**, botun `provider_order()` listesinde ayrı bir deneme olarak yer alan yoldur. Rota sayısı bağımsız çıkarıcı sayısı değildir: web servisleri aynı altyapıyı kullanabilir. Medya bağlantılarında ilk üç rota kısa aralıklarla başlar; ilk tam dosya setini indiren kazanır. Bir gönderide 100 dosyaya kadar alınır ve Discord'a 10'arlı mesajlar halinde yüklenir. Listede olmak her bağlantının çalışacağını garanti etmez.

Sağlayıcı sağlığını görmek için bot gerçek indirme denemelerinde `platform`, `sağlayıcı`, `sonuç` ve `süre` alanlarını yerel SQLite dosyasına yazar; URL ve kullanıcı bilgisi saklanmaz. `.\.venv\Scripts\python.exe -m media_bot.provider_metrics` son 24 saatin başarı oranını, arıza sayısını ve başarılı denemelerin ortalama süresini gösterir. Atlanan ve yarışta iptal edilen denemeler başarı paydasına katılmaz. Kullanıcının indirmesiz kontrol tercihi nedeniyle günlük örnek URL'lerle otomatik medya sağlık testi çalıştırılmaz.

Bluesky ayrı bir resmî API akışıdır ve `provider_order()` yarışına dahil değildir. Herkese açık gönderi, metin ve görseller `public.api.bsky.app` üzerinden alınır; video oynatma listesi FFmpeg ile MP4'e aktarılır. Video boyutu sınırı aşarsa HLS listesindeki daha düşük kalite denenir; aynı anda en fazla iki FFmpeg işi çalışır. Ücretsiz ve anahtarsız erişim için üçüncü taraf embed düzelticisi kullanılmaz. API 429 dönerse `Retry-After` en fazla üç saniye beklenerek bir kez tekrar denenir. Gönderi, hesap veya resmî moderasyon servisi yetişkin içerik etiketi döndürürse NSFW kanal ve günlük +18 kota uygulanır. Anonim API'nin döndürmediği veya hiç etiketlenmemiş içerik bu denetimle saptanamaz.

## Güncel sağlayıcı özeti (21 platform)

Aşağıdaki tablo `media_bot/download.py` (`provider_order()`), `media_bot/youtube.py`, `media_bot/bluesky.py` ve `media_bot/spotify.py` içindeki **mevcut aktif rotaları** gösterir. Yerel Cobalt açıksa desteklenen platformlarda 2. sıraya (`cobalt`), `GALLERY_DL_RS_PATH` tanımlıysa desteklenen platformlarda son sıraya (`gallery-dl-rs`) eklenir.

| Platform | Aktif rotalar (Cobalt hariç) | Cobalt | Not |
| --- | --- | --- | --- |
| **Instagram** | `embed`, `indown`, `fastdl`, `snapsave`, `indownio`, `vette`, `gallery-dl`, `yt-dlp`, `instaloader`, `you-get` (10) | Evet | Hikâye/öne çıkan bağlantılarında post-only rotalar (`embed`, `instaloader`, `fastdl`, `snapsave`) atlanır |
| **TikTok** | `direct` (TikWM), `ssstik`, `tnktok`, `snaptik`, `tikdownloader`, `savetik`, `yt-dlp`, `gallery-dl` (8) | Evet | `/photo/` bağlantılarında `yt-dlp` atlanır |
| **X (Twitter)** | `direct` (Syndication/VxTwitter/FxEmbed/FixupX/ReactTweet), `vxtwitter`, `tvd`, `x2twitter`, `tweeload`, `gallery-dl`, `yt-dlp`, `you-get` (8) | Evet | Kart + `media_gallery_view`; `/thread` flood zinciri desteği |
| **Facebook** | `direct`, `gallery-dl`, `facebed`, `yt-dlp`, `getfvid`, `snapsave`, `vette` (7) | Evet | `snapsave`, `getfvid`, `vette` yalnızca video bağlantılarında |
| **Threads** | `lovethreads`, `threadsdl`, `threadster`, `ctweb`, `threads-page`, `yt-dlp`, `vette` (7) | Hayır | `/share/`, `/t/`, `/s/` kısa linkleri çerez varsa çözümlenir |
| **Reddit** | `rapidsave`, `vreddit`, `redditdownloader`, `vette`, `gallery-dl`, `yt-dlp`, `direct` (7) | Evet | Görsel/galeri linklerinde `yt-dlp` atlanır |
| **Douyin** | `direct` (SSR), `weibovideo` (`www.weibovideo.com`), `snapdouyin`, `tikdownloader`, `savetik`, `yt-dlp` (6) | Hayır | `direct` anonim `ttwid` çereziyle filigransız `play` akışı alır |
| **Pinterest** | `savepin`, `direct`, `gallery-dl`, `yt-dlp` (4) | Evet | Video + görsel pini |
| **Weibo** | `direct` (misafir çerezli), `weibovideo` (`www.weibovideo.com`), `gallery-dl`, `yt-dlp` (4) | Hayır | `direct` 720p ve altı varyantı limit altında seçer |
| **Streamable** | `direct` (resmî API), `streamabledl`, `yt-dlp` (3) | Evet | Tam boy MP4 tercih edilir |
| **Vimeo** | `direct` (`player.vimeo.com/.../config`), `yt-dlp`, `gallery-dl` (3) | Evet | Doğrudan MP4 akışı |
| **Twitch** | `direct` (`gql.twitch.tv/gql` `VideoAccessToken_Clip`), `yt-dlp`, `gallery-dl` (3) | Evet | Klip indirme |
| **Tumblr** | `direct`, `gallery-dl`, `yt-dlp` (3) | Evet | Görsel ve video gönderileri |
| **Bilibili** | `direct` (`api.bilibili.com` view+playurl), `yt-dlp`, `gallery-dl` (3) | Evet | Video akışı |
| **SoundCloud** | `yt-dlp` (MP3), `gallery-dl` (2) | Evet (`audio=True`) | Doğrudan ses/MP3 |
| **Snapchat** | `direct`, `yt-dlp` (2) | Evet | Spotlight / herkese açık hikâye |
| **Loom** | `direct` (`transcoded-url`), `yt-dlp` (2) | Evet | Paylaşım videoları |
| **VK** | `yt-dlp`, `gallery-dl` (2) | Evet | Video ve `?z=` bağlantıları |
| **YouTube** | `gendownload`, `convert1s`, `yt-dlp` (EJS+Deno) (+ yerel `cobalt`) | Evet | MP3/360p/720p/1080p seçimi, `/playlist`, `/altyazi` |
| **Bluesky** | Resmî AppView API (`public.api.bsky.app`) + FFmpeg HLS | Hayır | Ayrı akış; yetişkin etiket denetimi dahili |
| **Spotify** | Sayfa meta verisi → YouTube eşleşmesi → YouTube yolları (cookie'siz) | Dolaylı | Parça ve bölüm MP3 |

> **Rota dışı bırakılanlar (2026-12-23, canlı ölçüm):** `gendownload` (TikTok/IG/FB/X/Pinterest, 0/7 başarı, hep zaman aşımı), `savetwt` (X, 0/2) ve `btch` (TikTok, 404) varsayılan sıralardan çıkarıldı. Kodları duruyor; YouTube'daki `gendownload` rotası ayrı bir uç nokta olduğu için korunuyor. Bot, sağlayıcı testini `PROVIDER_PROBE_DAYS` (varsayılan 7) günde bir kendiliğinden çalıştırır, sonucu `data/provider_speed.json` dosyasına ve `/healthz` içindeki `provider_probe` alanına yazar. Yeni ölen rotaları da sahibine DM ile bildirir.

## Aralık 2026 güncellemesi (11 Aralık 2026)

Bu turda tüm platformların sağlayıcıları yeniden tarandı; canlı yoklamalar aşağıda "Bugün" olarak işaretli. Ana sonuçlar:

- **yt-dlp artık EJS ile geliyor:** `requirements.txt` içinde `yt-dlp[default]` kullanılıyor; bu, `yt-dlp-ejs==0.9.0` çözümleyici paketini yt-dlp sürümüyle eşleşmiş getiriyor. YouTube imza çözümü için PATH'te Deno (≥2.3, önerilen çalışma zamanı) gerekiyor; `scripts/doctor.ps1` bunu uyarı olarak denetliyor. Canlı doğrulama: daha önce "Signature solving failed" veren örnek videoda cookie'siz 45 format, uyarısız alındı. Bu, yt-dlp kullanan tüm platformlara (YouTube, Instagram, TikTok, Facebook, X, Threads eklentisi, Douyin, Weibo, Streamable, Reddit) yarar. **Bugün canlı.**
- **Cobalt:** Upstream `main` servis listesi (21): bilibili, bsky, dailymotion, facebook, instagram, loom, ok, pinterest, newgrounds, reddit, rutube, snapchat, soundcloud, streamable, tiktok, tumblr, twitch, twitter, vimeo, vk, youtube. Threads, Douyin, Weibo ve Spotify listede yok. Resmî `cobalt.tools` örneği aktif geliştirmede değil; cobalt.directory'daki (11 Aralık 2026) topluluk örneklerinin çoğu 11.8 çatalları ve API'si JWT/Turnstile kapılı — bir örneğe API isteği bugün `error.api.auth.jwt.missing` aldı. Bu yüzden **self-hosted politika sürüyor**; yerel `vendor/cobalt` 11.7.1'de ve yamaları (Bun uyumluluğu) korunarak güncelleme ayrı bir operasyon işidir.
- **Bluesky:** Resmî AppView API ana yol olarak kalıyor (başlık, alt metin ve yetişkin etiketi denetimi). Bugün canlı doğrulandı: `gallery-dl --simulate` ve `yt-dlp --flat-playlist` ikisi de gerçek bir video gönderisinde çalıştı. Aynı CDN HLS'ine çıktıkları ve etiket denetimini sağlayamadıkları için yedek olarak bağlanmadılar; yalnızca aday olarak kayıtlı.
- **X:** Zincir X Syndication → VxTwitter → FxEmbed/FixupX → ReactTweet. Bugün VxTwitter 200 döndü; FxEmbed bu ağdan Cloudflare 403 aldı ve zincirde atlandı. **Bugün canlı (VxTwitter).**
- **Douyin:** En ince platform olmaya devam ediyor (yt-dlp + Open Graph doğrudan URL). TikWM'nin Douyin ucu bugün 404. Yeni adaylar değerlendirildi, hiçbiri bu turda kurulmadı: Evil0ctal/Douyin_TikTok_Download_API (Docker + PostgreSQL, kimlik havuzu/çerez yönetimi — Douyin için ciddi aday ama ağır kurulum), Johnserf-Seed/f2 (PyPI, Apache-2.0; Douyin/TikTok/Weibo/Twitter — çerez yapılandırması istiyor, cookie'siz koşuluna uymuyor), milancodess/universalDownloader (Lisans dosyası yok — reddedildi).

| Platform | Güncel yollar (özet) | Bugünkü durum / not |
| --- | --- | --- |
| YouTube | Cobalt (yerel), GenDownload, yt-dlp (EJS+Deno) | EJS ile cookie'siz çıkarım canlı doğrulandı |
| Spotify | Sayfa meta verisi → YouTube eşleşmesi → YouTube yolları (cookie'siz) | Bölüm desteği eklendi; bkz. Aralık notları üstteki özet |
| Instagram | embed, Cobalt, InDown, indown.io, vette, GenDownload, gallery-dl, yt-dlp, instaloader, you-get | InDown örnek karuselde bugün `ok`; GenDownload IG çıkarımı 20 sn'yi aştı (bot 30 sn + retry kullanıyor) |
| TikTok | TikWM doğrudan, Cobalt, GenDownload, yt-dlp, gallery-dl, btch | TikWM bugün yapılandırılmış yanıt veriyor (200) |
| Facebook | Doğrudan sayfa çıkarımı, Cobalt, GenDownload, gallery-dl, yt-dlp, vette | Rotalar değişmedi; Cobalt upstream'de facebook servisi sürüyor |
| X | Syndication/VxTwitter/FxEmbed/FixupX kart+medya, Cobalt, GenDownload, gallery-dl, yt-dlp, you-get | VxTwitter bugün 200; FxEmbed bugün 403 (atlanıyor) |
| Threads | threadsdl, threads-page, yt-dlp (threads eklentisi), vette | threadsdl formu bugün 200 + token; gallery-dl/Cobalt Threads desteklemiyor |
| Reddit | RapidSave, `vreddit` (v.redd.it CDN, ffmpeg ile ses birleştirme), vette, gallery-dl, yt-dlp, doğrudan JSON (son çare) | RapidSave bugün 200; anonim JSON güvenilir değil (bkz. API geçiş takvimi) |
| Douyin | yt-dlp, doğrudan Open Graph | İnce platform; Docker/çerezli adaylar yukarıda değerlendirildi |
| Weibo | gallery-dl, yt-dlp | İki aracın da destek listesinde; alternatif aday f2 çerez istiyor |
| Streamable | Resmî API doğrudan, streamabledl.com, Cobalt, yt-dlp | Resmî API bugün 200; streamabledl canlı tam MP4 (82,6 MB) verdi |
| Bluesky | Resmî AppView API (ayrı akış) | API bugün 200; yt-dlp/gallery-dl yedeği canlı doğrulandı, bağlanmadı |

## Aralık 2026 ikinci tur (11 Aralık 2026)

Bu turda Scrapr (coflyn/scrapr, MIT) gibi topluluk çıkarıcı koleksiyonlarındaki adaylar tek tek canlı yoklandı; yalnızca anahtarsız, çerezsiz ve eksiksiz medya döndürenler canlı doğrulandıktan sonra bağlandı. Eklenen rotalar botun `provider_order()` listesinde yarışır; devre kesici ve sağlayıcı belleği bunları da aynı şekilde öğrenir.

| Yeni rota | Platform | Nasıl çalışır | Canlı doğrulama |
| --- | --- | --- | --- |
| `ssstik` | TikTok | ssstik.io ana sayfasından oturum jetonu (`s_tt`) alınıp `/abc?url=dl` sonucundaki filigransız `tikcdn.io` düğmesi indirilir. HD düğmesi ikinci bir POST istediği için yalnızca birincil bağlantı kullanılır; mobil vekil (`/ssstik/m/`) atlanır. Sıra: TikWM'den hemen sonra. | Gerçek video indirildi (3,9 MB MP4) |
| `fastdl` | Instagram | fastdl.to ana sayfasındaki `k_exp`/`k_token` ile InDown ailesiyle aynı `ajaxSearch` ucu; sonuç HTML'si `download-items` bloklarından ayrıştırılır, medya `dl.snapcdn.app` vekili üzerinden ve Instagram CDN'ine izinli yönlendirmelerle indirilir. Hikâye/bağlantı üstü için atlanır (post-only). Sıra: InDown'dan hemen sonra. | Gerçek karusel gönderisinin 6 fotoğrafı eksiksiz indirildi |
| `threadster` | Threads | threadster.app/download sonucu, `downloads.acxcdn.com` vekil bağlantılarındaki JWT içinde orijinal CDN adresini taşır; bot adresi çözüp doğrudan Instagram CDN'inden indirir (çözülemezse vekil bağlantıyı kullanır). Sıra: threadsdl'den hemen sonra. | NASA gönderisi indirildi (632 KB JPEG) |
| `tvd` | X | twittervideodownloader.com ana sayfasındaki CSRF + `gql` alanlarıyla `/download` çağrılır; ana sayfa 301 verdiği için istek bazında yönlendirme izlenir. Sonuçtan en yüksek kaliteli `video.twimg.com` MP4'ü ve varsa fotoğraflar alınır. Sıra: doğrudan X yolundan hemen sonra. | Gerçek video tweet indirildi (293 KB MP4) |
| Douyin SSR (`direct`) | Douyin | `ttwid` çerezi (anonim, 10 dakika önbellekli) ile `iesdouyin.com/share/video/<id>/` sayfasındaki `window._ROUTER_DATA` içindeki `videoInfoRes.item_list` okunur. Video gönderilerinde `playwm` adresi filigransız `play` karşılığıyla değiştirilir; `/note/` görsel gönderilerinde `images` listesi fotoğraf olarak döner — böylece `/note/` artık atlanmıyor. Open Graph yedeği korundu. | Gerçek video indirildi (4,0 MB MP4); `play` karş\u0131l\u0131\u011f\u0131 filigrans\u0131z 200 + video/mp4 verdi |
| `convert1s` | YouTube / Spotify MP3 | hub.convert1s.com üzerinden dönüştürme işi açılır, işin kendi `statusUrl` adresi (yalnızca başlangıç yanıtındaki `domain` ana makinesi kabul edilir) tamamlanana kadar yoklanır ve bitmiş dosya indirilir. GenDownload'dan sonra, yt-dlp'den önce yarışır; MP3 dönüşümü gerektiğinde FFmpeg kullanılır. | Gerçek şarkı MP3 (2,8 MB) ve 720p MP4 dönüşümü tamamlandı |

Reddedilen adaylar (canlı yoklama sonuçları):

- **TikTokIO:** Uç nokta artık 301 ile ana sayfaya yönleniyor; istemci kodda uyku halinde duruyor, canlı rotaya alınmadı.
- **SaveTWT / TweeLoad (X):** SaveTWT video örneğinde 422 `fetch_failed` ve sonuç sayfasında medya bağlantısı yok; TweeLoad sonuç sayfası medya bağlantısı üretmiyor. TVD aynı işi yaptığı için bağlandı.
- **TikDownloader.io (TikTok):** Cloudflare 403 (`Just a moment...`).
- **SpotiDown (Spotify):** Bölüm bağlantısı `error_podcast` ile desteklenmiyor ve istek reCAPTCHA jetonu istiyor. Spotify akışı YouTube eşleşmesi üzerinden cookie'siz sürüyor.
- **Weibo ajax API:** `weibo.com/ajax/statuses/show` anonim `ok: -100` dönüyor (ziyaretçi çerez akışı gerekli); mevcut gallery-dl/yt-dlp yolları sürüyor.
- **Reddit alternatif JSON ana makineleri:** www/old/api/sh.reddit.com dördü de bu ağdan 403; mevcut sıralama değişmedi.
- **SnapSave Facebook:** Sonuç, Dean Edwards paketleyici ile şifrelenmiş JavaScript döndürüyor ve zaman aşımına girdi; güvenilir bir ayrıştırıcı olmadığı için bağlanmadı.

## Aralık 2026 üçüncü tur (11 Aralık 2026)

Bu turda Scrapr çıkarıcılarının kalan adayları ve platformların kendi genel uçları yeniden yoklandı; yalnızca anahtarsız çalışan ve gerçek dosyayla doğrulanan iki rota bağlandı.

| Yeni rota | Platform | Nasıl çalışır | Canlı doğrulama |
| --- | --- | --- | --- |
| `snaptik` | TikTok | SnapTik `/api/token` yanıtındaki AES-256-CBC ile şifreli matematik sorusu (anahtar `sha256("sn4pt1k_v3r1fy2026:<id>")`) çözülür; sonuç `X-Verify: <id>:<cevap>:<_e>:<_h>` başlığıyla `/api/extract` çağrılır. Cevap, sitenin JavaScript `+` semantiğiyle (string birleştirme dahil) hesaplanır. Doğrudan `rapidcdn.app` bağlantısı indirilir; `/api/hd` vekili tarayıcı dışı istemcilere 403 verdiği için yalnızca yedek alan olarak kalır. Sıra: SSSTik'ten hemen sonra. `cryptography` bağımlılığı yalnızca bu AES çözümü için eklendi. | Gerçek video indirildi (3,9 MB MP4) |
| Weibo `direct` | Weibo | İkinci turda anonim `ok: -100` veren `ajax/statuses/show` yolu, gallery-dl'nin ziyaretçi tarifesiyle aşıldı: `passport.weibo.com/visitor/genvisitor2` + `/visitor/visitor` anonim çerezleri alınır, ardından `ok: 1` yanıtından `mix_media_info` / `pic_ids`+`pic_infos` / `page_info.media_info` (playback_list) okunur. Küçük yükleme limitlerinde 720p ve altı varyant tercih edilir; medya CDN'i `weibo.com` Referer'ı ister, `http` adresler `https`e yükseltilir. Sıra: artık ilk rota, sonra gallery-dl ve yt-dlp. | Gerçek 918 sn'lik video 200 MB sınırıyla eksiksiz indirildi (118 MB MP4); limit altındaki varyant seçimi birim testlerle doğrulandı |

Bu turda elenen adaylar (canlı yoklama sonuçları):

- **Savetik / SnapInsta / FDown:** Savetik Puppeteer akışı istiyor; SnapInsta ve FDown ana sayfaları Cloudflare meydan okuması dönüyor.
- **MusicalDown:** Gizli form alanlarıyla bile sonuç sayfasında medya bağlantısı üretilmiyor.
- **Spotimate (Spotify):** Bölüm bağlantısı `error_url` alıyor; Spotify akışı YouTube eşleşmesi üzerinden cookie'siz sürüyor. `ytmsearch:` önekinin kurulu yt-dlp sürümünde arama çıkarıcısı olmadığı (boş sonuç) ve Music arama URL'sinin düz sonuçlarının süre içermediği görüldü; bu yedek ertelendi.
- **Reddit alternatif JSON hostları:** `curl_cffi` Chrome taklidiyle de 403; IP duvarı sürüyor, sıralama değişmedi.

## Aralık 2026 dördüncü tur (12 Aralık 2026)

İkinci turda "medya bağlantısı yok" diye elenen SaveTWT'nin doğru token akışıyla çalıştığı ve üçüncü turda zaman aşımı diye elenen SnapSave'in Dean Edwards paket çözücüyle açılabildiği canlıda yeniden görüldü; ikisi de tam dosya indirilerek doğrulandıktan sonra bağlandı.

| Yeni rota | Platform | Nasıl çalışır | Canlı doğrulama |
| --- | --- | --- | --- |
| `savetwt` | X | Ana sayfadaki `_token` ile `/download` çağrılır, `redirect` adresindeki sonuç sayfasından ilk `result__download__button` (Best kalite, `dl.savetwt.com`) indirilir. Fotoğraf tweetleri sunucuda 422 `fetch_failed` dönüyor; rota yalnızca video içindir. Sıra: TVD'den hemen sonra. | Gerçek video tweet indirildi (293 KB MP4) |
| `snapsave` | Facebook | `snapsave.app/action.php?lang=id` yanıtı Dean Edwards paketleyiciyle şifreli gelir; bot JavaScript çalıştırmadan tabloyu açar ve 720p satırındaki sesli `rapidcdn.app` bağlantısını indirir (1080p satırı video-only `render.php` akışı istediği için atlanır). Sıra: GenDownload'dan hemen sonra; yalnızca video bağlantılarında. | Gerçek video indirildi (12,5 MB MP4) |
| `snapsave` | Instagram | Aynı çözücü, Instagram'ın yalın `action.php` ucuna uygulanır; sonuçtaki her medya öğesi için `rapidcdn.app` bağlantısı alınır ve tür, JWT içindeki asıl CDN adresinin uzantısından anlaşılır. Reel bağlantılarında yalnızca video öğeleri tutulur, hikâye/öne çıkan bağlantıları atlanır. Sıra: FastDL'den hemen sonra. | Gerçek karusel gönderisinin 6 fotoğrafı eksiksiz indirildi |

Bu turda elenen adaylar (canlı yoklama sonuçları):

- **Savetik / TikDownloader (TikTok):** Ana sayfaları düz `httpx` ile Cloudflare 403 veriyor; tarayıcı taklidi gerektirdikleri için bu turda bağlanmadılar. TikTok tarafında TikWM, SSSTik, SnapTik, GenDownload, yt-dlp, gallery-dl ve btch sürüyor.
- **Douyin `iteminfo` API:** `iesdouyin.com/web/api/v2/aweme/iteminfo/` 200 dönmesine karşın `status_msg: encrypt_data_miss` ile şifreli yanıt istiyor; SSR `direct` yolu sürüyor.
- **Spotisaver / Spotmate (Spotify):** İkisi de çok adımlı imzalı akışlar kullanıyor; Spotmate bölüm bağlantılarında daha önce `error_url` vermişti. Spotify akışı YouTube eşleşmesi üzerinden cookie'siz sürüyor, bu turda yeni Spotify rotası eklenmedi.

## Aralık 2026 beşinci tur (12 Aralık 2026)

Dördüncü turda Cloudflare nedeniyle elenen TikTok sitelerinin, indown.io'da zaten kullanılan `curl_cffi` tarayıcı taklidiyle açılabildiği görüldü. TweeLoad da doğru oturum akışıyla yeniden yoklandı.

| Yeni rota | Platform | Nasıl çalışır | Canlı doğrulama |
| --- | --- | --- | --- |
| `tweeload` | X | `/en` ana sayfası ziyaret edilip `/en/download` formu gönderilir; sonuç satırları `downloads.acxcdn.com` vekilinden gelir ve JWT içindeki asıl `twimg` adresi çözülüp doğrudan indirilir. Video, tek fotoğraf ve fotoğraf karuselleri desteklenir. Sıra: SaveTWT'den hemen sonra. | Gerçek video (293 KB MP4) ve 7 fotoğraflık karusel (7/7 JPEG) indirildi |
| `tikdownloader` | TikTok | Cloudflare düz istemciyi 403 ile engellediği için sonuç, `curl_cffi` Chrome taklidi oturumuyla `/api/ajaxSearch` çağrısından alınır. `tik-button-dl` düğmelerinden HD (yoksa MP4 [1]) seçilir; `snapcdn.app` vekil bağlantısındaki JWT çözülüp TikTok CDN adresi doğrudan indirilir, MP3 düğmesi atlanır. Sıra: SnapTik'ten hemen sonra. | Gerçek video HD kalitede indirildi (12,0 MB MP4); fotoğraf gönderileri için ayrıştırıcı `image-item` görsellerini alır (birim testlerle doğrulandı) |
| `savetik` | TikTok | TikDownloader ile aynı arka ucu kullanır; farkı, ana sayfadaki `k_exp`/`k_token` çiftiyle gönderilen ajax isteğidir. Aynı düğme seçimi ve JWT çözme uygulanır. Sıra: TikDownloader'dan hemen sonra. | Gerçek video HD kalitede indirildi (12,0 MB MP4) |

Bu turda elenen adaylar (canlı yoklama sonuçları):

- **SnapInsta (Instagram):** Ana sayfa ve token çifti `curl_cffi` ile alınıyor ancak ajax yanıtı "The authentication token is invalid" veriyor; sayfada Cloudflare Turnstile widget'ı da var. FastDL/SnapSave aynı aileyi zaten kapsadığı için bağlanmadı.
- **SoundLoaders (Spotify):** Spotimate ile aynı `spotimate.app` akışının kopyası; bölüm bağlantılarında daha önce `error_url` görülmüştü. Spotify akışı YouTube eşleşmesi üzerinden cookie'siz sürüyor.
- **ytmp3 / ytmp3gg (YouTube):** İkisi de birincil olarak zaten bağlı olan Convert1s hub'ını kullanıyor; yeni bağımsız rota değiller.

## Aralık 2026 altıncı tur (12 Aralık 2026)

Beşinci turda TikTok için bağlanan iki rota, Douyin bağlantılarında da çalışıyor; bu kez en ince platform Douyin güçlendirildi. Facebook ve Reddit için de birer yeni rota eklendi.

| Yeni rota | Platform | Nasıl çalışır | Canlı doğrulama |
| --- | --- | --- | --- |
| `tikdownloader` + `savetik` | Douyin | Beşinci turdaki aynı curl_cffi akışları Douyin video bağlantılarında da JSON `ok` döndürüyor; düğmelerdeki `snapcdn.app` JWT'leri çözülünce asıl Douyin CDN adresi (`zjcdn.com`) geliyor ve filigransız MP4 doğrudan iniyor. Sıra: SSR doğrudan yolundan hemen sonra, yt-dlp'den önce. SSSTik'in Douyin ucu medya döndürmediği için kullanılmadı. | Gerçek Douyin videosu indirildi (6,3 MB MP4) |
| `getfvid` | Facebook | Ana sayfadaki `_token` ile `/downloader` formu gönderilir; sonuç sayfasındaki `btn-download` düğmelerinden HD olanın `fbcdn` MP4 adresi indirilir. Yalnızca video bağlantılarında. Sıra: SnapSave'den hemen sonra. | Gerçek video indirildi (4,8 MB MP4) |
| `redditdownloader` | Reddit | `csrf_token` ile form gönderilir; sonuçtaki bağlantı sitenin `/download?url=` ucundan `acxcdn` akışına gider ve JWT yükü asıl Reddit adresini taşır. Videoda asıl adres HLS listesi olduğu için birleştirilmiş MP4'ü veren acxcdn bağlantısı aynen indirilir; fotoğraflar doğrudan `redd.it` adresine çözülür. Sunucu tarafı çözüm yavaş olabildiğinden bu rota için 60 sn istek ve 120 sn toplam zaman aşımı kullanılır. Sıra: RapidSave'den hemen sonra. Yoğunlukta zaman aşımı olabildiği için RapidSave/rakipler önce yarışır. | Gerçek video indirildi (13,0 MB MP4) |

Bu turda elenen adaylar (canlı yoklama sonuçları):

- **fdown.net (Facebook):** Düz istemciyle 403; sayfada `cap-token` alanı captcha bekliyor.
- **fbdown.net / fdown.id:** DNS çözünürlüğü yok, siteler ölü.
- **Threads ek adayları:** GitHub aramasında canlı hizmet veren bağımsız bir Threads indirici bulunamadı; mevcut threadsdl/threadster/threads-page üçlüsü sürüyor.

## Aralık 2026 yedinci tur (12 Aralık 2026)

Threads için ctweb arka ucunu kullanan yeni bir rota eklendi; kalan adayların çoğu bu turda canlı yoklamayla elendi.

| Yeni rota | Platform | Nasıl çalışır | Canlı doğrulama |
| --- | --- | --- | --- |
| `ctweb` | Threads | `threads-video-downloader.com` ana sayfasındaki `key_h`/`api_` gizli alanları ve gönderi adresi, `api.ctweb.in` üzerindeki `threads-downloader` ucuna POST edilir. Yanıt doğrudan CDN bağlantıları döner; video/fotoğraf ayrımı dosya uzantısından (etiket yoksa etiket metninden) yapılır, video ağırlıklı gönderilerde ilk video bağlantısı alınır. Sıra: Threadster'dan hemen sonra. | Fotoğraf gönderisi tam indirildi (632 KB JPEG, ~8 sn). Video ayrımı ayrıştırıcı birim testleriyle doğrulandı; bu turda canlı Threads video örneği bulunamadığı için video yolu canlı doğrulanmadı olarak not edildi. |

Bu turda elenen adaylar (canlı yoklama sonuçları):

- **threadsdownloader.com (Threads):** API'si artık `contact@threadsdownloader.com_for_access` yer tutucusunu ve "nolongerworks" görselini döndürüyor; hizmet bırakılmış.
- **threadsdownloader.app (Threads):** `/action` ucu yalnızca `threads.net/t/<kod>` biçimini doğruluyor; eldeki gönderilerde `error_video` verdi ve canlı video örneğiyle doğrulanamadığı için bağlanmadı.
- **weibodownloader.com (Weibo):** `/api/videos/parse` ucu günde 1 ücretsiz kullanım sonrası giriş istiyor (`freeQuotaExhaustedSignin`); hesap gerektirdiği için elendi.
- **ytmp3.mobi (YouTube):** `a.ymcdn.org/api/v1/init` ucu 404 `ERR_ENDPOINT_NOT_FOUND` veriyor; sitenin güncel JS akışı obfuscate edilmiş ve attestation adımı içeriyor. Convert1s + yt-dlp zinciri zaten güçlü olduğu için esas alınmadı.
- **fdownloader.net (Facebook):** Turnstile widget'ı var; düz akışla bağlanamadığı için elendi.
- **streamabledownloader.com (Streamable):** Cloudflare "Just a moment" engeli; mevcut doğrudan yol + yt-dlp sürüyor.
- **weibo-downloader.com / weibodownloader.net:** DNS çözünürlüğü yok. **snapthreads.com:** Boş sayfa dönüyor.

## Aralık 2026 sekizinci tur (12 Aralık 2026)

Bu tur yeni rota eklenmedi. En ince platformlar (Weibo, Streamable, Douyin) ve ertelenmiş Spotify görevi yeniden yoklandı; adayların tamamı ölü, aynı aileden ya da kota-duvarlı çıktı.

- **snapweibo.com (Weibo):** `weibodownloader.com` ile birebir aynı SaaS paketi (712.430 baytlık aynı Nuxt demeti). `/api/videos/parse` ilk kullanımda görev kaydı döndürdü (sinaimg kapak görseli, 1080p bilgisi), ancak ikinci istek anında 429 kota hatası (`freeQuotaExhaustedSignin`) verdi: günde 1 ücretsiz kullanım sonrası giriş/Pro duvarı. Paketinde Turnstile token kancası da var. Sunucu kaynaklı bir botta sürdürülebilir olmadığı için bağlanmadı; Weibo'nun doğrudan yolu (ziyaretçi çereziyle) aynı CDN adreslerini kotasız çıkarıyor.
- **ctweb.in:** Yalnızca PHP betiği satışı yapıyor (Instagram/Threads/YouTube-Trends ürünleri). `threads-video-downloader.com` bu betiğin bir kurulumu; listede Weibo/Streamable için yeni bir frontend keşfedilemedi.
- **Streamable adayları:** `streamable-downloader.com`, `streamable-video-downloader.com`, `streamabledownloader.net` — DNS çözünürlüğü yok. Mevcut doğrudan yol resmî `api.streamable.com` ucunu kullanıyor, boşluk yok.
- **Spotify Music arama (ertelenmiş görev güncellemesi):** Kurulu yt-dlp 2026.12.6'da `ytmsearch:` ve `ytsearchmusic:` önekleri kayıtlı değil (`NoSupportingHandlers`); kontrol sorgusu düz `ytsearch` ile çalışıyor ve süre döndürüyor. Music önekleri bu sürümde bulunmadığı için görev ertelenmiş kalıyor.
- **Kütüphane alternatifleri:** GitHub'daki `videodl`/`f2` gibi çok platformlu indirici kütüphaneleri, yt-dlp/gallery-dl kapsamıyla örtüştüğü ve ağır bağımlılık getireceği için bağlanmadı.
- **Douyin paylaşım bağlantıları:** `v.douyin.com` biçimi bağlantılar ayrıştırıcı katmanda zaten kabul ediliyor; web rotaları adresi sunucu tarafında çözüyor.

## Aralık 2026 dokuzuncu tur (12 Aralık 2026)

Bu tur da yeni rota eklenmedi; ancak bu kez farklı keşif yöntemleriyle (doğrudan alan adı yoklaması, hizmet dizinleri, GitHub depo araması) barındırılan anahtarsız sağlayıcı uzayının doygunluğa ulaştığı doğrulandı.

- **spotify-downloader.com / spotifydownloader.com (Spotify):** Bozuk TLS sertifikası ve "Redirecting..." yönlendirme sayfaları döndürüyor; bağımsız indirme akışı yok.
- **ssyoutube.com (YouTube):** JS uygulaması; paketinde açık bir dönüştürücü/API ucu bulunmuyor (obfuscate akış). YouTube zinciri (Cobalt → GenDownload → Convert1s → yt-dlp) zaten dört halkalı olduğu için derinleştirilmedi.
- **easydown.org (çok platformlu):** Ücretli REST API; ücretsiz/anahtarsız tercihine aykırı olduğu için elendi.
- **fdown.isuru.eu.org (Facebook):** Kişisel bir fdown ailesi örneği; Facebook kapsama (7 rota) zaten yeterli.
- **GitHub taraması:** "weibo/streamable/spotify downloader api" sorgularında bakımlı ve anahtar gerektirmeyen barındırılan bir hizmet bulunamadı; çıkanlar yalnızca indirici kütüphaneleri ya da Spotify API kimlik bilgisi isteyen projeler.

Güncel rota sayıları (Cobalt hariç taban sayılar): Instagram 11, TikTok 9, X 9, Facebook 7, Threads 6, Reddit 6, Douyin 4, Weibo 3, Streamable 2; Bluesky resmî API akışıyla, Spotify YouTube eşleşmesiyle sürüyor. Dokuz tur sonunda her platform için ücretsiz/barındırılan adaylar tüketildi; kalan tek ertelenmiş iş Spotify Music arama yedeği ve o da kurulu yt-dlp sürümündeki önek eksikliğine bağlı.

## Aralık 2026 on dördüncü tur (17 Aralık 2026)

- **facebed.com (Facebook):** Discordbot User-Agent ile `https://www.facebed.com<path>[?<query>]` sayfasından doğrudan `og:video` (`fbcdn.net`) MP4 bağlantısı (ve fotoğraf gönderilerinde `og:image`) çıkarılır. Anahtar, çerez, Cloudflare ve Turnstile yok. Facebook'ta `direct` sonrası, `gendownload` öncesi rotaya eklendi (`facebed`). Canlı doğrulandı: `https://www.facebook.com/cnn/videos/10155529876156509/` → 12.474.254 baytlık `fbcdn.net` MP4 (`video/mp4`) ve `watch/?v=10153231379946729` → 5.388.007 baytlık MP4.
- **tnktok.com (TikTok):** Discordbot User-Agent ile `https://tnktok.com<path>` sayfasındaki `og:video` (`tnktok.com/generate/video/<id>.mp4` → `tiktokcdn`/`tiktok.com` yönlendirmesi) doğrudan indirilir. Anahtar, çerez ve Turnstile yok. TikTok'ta `ssstik` sonrası, `snaptik` öncesi rotaya eklendi (`tnktok`). Canlı doğrulandı: `https://www.tiktok.com/@cookierun_dev/video/7039716639834656002` → 3.917.967 baytlık MP4 (`ftypisom`) ve `7106594312292453675` → 3.288.875 baytlık MP4 (`ftypisom`).
- **x2twitter.com (X):** `POST https://x2twitter.com/api/ajaxSearch` (`q=<url>`, `lang=en`) ile form jetonu, çerez, Cloudflare ve Turnstile olmadan doğrudan JSON yanıtı alınır; `dl.snapcdn.app` JWT yükü çözülerek en yüksek kaliteli `video.twimg.com` MP4'ü (veya fotoğraflar) indirilir. X'te `direct` sonrası, `tvd` öncesi rotaya eklendi (`x2twitter`). Canlı doğrulandı (`293.786` baytlık `ftypiso5` MP4).
- **lovethreads.net (Threads):** `POST https://lovethreads.net/api/ajaxSearch` (`q=<url>`, `t=media`, `lang=en`) ile tek istekte, jetonsuz ve çerezsiz JSON yanıtı alınır; `download-items` bloklarındaki medya (video/fotoğraf/karusel) indirilir. Threads'te ilk rota olarak eklendi (`lovethreads`). Canlı doğrulandı (`632.236` baytlık NASA JPEG).
- **savepin.app (Pinterest):** `GET https://www.savepin.app/download.php?url=...&lang=en&type=redirect` yanıtındaki `force-save.php?url=` bağlantısı çözülerek doğrudan `pinimg.com` MP4/görseli indirilir. Anahtar, çerez ve Turnstile yok. Canlı doğrulandı (`39.680` baytlık JPEG).
- **9 ek platform doğrudan API & indirme rotaları:** `pinterest` (`savepin`, `direct`, `gallery-dl`, `yt-dlp`, `gendownload`), `vimeo` (`player.vimeo.com/.../config` doğrudan MP4, `yt-dlp`, `gallery-dl`), `twitch` (`gql.twitch.tv/gql` `VideoAccessToken_Clip` 4ms canlı doğrulandı, `yt-dlp`, `gallery-dl`), `loom` (`api/campaigns/sessions/.../transcoded-url`, `yt-dlp`), `bilibili` (`api.bilibili.com` view+playurl, `yt-dlp`, `gallery-dl`), `tumblr` (`direct`, `gallery-dl`, `yt-dlp`), `snapchat` (`direct`, `yt-dlp`), `soundcloud` (`yt-dlp` MP3, `gallery-dl`, Cobalt `audio=True`), `vk` (`yt-dlp`, `gallery-dl`); tamamı isteğe bağlı yerel `cobalt` ve `media_gallery_view` desteğiyle bağlandı.
- **Elenen adaylar:** `rxddit.com` (502), `kkinstagram.com` (504), `eeinstagram.com` / `instagramez.com` / `vxinstagram.com` (örnek gönderide boş OG), `ddinstagram.com` / `threadsez.com` / `saveig.app` / `fbdownloader.to` / `cnvmp3.com` / `savetube.me` / `oceansaver.in` / `snapinsta.app` / `saveinsta.app` / `savefb.app` (DNS yok), `fixthreads.net` / `downloadsound.cloud` / `scdownloader.io` / `fastvideosave.net` (TLS sertifika hatası), `saveclip.app` / `tikvid.io` / `snapinsta.to` / `redvid.io` / `fdownloader.net` (Cloudflare), `getmyfb.com` (429 captcha), `twitsave.com` / `ttsave.app` / `fsave.io` / `snapvideo.app` (doğrudan medya linki üretmedi), `forhub.io` / `savetweetvid.com` / `twdownloader.net` (403), `loader.to` → `4kdownload.co` / `tikmate.io` / `igram.world` (404).

Güncel rota sayıları (Cobalt hariç taban sayılar): Instagram 11, **TikTok 10**, **X 10**, **Facebook 8**, **Threads 7**, Reddit 6, Douyin 6, **Pinterest 5**, Weibo 4, Streamable 3, **Vimeo 3**, **Twitch 3**, **Tumblr 3**, **Bilibili 3**, **SoundCloud 2**, **Snapchat 2**, **Loom 2**, **VK 2**; Bluesky resmî API akışıyla, Spotify YouTube eşleşmesiyle sürüyor.

## Aralık 2026 on üçüncü tur (12 Aralık 2026)

- **weibovideo.com (Weibo, Douyin):** `GET https://weibovideo.com/api/parse.php?url=<...>` basit JSON döndürüyor; `data.formats[]` (yükseklik/uzantı) ve `data.video_url`/`data.download_url` video için, `data.images[]` görseller için kullanılıyor. Anahtar, çerez, Turnstile yok. Canlı doğrulandı: Weibo `https://weibo.com/7827771738/N4xlMvjhI` → 67.087.577 baytlık `f.video.weibocdn.com` MP4 (720p, `ftypisom`), `weibovideo` sağlayıcısıyla; Douyin `https://www.douyin.com/video/6961737553342991651` → 6.281.768 baytlık `aweme.snssdk.com` MP4. Weibo'da `direct` sonrası, Douyin'de `direct` sonrası/snapdouyin öncesi eklendi. Aynı uç TikTok/X/Facebook/Reddit/Threads için güvenilir sonuç vermediği için yalnızca Weibo+Douyin'e bağlandı. Weibo/Douyin CDN'leri için `_stream` artık uygun `Referer` gönderiyor.
- **Diğer adaylar:** viddit.red Cloudflare Turnstile kapılı; redditsave.com mevcut rapidsave ailesi; threadsdownload.net/threadsdown.com/threadsdown.to basit anahtarsız uç değil; bskysave.com istemci tarafı; savemp4.red Cloudflare; ripsave/redv/threadsmate/skyvid ölü.

Güncel rota sayıları (Cobalt hariç taban sayılar): Instagram 11, TikTok 9, X 9, Facebook 7, Threads 6, Reddit 6, **Douyin 6**, **Weibo 4**, Streamable 3; Bluesky resmî API akışıyla, Spotify YouTube eşleşmesiyle sürüyor.

## Aralık 2026 on ikinci tur (12 Aralık 2026)

- **iiilab / weibo.iiilab.com (çoklu platform) elendi:** `POST https://webapi.iiilab.com/api/web/extract` JSON `{url, site}` çağrısı; `G-Timestamp` ve `G-Footer = MD5(url + site + timestamp + KEY)` imzası gerekiyor. Anahtar iki base64 parça olarak herkese açık JS paketinde (`JSnHKQfP` + `1IlzIQzs`). Weibo için gerçek imzalı `su27.net` proxy MP4 döndü (90,9 MB, `ftypisom`, 1080p varyant), Threads/Douyin/X yanıtları da alındı; ancak kısa denemeden sonra `400 {"code":"ShowSponsorAds","message":"..."}` günlük kota duvarı geldi ("yarın tekrar gelin"). SnapAny ile aynı sınıf (girişsiz ama kota/sponsor duvarlı) olduğu için rota eklenmedi.
- **Diğer adaylar:** `weibomiaopai.com` ana sayfası canlı ama eski `video.justyy.workers.dev` API'si 401 `Authentication Required`; ücretli API yönlendirmesi var. `dlpanda.com` yalnızca TikTok/Douyin destekliyor. `xiazaitool.com`/`savevideo.me`/`savethevideo.com`/`9xbuddy.com`/`fetch.tube` Weibo için sonuç vermedi veya desteklemiyor. Bluesky/Douyin tarafında yeni barındırılan anahtarsız uç bulunmadı.

Güncel rota sayıları (Cobalt hariç taban sayılar): Instagram 11, TikTok 9, X 9, Facebook 7, Threads 6, Reddit 6, Douyin 5, Weibo 3, Streamable 3; Bluesky resmî API akışıyla, Spotify YouTube eşleşmesiyle sürüyor.

## Aralık 2026 on birinci tur (12 Aralık 2026)

- **snapdouyin.com (Douyin):** Laravel formu; ana sayfadaki `_token` ile `POST /download` (`tool=video`, `language=en`, `url`) çağrılır, `Accept: application/json` yanıtı `data.downloads` altında doğrudan `douyinvod.com` MP4 bağlantıları verir. Ses parçaları atlanır; fotoğraf gönderilerinde `image` girdileri galeri olarak indirilir. Çerez/anahtar/Turnstile yok, düz `httpx` çalışıyor. SSR `direct` sonrası, TikDownloader öncesi rotaya eklendi. Canlı doğrulandı: `https://www.douyin.com/video/6961737553342991651` → 3.676.544 baytlık MP4, `ftypisom`. Hız sınırı var (`429`, "wait a minute"), bu yüzden yalnızca yedek rota.
- **Bluesky adayları elendi:** `bskydownloader.com`, `blueskydl.com` ve benzerleri tamamen istemci tarafı; `public.api.bsky.app` resmî API'sini çağırıp HLS segmentlerini tarayıcıda birleştiriyorlar. Botun resmî AppView akışıyla aynı kaynağı kullandıkları için yeni sağlayıcı sayılmadı. `blueskysave.com`/`bskyvideo.com` park edilmiş alanlar.
- **Douyin diğer adayları:** `douyindl.com` proof-of-work `/api/challenge` kapısı kullanıyor (bot için gereksiz karmaşıklık), `douyinvideodownloader.com` istemci tarafı üçüncü parti API çağırıyor, `douyindownloader.com` yönlendirme sayfası.
- **Threads adayları:** `savethreads.com`, `threadsdownload.com`, `threadsdownload.net` canlı görünüyor ancak hepsi form tabanlı ve doğrulanmış canlı Threads video örneği hâlâ yok; mevcut 6 rota yeterli olduğu için derinleştirilmedi.

Güncel rota sayıları (Cobalt hariç taban sayılar): Instagram 11, TikTok 9, X 9, Facebook 7, Threads 6, Reddit 6, **Douyin 5**, Weibo 3, Streamable 3; Bluesky resmî API akışıyla, Spotify YouTube eşleşmesiyle sürüyor.

## Aralık 2026 onuncu tur (12 Aralık 2026)

Bu tur **yeni bir Streamable rotası** kazandırdı ve geri kalan adayları kapattı.

- **streamabledl.com (Streamable):** `POST /api/streamable` ucuna gövde olarak düz JSON string (ör. `"o6xqa3"`) gönderilir; yanıt `result.files` dizisinde imzalı `cdn-cf-west/east.streamable.com` MP4 bağlantıları verir. Tam boy `mp4` tercih edilir, `mp4-mobile` yalnızca yedek olarak kullanılır. Çerez, anahtar ve Turnstile yok; düz `httpx` çalışıyor. Resmî `api.streamable.com` sonrası, `yt-dlp` öncesi rotaya eklendi (`streamabledl`). Canlı doğrulandı: `https://streamable.com/o6xqa3` → 82.608.844 baytlık MP4, `ftypisom` imzası, `download_media` üzerinden `streamabledl` sağlayıcısıyla.
- **SnapAny (api.snapany.com) elendi:** Çok platformlu (Weibo, Douyin, TikTok, Threads, X, Facebook…) Next.js sitesi. `v1/extract/post` ucu HMAC-SHA256 imzası istiyor: `G-Footer = HMAC(key, link + locale + timestamp)`, anahtar site JS paketinde açık. İmza doğru üretildiğinde Weibo ve Douyin için gerçek CDN medyası döndü, ancak birkaç istekten sonra `401 free_limit_exceeded` — "reached your free usage limit. Log in to get more". Giriş duvarlı kotalı SaaS olduğu için bot sağlayıcısı olamaz. (Keşif yöntemi: Wayback CDX ile `api.snapany.com/*` uçlarını bulmak, ardından JS demetinde imza algoritmasını çözmek.)
- **Cobalt topluluk örnekleri yeniden kontrol:** `api.cobalt.tools` → `error.api.auth.jwt.missing` (JWT zorunlu), `cobalt.canine.tools` → yalnızca statik ön yüz (POST 405), `cobalt.aeong.one` → Cloudflare 520. Self-hosted kararı değişmedi.
- **Spotify Music arama yedeği kapandı:** CLI üzerinden de `ytsearchmusic:`/`ytmsearch:` önekleri yok (`Unsupported url scheme`); `music.youtube.com/search` sayfası 29 giriş döndürse de süreler `None`. Düz `ytsearch` süre veriyor ve zaten kullanılıyor.
- **Alan adı taraması:** Weibo için 16, Streamable için 10, evrensel 20 aday yoklandı; canlı çıkanlar ya kotalı SaaS (SnapAny), ya aynı aile (SnapSave), ya da konu dışı (savefrom.net, 9xbuddy). Weibo adaylarının tamamı DNS'siz.

Güncel rota sayıları (Cobalt hariç taban sayılar): Instagram 11, TikTok 9, X 9, Facebook 7, Threads 6, Reddit 6, Douyin 4, Weibo 3, **Streamable 3**; Bluesky resmî API akışıyla, Spotify YouTube eşleşmesiyle sürüyor.

## YouTube seçimi

[Discord Components V2](https://discord.com/developers/docs/components/overview) düğmeleri Python tarafında [discord.py `LayoutView`](https://discordpy.readthedocs.io/en/stable/interactions/api.html#discord.ui.LayoutView) ile kuruldu. MP3, 360p, 720p ve 1080p seçenekleri bağlantıyı paylaşana gösterilir.

| Yol | Tür | Doğrulama |
| --- | --- | --- |
| [GenDownload](https://gendownload.com/api-docs) | Ücretsiz barındırılan web API | Kısa herkese açık örnekte MP3 (179.685 bayt) ve 360p MP4 (742.165 bayt) tam akıştan indirildi. Önceki bazı isteklerde geçici bağlantı hataları görüldü. |
| [Convert1s](https://hub.convert1s.com/) | Ücretsiz barındırılan web API | Asenkron dönüştürme işi açar ve tamamlanınca indirir; gerçek şarkı MP3 (2,8 MB) ve 720p MP4 doğrulandı. |
| [Cobalt](https://github.com/imputnet/cobalt/blob/main/api/README.md) | Açık kaynak, mevcut yerel API | YouTube.js tabanlı. Kısa herkese açık örnekte MP3 (305.708 bayt) ve 360p MP4 (742.287 bayt) gerçekten indirildi. |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Ücretsiz Python indiricisi | 12 Kasım'da Spotify parçasına eşlenen YouTube kaydı alternatif oynatıcı istemcisiyle 3,1 MB MP3 olarak indirildi; başka bağlantılarda 403 görülebilir. |

GenDownload farklı bir barındırma yedeğidir; çıkarıcı motorunun `yt-dlp`'den bağımsız olduğu doğrulanmadı. Cobalt, YouTube için `youtube.js` kullanır; bu iki yerel yol farklı çıkarıcı altyapılarıdır. Yeni paket kurulmadı.

| Yol | Platform | Bağımlılık | Kapsam / sınır |
| --- | --- | --- | --- |
| [gallery-dl](https://github.com/mikf/gallery-dl/blob/master/docs/supportedsites.md) | Beşi de | Python paketi | Özellikle fotoğraf ve galeriler; bazı gönderiler için çerez gerekebilir. |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md) | Beşi de | Python paketi, video birleştirmede FFmpeg | Video odaklı; platform değişikliklerine bağlı. |
| [Cobalt](https://github.com/imputnet/cobalt/blob/main/api/README.md) | Beşi de | Kendi API örneği | Instagram, TikTok ve X medyası; Facebook'ta herkese açık video, Reddit'te GIF/video. Kendi sunucunuz gerekir; genel API yok. |
| [Instaloader](https://instaloader.github.io/as-module.html) | Instagram | Python paketi | Gönderi/reel/fotoğraf/karusel; bazı içerikler oturum ister. |
| [FxTwitter API](https://github.com/FxEmbed/FxEmbed/blob/main/docs/specs/fxtwitter-openapi.json) | X | Genel API | Tweet görsel/video URL'leri ve kart verisi; üçüncü taraf API erişimine bağlı. |
| [Reddit gönderi JSON'u](https://www.reddit.com/dev/api/) | Reddit | Eski anonim `.json` yolu | Kodda son çare olarak durur; bu ortamda 403 verdiği için güvenilir sağlayıcı sayılmaz. |
| [TikWM API](https://github.com/krypton-byte/tiktok-downloader/blob/master/tiktok_downloader/tikwm.py) | TikTok | Üçüncü taraf genel API | Video ve fotoğraf slaytları; resmî TikTok API'si değil, değişebilir. |
| [Facebook herkese açık sayfa çıkarımı](https://github.com/amiolodev/viddown) | Facebook | Sayfa HTML'si | Genel video alanları ve Open Graph fotoğrafı; paylaşım/giriş yönlendirmelerinde kırılabilir. |
| [GenDownload](https://gendownload.com/api-docs) | TikTok, Instagram, Facebook, X | Anahtarsız barındırılan web API | Dört platformda örnek medya seçenekleri doğrulandı; TikTok örneğinde 3,36 MB MP4 dosyası geçici klasöre indirildi. Reddit yanıtı doğrulanamadı. |
| [VxTwitter API](https://github.com/Yamada-Factory/vxtwitter/blob/main/api.md) | X | Genel API | FxTwitter'dan ayrı JSON ve medya URL yolu; erişim değişebilir. |
| [you-get](https://github.com/soimort/you-get) | Instagram, X | Python paketi | Ayrı Python indiricisi; destek listesinde iki platform var, güncel post erişimi değişebilir. |
| [Social Media Downloader](https://github.com/Vette1123/social-media-downloader/blob/main/README.md) | Instagram, Facebook video, Reddit video | Anahtarsız barındırılan web API | `socialdownloader.space` örneği üzerinden Instagram karuseli 4/4 fotoğraf, Facebook ve Reddit videosu canlı indirildi. Birden çok dahili çıkarıcı kullanıyor; bazıları mevcut rotalarla aynı. |

## Ek platform yolları (12 Kasım 2026)

| Platform | Varsayılan yollar | Doğrulama ve sınır |
| --- | --- | --- |
| Reddit kısa `/s/` | [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift/blob/master/api/README.md); [PullPush](https://pullpush.io/) | Reddit [RSS desteğini 13 Kasım 2026'da bitireceğini duyurdu](https://www.reddit.com/r/modnews/comments/1xuj8jp/mod_monthly_your_november_2026_newsletter_is_here/); 28 Aralık 2026 denemesinde akış 404 döndü ve Atom yolu kaldırıldı. Arşiv yolları yeni gönderilerde gecikebilir ve canlı dosya testiyle doğrulanmadı. Tam kimlikli gönderilerde arşiv boşsa [yt-dlp](https://github.com/yt-dlp/yt-dlp), ardından [EmbedEZ](https://embedez.com/docs) (başlık, +18, metin) ve yalnız EmbedEZ metin vermezse [Microlink](https://microlink.io/docs/api/basics/rate-limit) kullanılır. 29 Aralık 2026'da EmbedEZ, yanıt verdiği 12 yazı gönderisinin 10'unda tam metni döndürdü; dış bağlantı gönderilerinde bağlanan sitenin tanıtımını döndürdüğü için o metin kullanılmaz. 28 Aralık 2026'da tek gönderide tam metin alındı; EmbedEZ'nin +18 etiketi yanıt veren 10 gönderide doğruydu. yt-dlp ve gallery-dl test bağlantısından 403 aldı. `/s/` bağlantıları Reddit'in yönlendirmesiyle, o engellenirse EmbedEZ aramasıyla asıl gönderiye çevrilir; 29 Aralık 2026'da bir paylaşım bağlantısından tam metin alındı. Tam gönderi ve +18 durumu doğrulanamazsa bot güvenlik nedeniyle Discord önizlemesini de göndermiyor. Reddit bu yüzden en iyi çaba platformudur. |
| [Threads](https://pypi.org/project/yt-dlp-threads/) | [threadsphotodownloader.com](https://threadsphotodownloader.com/) (`threadsdl`, normal gönderilerde çerezsiz ana yol); oturumlu açık gönderi sayfasının JSON verisi (`threads-page`: fotoğraf, video, karusel); `yt-dlp-threads` 0.1.0 video yedeği; [Social Media Downloader](https://github.com/Vette1123/social-media-downloader) web API; varsa `gallery-dl-rs` native | `/share/`, `/t/` ve `/s/` yalnızca geçerli bir Threads oturumu varken gerçek gönderiye yönleniyor; `COOKIE_FILE` ayarlandığında çözümleyici bu yönlendirmeyi takip eder. Normal gönderi bağlantıları `threadsdl` ile çerezsiz indirilebilir. Canlı doğrulandı: `/share/BAaTVei4V4` oturumla çözüldü; kanonik gönderilerde çerezsiz fotoğraf ve video alındı. |
| [Douyin](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md) | Anonim `ttwid` ile SSR `direct`; [weibovideo.com](https://weibovideo.com/) (`GET /api/parse.php`); [snapdouyin.com](https://snapdouyin.com/) (`POST /download`); TikDownloader/Savetik; `yt-dlp` | SSR yolu mobil UA + `Referer` ile filigransız MP4 verir. `weibovideo` canlı doğrulandı (6,28 MB MP4). `snapdouyin` canlı (3,68 MB MP4) ama hız sınırı nedeniyle yedek. |
| [Weibo](https://github.com/mikf/gallery-dl/blob/master/docs/supportedsites.md) | Misafir çerezli mobil sayfa direct; [weibovideo.com](https://weibovideo.com/) (GET /api/parse.php); gallery-dl; yt-dlp video | direct canlı 118 MB MP4 verdi; weibovideo canlı 67 MB MP4 (720p) verdi. playback_list içinden 720p seçilebiliyor. |
| [Streamable](https://streamable-support.zendesk.com/hc/en-us/articles/35415672400916-API-Documentation) | Resmî `/videos/{id}` API'si; [streamabledl.com](https://streamabledl.com/) (`POST /api/streamable`); `yt-dlp`; yerel Cobalt açıksa Cobalt | Resmî API örneğinde `200`, `mp4` ve `mp4-mobile` alanları canlı görüldü. `streamabledl` üzerinden 82,6 MB tam MP4 canlı indirildi (imzalı CloudFront bağlantısı). |
| [Spotify](https://developer.spotify.com/documentation/embeds/reference/oembed) | Herkese açık parça sayfası + YouTube ses sağlayıcıları | Başlık, sanatçı ve süreyle eşleşen tam YouTube kaydı MP3'e indiriliyor. Örnek parçada 3,1 MB MP3 doğrulandı. Spotify'ın korumalı ses akışı indirilmez; FLAC üretilmez. |

## İsteğe bağlı deneysel yol

[gallery-dl-rs](https://github.com/aagedal/gallery-dl-rs) beş platform için `--extractor native` modunda farklı bir Rust çıkarımı sunuyor. Proje kendi açıklamasında Instagram, Facebook ve X tarafını deneysel olarak işaretliyor. Derlenmiş programı `GALLERY_DL_RS_PATH` ile gösterirseniz bot son yedek olarak dener. **Varsayılan uyumluluk modu gallery-dl'yi çağırdığı için ayrı sağlayıcı sayılmıyor**; bot yalnızca `native` modunu kullanır.

## Her platformda kaç rota var?

Sayılar `media_bot/download.py` içindeki `provider_order()` fonksiyonundan çıkar. Kurulumunuza göre güncel listeyi görmek için:

```powershell
.\.venv\Scripts\python.exe -c "from media_bot.download import provider_order; platforms=('instagram','tiktok','facebook','x','reddit','threads','douyin','weibo','streamable','pinterest','vimeo','twitch','soundcloud','tumblr','snapchat','loom','vk','bilibili'); [print(p, len(provider_order(p)), len(provider_order(p, cobalt_enabled=True)), ', '.join(provider_order(p, cobalt_enabled=True))) for p in platforms]"
```

Her satır sırasıyla platformu, Cobalt kapalı/açık rota sayısını ve Cobalt açık rotaları verir. `GALLERY_DL_RS_PATH` ayarlanmışsa `gallery_rs_enabled=True` ile tekrar çalıştırın. Bunlar eşit kapsamlı veya tamamen bağımsız motorlar değildir. GenDownload uzak sunucusu `yt-dlp` ile aynı çıkarıcıyı kullanıyor olabilir. Gizli veya izin isteyen gönderilere hiçbir yedek garanti vermez.

## Yeni adayların kontrolü (12 Kasım 2026)

- [Vette1123/social-media-downloader](https://github.com/Vette1123/social-media-downloader/blob/main/README.md) gerçek, MIT lisanslı bir proje. Barındırılan örneğin `/api/download` yanıtını ve `/api/image`, `/api/video` dosya akışlarını ayrı ayrı denedim. Instagram örneğinde dört fotoğrafın tamamı yaklaşık 2,5 saniyede indi; Facebook ve Reddit video örnekleri de tam indirildi. Bu üç platforma yedek rota eklendi. Facebook'ta yalnızca video URL'lerinde kullanılıyor; fotoğraf albümünü tek videoya düşürmemeli. TikTok'ta JSON bağlantısı dönmesine karşın gerçek video proxy'si 502 verdi; bu yüzden varsayılan TikTok rotası sayılmıyor. X yolu da mevcut VxTwitter ve Cobalt yollarıyla örtüştüğü ve karma görsel setini doğrulamadığım için eklenmedi. Uzak örnek süre ve erişim sınırları koyabilir.
- `risunCode/api-xtfetch` deposu GitHub'da 404 döndü; belgelenen playground ucu veya lisansı doğrulanamadı. Çalışan URL olmadan sağlayıcı olarak eklenmedi.
- `on_message` akışı Discord etkileşimi değildir; üç saniyelik `defer()` kuralı burada uygulanmaz. YouTube seçim düğmesinin callback'i zaten hemen `defer()` ediyor. İlk üç sağlayıcı yarışı başarısız/iptal edilen işleri durduruyor. Dosya akışı `Content-Length` sınırı varsa büyük dosyayı indirmeden reddediyor; ayrıca `HEAD` turu eklenmedi. Bütün sağlayıcıları 8-10 saniyede kesmek büyük video ve galerileri eksik bırakabileceği için mevcut aktarım süreleri korundu. Devre kesici sağlayıcı + platform bazında art arda üç zaman aşımı, TLS/bağlantı veya 5xx hatasında 150 saniye açılır. Süre bitince yalnızca bir deneme geçer. 403, 404, 429 ve gizli/giriş isteyen gönderiler sağlayıcı arızası sayılmaz. Durum bot süreci belleğindedir; yeniden başlatınca sıfırlanır.

### Ek web ve kütüphane adayları

- [FastSaver](https://api.fastsaver.io/) ücretsiz başlangıç için 1.000 kredi veriyor; resmî sayfası bunu aylık yenilenen ücretsiz kota olarak açıklamıyor. API anahtarı şart, çağrılar kredi tüketiyor. Kalıcı anahtarsız sağlayıcı koşuluna uymuyor.
- [EXAPI / Execross](https://execross.com/resources/api) resmî sayfasında anahtarlı ücretsiz katman için saatte 60, ayda 500 istek yazıyor. 100 ms iddiası gerçek dosya akışı veya galeri bütünlüğü testi değil. Anahtar olmadan canlı doğrulanamadı; varsayılan zincire eklenmedi.
- [Apify Ultra-Fast Social Media Downloader](https://apify.com/rover-omniscraper/media-downloader-actor) sonuç başına ücretli; kendi açıklamasına göre içinde Cobalt çalıştırıyor. Mevcut Cobalt'tan bağımsız motor sayılmaz.
- [TikHub](https://tikhub.io/pricing) kayıtla yaklaşık 50 deneme isteği veriyor, sonrasında kullanım başına ücretli. [RedFox SDK](https://github.com/redfox-data/redfox-python-sdk) API anahtarıyla çalışan veri hizmetinin istemcisi; ücretsiz ve sınırsız medya sağlayıcısı olduğu doğrulanmadı.
- [Qivaryn](https://pypi.org/project/qivaryn-engine/) gerçekten kendi Instagram, TikTok, YouTube ve Facebook çıkarıcılarını kullandığını ve `yt-dlp` gerektirmediğini belgeliyor. Bu listedeki gerçek bağımsız motor adayı; ancak yeni yerel paket ve bazı akışlar için FFmpeg gerektiriyor, karusel ve hız canlı test edilmedi. Kullanıcının daha fazla yerel kurulum istememe tercihi nedeniyle kurulmadı veya rota sayılmadı. Lisansı özel atıf koşullu.
- [Elengrab](https://github.com/neosy/elengrab) 1.000+ site kapsamını `yt-dlp` çıkarıcılarından alıyor; ek bağımsız provider değil. `socdl` ve `ytconv` de mevcut `yt-dlp`/`gallery-dl` motorlarına arayüz sunuyor. Aramada bulunan `socdl` deposu doğrudan açıldığında 404 döndüğü için ayrıca doğrulanamadı.
- [JIRO](https://github.com/DevAnimecx/jiro) arama ve Markdown sayfa kazıma projesi. Sosyal gönderi kazıma araçları kendi README'sindeki Pro katmanında; ücretsiz tam medya indirme yedeği değil.

### Reddit topluluğu ve Qivaryn kaynak kodu (12 Kasım 2026)

- [r/DataHoarder](https://www.reddit.com/r/DataHoarder/comments/1lcuzu9/social_media_downloading_alternatives/) ve [r/selfhosted](https://www.reddit.com/r/selfhosted/comments/1diwdxk) yorumlarında `gallery-dl`, `yt-dlp`, JDownloader, Cobalt ve Downr sık geçiyor. Bunlar bağımsız hız ölçümleri değil; çoğu, tekil bağlantı veya profil toplu indirme deneyimi. Botun ilk üç sağlayıcı yarışına yeni kanıtlanmış API sağlamıyor.
- [Downr](https://github.com/downr) ücretsiz web arayüzü sunuyor, ancak kendi GitHub açıklaması web uygulamasının kapalı kaynak olduğunu söylüyor. Belgelenmiş geliştirici API'si bulunamadı; kullanıcı yorumundaki "hızlı" ifadesi bot entegrasyonu için yeterli değil. ReelPluck da kullanıcıların önerdiği Instagram sitesi, fakat açık API ve tam karusel çıkışı doğrulanmadı.
- [Qivaryn kaynak kodu](https://github.com/usamanadim/qivaryn-engine) 16 Ekim 2026'da açılmış; 12 Kasım'daki GitHub verisinde 0 yıldız, 0 fork ve açık issue yok. `pyproject.toml` 0.2.5 sürümünü, `requests`, `click`, `tqdm` bağımlılıklarını ve özel atıf lisansını gösteriyor. Instagram kodu web/mobile JSON, HTML ve Open Graph yollarını; TikTok kodu mobil sayfa ve içerik API'sini; Facebook kodu sayfa içindeki video URL'lerini; YouTube kodu InnerTube istemcilerini kullanıyor. `yt-dlp` sarmalayıcısı değil, ancak botun mevcut doğrudan çıkarım yollarıyla aynı platform uçlarına temas ediyor. YouTube şifreli akışları JavaScript çözücüsü olmadan destekleyemediği kendi kaynak kodunda yazıyor. Reddit/X desteği yok. Henüz canlı dosya ve hız testi yapılmadığından rota sayısına eklenmedi.

## Ek sağlayıcı doğrulamaları (12 Kasım 2026)

Kaynak kodları incelenerek anahtarsız dört web yedeği eklendi. Yükseltilmiş komut ortamında örnek herkese açık gönderilerle gerçek medya indirmesi doğrulandı. InDown Instagram karuselinde dört fotoğrafın tamamını, reels'te videoyu; TikTokIO ve btch TikTok videosunu; RapidSave Reddit videosunu indirdi. btch'nin Instagram ve Facebook örnekleri zaman aşımına uğradığı için o iki platformda varsayılan sıraya konmadı. Sağlayıcı adı bot logunda görünür.

| Yeni rota | Platform / kapsam | Kaynak | Durum |
| --- | --- | --- | --- |
| Instagram embed | Instagram reel, /tv/ videosu, fotoğraf ve karusel gönderileri | Instagram'ın `/reel|p|tv/{code}/embed/` sayfası | `contextJSON` içindeki `shortcode_media` ve `edge_sidecar_to_children` okunur; karuselde tüm slaytlar sırayla alınır. Kısa/bot User-Agent ile giriş duvarı atlanıyor; tam tarayıcı UA'sında sayfa login duvarı döndürüyor. Tek bir slaytın URL'si bile eksikse albüm başarısız sayılır. |
| Threads Downloader | Threads video, fotoğraf ve karusel | [threadsphotodownloader.com](https://threadsphotodownloader.com/) `/download` formu | Normal gönderi bağlantılarında çerezsiz ilk yoldur. Form token'ı alınıp gönderi POST ediliyor, `/download/{job}/status` medya listesi verene kadar yoklanıyor. Sitenin proxy adresi (`cdn.threadsphotodownloader.com/{host}/{path}`) orijinal Instagram CDN adresine çevrilip dosya doğrudan oradan akıtılıyor; kalite tam boy. Site yazarın profil resmini de "Threads media" olarak listeliyor; `-19` / `t1.*-9` avatar yolları eleniyor. Çerez varsa `threads-page` oturumlu yedek olarak kalır. 13 Kasım canlı testinde `/share/BAaTVei4V4` oturumla iki görsele çözüldü; kanonik örneklerde çerezsiz fotoğraf ve video alındı. |
| InDown | Instagram post, reel, karusel, hikâye ve öne çıkan (öne çıkanları desteklemiyor) | [Scrapr InDown kodu](https://github.com/coflyn/scrapr/blob/main/lib/instagram/indown/index.js) | `api/ajaxSearch` yanıtındaki tüm medya öğeleri okunuyor; aynı karttaki kapak görseli videonun yanında eleniyor. Eksik aktarım başarısız sayılıyor. Hızlı olduğu, karuseli ve hikâyeleri tam verdiği için ilk yarış grubunda; hikâyelerde ilk denenen rota. |
| TikTokIO | TikTok video ve fotoğraf slaytları | [Scrapr TikTokIO kodu](https://github.com/coflyn/scrapr/blob/main/lib/tiktok/tiktokio/index.js) | Video varyantından biri veya slayttaki tüm fotoğraflar alınıyor. |
| RapidSave | Reddit videosu, birleşik sesli akış | [Scrapr RapidSave kodu](https://github.com/coflyn/scrapr/blob/main/lib/reddit/rapidsave/index.js) | Fotoğraf galerisi yolu olarak kullanılmıyor. |
| btch-downloader-api açık demosu | TikTok video | [API belgeleri](https://github.com/boy-offi9-inc/btch-downloader-api#api-reference) | JSON sonucu ve sunucunun korumalı `/api/fetch-media` akışıyla 10,9 MB video indirildi. Instagram/Facebook zaman aşımına uğradı; fotoğraf albümlerine uygulanmıyor. |

### Hikâyeler ve öne çıkanlar: InDown + indown.io (14 Kasım 2026, güncel davranış)

Hikâye bağlantıları önce mevcut **InDown** (`indown.net`) rotasıyla çözülüyor. `api/ajaxSearch` yanıtındaki her medya kartı hem kapak görselini hem videoyu listeliyordu; `_indown_urls` artık aynı kartta video varsa yalnızca videoyu alıyor, böylece 10 hikâye 10 dosya olarak iniyor (önceden 20 dosya: video + kapak). `/stories/{kullanıcı}/{id}/` tek hikâyeyi, `/stories/{kullanıcı}/` o anki tüm hikâyeleri veriyor. Bu yolda gözlenen bir kota yok.

Öne çıkanlar ve InDown'ın başarısız olduğu hikâyeler için [indown.io](https://indown.io/) anahtarsız görüntüleyicisi kullanılıyor: bağlantı `POST /download` formuna gönderiliyor, sonuç sayfası Instagram CDN adreslerini (`scontent-*.cdninstagram.com`, `instagram.*.fbcdn.net`) doğrudan listeliyor. Token ve oturum çerezi sitenin kendi formundan alınıyor; bot hiçbir Instagram çerezi göndermiyor. Aynı highlight tekrarlarında bot disk önbelleği ve eşzamanlı istek birleştirme (single-flight) kullanır; kullanıcı başı saatlik/günlük limitler ve kalan süreli kota mesajları uygulanır. Ayarlar `.env` ile yapılandırılabilir (`HIGHLIGHT_CACHE_TTL_HOURS`, `HIGHLIGHT_CACHE_MAX_MB`, `HIGHLIGHT_HOURLY_LIMIT`, `HIGHLIGHT_DAILY_LIMIT`).

Site Cloudflare arkasında ve düz `httpx` TLS parmak izini 403 ile engelliyor. Bu yüzden `media_bot/indownio.py` sayfa isteklerini `curl_cffi` (Chrome taklidi) ile, medya akışını normal `httpx` ile yapıyor. `curl_cffi` yalnızca bir pip bağımlılığı; tarayıcı, Node veya ayrı sunucu gerekmiyor.

**Kota:** indown.io IP başına saatte 20 form isteği kabul ediyor ("You can download maximum 20 times in an hour"). Sınır aşıldığında sonuç sayfası medya yerine "Too many requests" penceresi döndürüyor; bot bunu ayırt edip diğer sağlayıcılara geçiyor. Lokal token-bucket durumu kayan pencere tahminidir ve servis yanıtıyla yeniden senkronize olur. Hikâyeler normalde InDown'dan geldiği için kotayı çoğunlukla öne çıkan bağlantıları tüketir. Sağlık kontrolü (natgeo highlight, indirmesiz resolve) periyodik ve opsiyoneldir; reserve yetersizse `skipped` olarak kaydedilir, gerçek kota aşımı `quota` sayılır. `!metrics` / `media_bot.provider_metrics` ile özet görülebilir. Ayrıca aynı URL için kısa süreli genel medya önbelleği (platform+URL+çerez durumu) tekrar indirmeleri azaltabilir.

Canlı testler (14 Kasım 2026): `@natgeo` tek hikâye bağlantısı InDown ile 839 KB MP4 olarak indirildi ve hesabın diğer hikâyeleri gelmedi; çıplak `/stories/natgeo/` 10 video, `/stories/nasa/` 1 fotoğraf verdi. Aynı hikâye indown.io formunda da 839 KB MP4 döndürdü ve `ig_cache_key` ile tek hikâyeye indirgendi. `Dfk9rkrD33b` karusel gönderisi altı fotoğrafın tamamıyla alındı. Öne çıkan formu sahte bir kimlikle "Highlights not found" yanıtı veriyor; gerçek bir öne çıkan bağlantısıyla canlı dosya testi kullanıcı tarafından yapılmalı (InDown öne çıkanları desteklemiyor).

Diğer öneriler:

- [SnapSave](https://github.com/coflyn/scrapr/blob/main/README.md) kendi API'si belgelenmeyen, paketlenmiş JavaScript çıktısı çözümlenen bir site. Canlı yanıt doğrulanmadan varsayılan bot rotasına alınmadı. `snapsave-media-downloader` paketinin TikTok/X yolları da ayrı web sitelerine gidiyor; dört platform için tek bağımsız motor olarak sayılmamalı.
- [SSSTik/SnapTik](https://github.com/coflyn/scrapr/blob/main/README.md) ek TikTok seçenekleri, ancak bu ortamda canlı dosya testi mümkün olmadığından varsayılan rotaya alınmadı. Önce eklenen TikTokIO fotoğraf slaytı da destekliyor.
- [fdown](https://github.com/coflyn/scrapr/blob/main/README.md) Chrome/Puppeteer gerektiriyor. [Instagram Direct Media URL Extractor](https://github.com/mustafachyi/Instagram-Direct-Media-URL-Extractor) ayrı sunucu/proxy gerektiriyor. Kullanıcının yerel kurulum istememe tercihine uymuyorlar.
- [redvid](https://github.com/elmoiv/redvid) Reddit videosuna odaklı yerel Python aracı; RapidSave ve mevcut yollar varken yeni kurulum yapılmadı.
- [rahad-all-downloader](https://pypi.org/project/rahad-all-downloader/) TikWM ve VxTwitter gibi mevcut yolları sarmalıyor; tek başına bağımsız sağlayıcı değil. `teamdev-aio` için doğrulanabilir resmî paket/kaynak bulunamadı.
- [MediaFetch](https://github.com/lukedunsmoto/mediafetch) yt-dlp arayüzü. [FileShot API](https://fileshot.io/api-docs) indirme çıkarıcısı değil dosya paylaşımı API'si; ayrıca ücretli Creator katmanı ve anahtar istiyor. [VidFetch](https://www.vidfetch.dev/) ayda 1 GB ücretsiz, sonrası ücretli. [Video Download API](https://videodownloadapi.com/pricing) 30 günde 10 dakika ücretsiz; dolayısıyla sınırsız ücretsiz yedek değiller.

### Hesap ve sunucu gerektiren adaylar

- [scrapeMM](https://pypi.org/project/scrapeMM/) gerçekten açık kaynak ve metin, görsel, video içeren çıktı üretiyor. Ancak istemci paketi tek başına indirmiyor: Docker sunucusu, Chromium, Firecrawl ve bazı kaynaklar için ek sırlar/servisler gerekiyor. Genel video çıkarımı yt-dlp de kullanıyor. Hız ve yerel kurulum tercihleri nedeniyle bu bota eklenmedi; kendi sunucusunu çalıştırmak API kesintisi veya platform sınırlarını sıfırlamıyor.
- [saveapi](https://saveapi.org/en/docs/) hesap/API anahtarı ve başlangıçta 1.000 kredi istiyor; başarılı indirme kredi tüketiyor. [TrueScrape](https://truescrape.com/pricing) ücretsiz 1.000 krediyi yalnızca bir kez veriyor. [ScrapeCreators](https://scrapecreators.com/) 100 başlangıç kredisi veriyor, sonrası kredi satın alma modeli. Kullanıcının kalıcı ücretsiz ve anahtarsız sağlayıcı koşuluna uymuyorlar.
- [Apify X Media Scraper](https://apify.com/feedminer/x-media-scraper) Apify hesabı ve ücretli sonuç modeli gerektiriyor. Tweet metni ve medya zaten botun X akışında ayrı çekiliyor; mevcut kart çizimi ve indirme zincirine yeni zorunlu hesap eklenmedi.
- `btch-downloader-api` ve `gallery-dl` mevcut listede zaten değerlendirildi. btch TikTok videosunda canlı doğrulandı; Instagram/Facebook örnekleri zaman aşımına uğradı. `gallery-dl` fotoğraf ve karusel yedeği olarak kalıyor.

### Metadata yedeği ve FxEmbed

- [FxEmbed](https://github.com/FxEmbed/FxEmbed/blob/main/README.md) Cloudflare Worker olarak veya Docker içindeki yerel Wrangler çalıştırıcısıyla barındırılabiliyor. Ancak kendi örneğini açmak platformun erişim sınırlarını veya Cloudflare kota/kesinti riskini kaldırmaz; ayrıca hesap/deploy ayarı ister. Bot şimdiden X Syndication, VxTwitter ve FxTwitter'ı tweet metni/kartı için deniyor. Medyasız X gönderisi koyu kart olarak iletiliyor.
- Genel Open Graph yedeği eklendi: tüm medya sağlayıcıları başarısız olursa açıklama, `og:title`, `og:description` ve güvenilir platform CDN'inden `og:image` varsa kaynak düğmeli Discord embed'i gönderiliyor. Metin uzun olduğunda tümü birden fazla embed'e bölünüyor. Canlı Facebook `share/p` örneğinde üç alan da geldi; örnek Instagram reels sayfasında dışarıdan metadata alınamadı. Bu yol yalnızca sayfanın herkese açık metadata sunduğu durumda içerik verir.
- Reddit'in anonim `.json` yolu canlı denemede yanıt vermedi. Kodda medya için son çare olsa da güvenilir yol sayılmıyor. Gönderi metni için yalnızca arşiv denemeleri var; gönderi ve +18 durumu doğrulanamazsa güvenlik kapısı Open Graph/Discord önizlemesini göndermiyor.

## Ücretsiz web servisleri araştırması (11 Kasım 2026)

- [AllDL](https://ahm7xmakki.com/alldl) beş platform için anahtarsız API belgeliyor; ancak eski `/api/alldl` bugün JSON yerine taşınma sayfası döndürdü. Yeni `freeapi.pro` adresine canlı bağlantı kurulamadı. Bu yüzden çalışan rota olarak eklenmedi.
- [WeirdDL](https://weirddl.sbs/) X ve Instagram için anahtarsız `/api/info` belgeliyor. Kendi örnek X bağlantısında `extract_failed` yanıtı alındı; örnek Instagram bağlantısına bağlantı kurulamadı. Çalışan rota sayılmadı.
- [curl-x](https://www.curl-x.com/) beş platformun tamamını desteklediğini belirten ücretsiz bir web sitesi sunuyor. Belgelenmiş geliştirici API'si bulunamadı ve sayfadaki kaynak kod bağlantısı 404 döndürdü. Bot entegrasyonuna alınmadı.
- [Cobalt](https://github.com/imputnet/cobalt/blob/main/docs/api.md) açık kaynak bir web API'sidir. Resmî belgeleri, genel örneklerinin başka projelerce izinsiz kullanılmamasını söylüyor; bu nedenle mevcut yerel örnek korunuyor. [Topluluk örnekleri dizini](https://cobalt.directory/) var, ancak örnek sahibinin bot erişimine izin verdiği doğrulanmadan otomatik kullanılmıyor.
- [GenDownload](https://gendownload.com/api-docs) anahtarsız API'si TikTok, Instagram, Facebook ve X'te canlı JSON medya seçenekleri döndürdü; TikTok örneğinde 3,36 MB MP4 dosyası geçici klasöre indirildi. Reddit isteğinde ağ hatası alındığı için o platforma bağlanmadı. Hizmetin kendi altyapısının ve çıkarıcılarının ayrıntıları yayımlanmadığı için motor bağımsızlığı bilinmiyor.
- [RapidSave](https://rapidsave.com/) için 11 Kasım'da belgelenmiş bot API'si bulunamamıştı. Daha sonra [Scrapr RapidSave çıkarım yolu](https://github.com/coflyn/scrapr/blob/main/lib/reddit/rapidsave/index.js) incelenip Reddit video yedeği olarak eklendi; bugünkü rota listesi bu yeni durumu gösterir.
- [Satoru web API](https://www.npmjs.com/package/%40satorufx/mediadownloader) anahtarsız, 100 istek penceresi olduğunu belirtiyor; yayımlanmış istemcide `GET /api/downallv2?url=...` çağrısı görüldü. Instagram ve TikTok örneklerinde JSON yanıtı alındı, ancak tekrar denemelerde TLS hataları ve zaman aşımı yaşandı; beş platform için kararlı medya akışı doğrulanmadığından varsayılan yola eklenmedi.
- [SaveDock](https://savedock.pro/mcp-server/) Facebook, Instagram, TikTok ve X için anahtarsız barındırılan MCP/REST hizmeti sunuyor; ücretsiz MCP sınırı IP başına saatte 10 video. Kendi açıklamasına göre çıkarıcı motoru `yt-dlp`; fotoğraf/galeri kapsamı da sınırlı. Mevcut yerel `yt-dlp` ile aynı motoru kullandığından ayrı çıkarıcı sayılmadı.
- [DL Reddit](https://github.com/Lachee/reddit-download/) açık kaynak kodlu ve herkese açık web örneği sunuyor; bu ortamdan örnek gönderiye bağlantı zaman aşımına uğradı. Belgelenmiş bot API'si doğrulanamadığından eklenmedi. Projenin açıklamasına göre kendi sunucusu Reddit OAuth hesabı kullanıyor.
- [Reddit'in geçiş takvimine](https://www.reddit.com/r/redditdev/comments/1wubcvf/moving_data_api_apps_to_the_developer_platform/) göre yeni public API erişim talepleri 31 Ekim 2026'da durdu; kayıtlı olmayanların erişimi 12 Ocak 2027'den itibaren kaldırılacak, kalan public erişim Mart 2027'de sona erecek. Yalnızca kayıt olmak kalıcı erişim sağlamıyor.
- Botun anahtarsız web yolları FxTwitter/VxTwitter, TikWM, GenDownload, InDown, TikTokIO, RapidSave, btch ve Social Media Downloader gibi farklı servisleri içerir. Etkin rota listesi için yukarıdaki `provider_order()` komutunu kullanın; Reddit'in anonim JSON'u güvenilir yedek sayılmaz.

## İncelenip varsayılan yola alınmayanlar

- [Apify](https://github.com/apify/apify-mcp-server): platformlar için çok sayıda Actor mevcut, ancak hesap/anahtar ve kullanım ücreti gerektirir; Actor çıktıları ve medya lisansları farklıdır.
- [SocialCrawl](https://www.socialcrawl.dev/docs/api-reference): beş platformun gönderi verileri için kapsamlı bir API; medya dosyası indirme ürünü olarak belgelenmediği ve anahtar/kredi gerektirdiği için indirme sağlayıcısı sayılmadı.
- [FastSaver](https://fastsaver.io/blog/fastsaver-api-getting-started): sınırlı ücretsiz kredi sonrası ücretli olduğu için kullanıcının yalnızca ücretsiz servis tercihine uymuyor.
- [Lux](https://github.com/iawia002/lux): yerel Go programı; web API'si değil ve yayımlanmış ikilisi eski. Kurulumu ve entegrasyonu kaldırıldı.
- `gallery-dl-rs` uyumluluk modu: doğrudan `gallery-dl` çağırır; bağımsız yedek değildir.
- `yt-dlp` kullanan diğer “downloader” web siteleri ve botlar: farklı arayüz sunsalar da aynı çıkarıcı başarısızsa genellikle aynı yerde kırılır.
