# Anatomical Topology: teknik tasarım

Durum: Faz 3 yazıldı: sleeve, uçlarının yanındaki açık loop'lara bağlanır (`geometry/anatomy_join.py`). Sırada karar noktası var (Faz 4). İlk hedef yalnızca Elbow.

**Bilgi etiketleri**

- **[Ölçüldü]**: Blender 5.3.1'de arka planda, atılabilir deney betikleriyle denendi. Hangi veriyle denendiği yanında yazar. Gerçek karakter taraması ve Blender 4.2 denenmedi.
- **[Kod]**: RetopoQuick kaynağında okundu.
- **[Doküman]**: Projenin milestone notlarında yazıyor.
- **[Varsayım]**: Henüz doğrulanmadı. Tümü Bölüm 13'te listelenir.

## 0. Kararların özeti

| Konu | Karar | Ana neden |
|---|---|---|
| Üretim yöntemi | Uzuv kesit halkaları + kural tabanlı ek loop'lar | Halka hizalama, kesit ve kutup desenleri projede zaten var |
| Dirsek deseni | N sütun, F satır, dış yayda +2p satır | Uç halkalar değişmez, sonuç tamamen quad **[Ölçüldü]** |
| Yön bulma | Normal yalnızca bir eksen verir; uzuv ekseni kesitlerden bulunur | Tek normal, uzvun ne yöne gittiğini söylemez |
| Yüzeye oturtma | Halka vertex'leri düzlem kesitinden, ara vertex'ler en yakın noktadan | Karşı duvara veya komşu uzva sıçramayı azaltır |
| Bağlantı | `connect_rows`, tek sayı farkında açık uyarı | Quad parite kuralı aşılamaz |
| Widget | Native `GizmoGroup` + tutamaç başına bir modal operator | Hazır tıklama önceliği ve sürükleme başına bir undo adımı |
| Library | Mevcut alt-orta ayar çubuğunun ilk ayar grubu | O alan zaten bu çubuğun; ikinci bir bar çakışır |
| Genişletme | Tip başına bir kayıt, generator'lar aile bazında | On anatomik bölge üç geometri ailesine iner |

## 1. Ürün konseptinin teknik değerlendirmesi

Fikir uygulanabilir. En güçlü tarafı, işin zor parçalarının RetopoQuick'te hazır olmasıdır. Brief'te üç noktanın düzeltilmesi gerekir:

1. **Face normal tek başına yeterli değil.** Normal tek bir yön verir; o yön etrafındaki dönüş belirsiz kalır. Uzuv ekseni ayrıca hesaplanmalıdır (Bölüm 5).
2. **Dirsek düzlemsel bir yama değil, bir tüptür.** Widget yüzeyde değil uzvun içinde durmalıdır. Seçilen face yalnızca başlangıç ipucudur.
3. **Dirsekte "Width" serbest bir parametre değildir.** Genişliği yüzey belirler. Yerine dış yay genişliği (`Outer Arc`) ve yüzey ofseti gelir.

### Hazır mesh mi, procedural mı?

| Yöntem | Artı | Eksi | Karar |
|---|---|---|---|
| Hazır mesh + shrinkwrap | Hızlı yazılır | Sabit vertex sayısı, komşuya uymaz, bükülmüş uzuvda kayar | Hayır |
| Hazır mesh + parametrik deformasyon | Karmaşık desenler elle çizilebilir | Yoğunluk değişince desen bozulur | Dirsekte hayır; göz ve ağızda tekrar değerlendirilir |
| **Kural tabanlı üretim** | Yoğunluk, bağlantı ve yüzey aynı veriden türetilir | Her aile için bir algoritma gerekir | **Evet** |
| Genel field-aligned quad remesh | Her şekle uygulanır | Loop yerleri öngörülemez, Python'da ağır | Hayır |

Sabit olan tek şey bağlantı kuralıdır. Koordinatlar her seferinde widget ve yüzeyden hesaplanır.

### Üç geometri ailesi

| Aile | Tipler | Temel yapı |
|---|---|---|
| Sleeve | Elbow, Knee, Wrist, Ankle, Neck, parmak | Eksen boyunca halkalar + kısmi ek loop |
| Radial | Eye, Mouth | İç sınırdan dışa eş merkezli halkalar |
| Junction | Shoulder, Hip, Hand | Üç veya daha çok açık sınırın birleşimi |

Knee, Elbow'un ayna benzeridir; diz kapağı loop'u ek bir desendir. Junction en zor ailedir ve en sona bırakılmalıdır.

### Gerçekçi olmayan beklentiler

- Anatomik bölgeyi geometriden otomatik tanımak. Tipi sanatçı seçer.
- Üst kol ile ön kolu kesin olarak ayırmak. Tahmin edilir, `Flip` ile düzeltilir.
- Her sınır çiftinde yalnızca quad. Toplam kenar sayısı tekse bu matematiksel olarak imkânsızdır.
- Bitişik yüzeylerde (kol gövdeye yapışık) kesiti güvenle ayırmak.
- "Doğru" tek bir dirsek topolojisi. Kaynaklar ek loop'un iç mi dış tarafa mı konacağında anlaşamıyor. Bu yüzden taraf bir parametredir.

## 2. Kullanıcı workflow'u

```mermaid
flowchart LR
  A[Aracı aç] --> B[Elbow seç]
  B --> C[Yüzeye tıkla veya face seçimini kullan]
  C --> D[Widget ve preview]
  D --> E[Tutamaç ve parametreler]
  E --> D
  D --> F{Geçerli mi?}
  F -- hayır --> E
  F -- evet --> G[Commit]
  D --> H[Cancel]
```

**High-poly face seçimi kısıtı:** Edit Mode'da yalnızca edit edilen nesnenin face'leri seçilebilir. High-poly ayrı bir nesne olduğu için normal seçim ona uygulanamaz. İki giriş desteklenir:

| Giriş | Nasıl çalışır |
|---|---|
| Retopo mesh'inde seçili face'ler | Native Blender seçimi. Merkezler high-poly'ye izdüşürülür. |
| High-poly'ye tıklama | Raycast ile yüzey noktası alınır. Shift + tık ek örnek ekler. Ctrl + tık yeni bir eklem seçer. Retopo mesh'indeki face'e tıklama onu seçer. |

- Seçim, Enter veya `From Selection` ile kullanılır; araç açılınca kendiliğinden kurulmaz. Seçim yoksa araç yüzeye tıklama bekler.
- High-poly'yi Edit Mode'a sokmak reddedildi: milyon face'lik mesh'te ağırdır ve kaynak nesneyi değiştirme riski taşır.

| Girdi | İşlem |
|---|---|
| Tutamaç sürükleme | Widget'ı düzenler |
| Alt + Wheel | Halka sayısı (Contour ile aynı) |
| Shift + Wheel | Çevre segment sayısı (Contour ile aynı) |
| Enter | Commit; widget yoksa seçili face'lerden kurar |
| Esc | Sürüklemeyi, yoksa widget'ı iptal eder |

## 3. Topology Library tasarımı

Alt-orta bölgede şu anda `ui/tool_bar.py` var **[Kod]**. Aktif aracın `HEADER` ayarlarını ikon, sayı ve toggle olarak çizer; dar ekranda satıra böler.

| Seçenek | Değerlendirme |
|---|---|
| Ayrı bir gizmo bar | Aynı alanda çakışır; yerleşim ve tıklama kodu ikinci kez yazılır |
| Pie menu | Kalıcı görünmez, brief'e uymaz |
| **Mevcut bar'da bir enum** | İkon seçimi, tooltip ve satıra bölme hazır; bar mimarisi değişmez |

- Bar sırası: **[tip ikonları] | Rings | Segments | Extra Loops**.
- Library yalnızca kayıtlı tipleri gösterir. Prototipte tek ikon Elbow'dur; çalışmayan ikon konmaz.
- Commit, Cancel ve Flip, Properties panelindeki aksiyon satırındadır (Contour'un `Apply` satırı gibi).
- Aynı ikona yeniden basmanın widget'ı yeniden kurması istenirse property update davranışı Faz 2'de denenir.

## 4. Widget Framework mimarisi

### Tutamaç teknolojisi

| Seçenek | Artı | Eksi |
|---|---|---|
| Tümü modal operator + GPU çizim | Tam kontrol | Hit-test ve hover elle yazılır |
| Hazır gizmo + `target_set_handler` | En az kod | Sürüklemenin bittiği bildirilmez; undo davranışı dokümante değil |
| **Hazır gizmo + `target_set_operator`** | Görünüm ve tıklama Blender'dan; operator bir undo adımı açar | Her sürükleme küçük bir modal operator gerektirir |
| Mevcut FSM tutamaçları (Contour guide) | Projede kanıtlı | Döndürme halkası yok |

Öneri üçüncü seçenektir. `arrow_3d`, `dial_3d` ve `move_3d` Blender 5.3'ün kendi betiklerinde kullanılıyor.

**Karar: üçüncü seçenek.** Blender 5.3.1 GUI'sinde, simüle edilmiş gerçek olaylarla yedi aracın tümünde denendi **[Ölçüldü]**:

- Her sürükleme tam bir undo adımı açtı. İki undo ve iki redo widget state'ini doğru geri getirdi.
- Esc state'i değiştirmedi. Tutamaca tıklama araca geçmedi ve mesh sayıları değişmedi.
- Tutamacın yanındaki sürükleme araca gitti (PolyStrips ve Strokes ile denendi).

FSM yedeğine gerek kalmadı. Aynı deneme Blender 4.2.23'te de geçti (5/5). Yön oku uzvun yanında durur; nokta tutamaçları halkaya göre önceliklidir.

Sınırlar: gizmo'lar "Show Gizmo" kapalıyken görünmez. Preview mesh'i gizmo değildir; mevcut `draw_patch_preview` ile çizilir.

### Katmanlar

| Parça | Sorumluluk | Bilmediği şey |
|---|---|---|
| Ortak widget | Tutamaç listesini gizmo'ya çevirir, sürükleme operator'ü, hover, iptal | Anatomi |
| Tip tanımı | Tutamaçların yeri ve türü, sürüklemenin parametreye etkisi | Gizmo ve GPU |
| State | Saf veri: nokta, açı, sayı | Blender UI |

Bir tutamaç şu bilgidir: `kimlik, tür (nokta / ok / halka), konum, yön`. Tip iki fonksiyon verir: `handles(state)` ve `drag(state, kimlik, değer) -> yeni state`. Farklı tipler böylece farklı kontroller sunar.

### State

- Nokta ve uzunluklar **retopo nesnesinin yerel uzayında** saklanır; nesne taşınınca widget da taşınır.
- Kaynak nesnenin adı ve face indeksi saklanmaz. Kaynak değişse bile widget geçerli kalır.
- Döngü tek yönlüdür: tutamaç → state → generator → preview. Preview state'i değiştirmez.

## 5. Face Normal ve Local Coordinate System algoritması

### Adımlar

1. **Örnekle.** Seçim merkezlerini high-poly'ye izdüşür. Tek tıklamada nokta çevresindeki küçük bir diskten 16 ile 32 arası örnek al; tek bir üçgenin normali sculpt detayında gürültülüdür.
2. **Normal `n`.** Alan ağırlıklı ortalama: `n = normalize(Σ Aᵢ nᵢ)`. `|Σ Aᵢ nᵢ| / Σ Aᵢ` küçükse (öneri: 0,5 altı) seçim uzvun etrafını sarıyordur. Bu durumda normal yerine seçimin merkezi kullanılır ve uyarı gösterilir.
3. **Merkez `c`.** Noktadan içeriye, `-n` yönünde ışın at. Giriş ile karşı duvarın ortası ilk merkezdir. İsabet yoksa yüzey açıktır veya normal terstir; `+n` denenir, sonra hata verilir.
4. **Kaba eksen.** `n`'e dik 12 yönde kesit al. En kısa çevreli kesitin normali kaba uzuv eksenidir. Merkezi bu kesite taşı ve aramayı ±30° eğik yönlerle tekrarla. Işınlar ilk kalınlığın 2,5 katıyla sınırlanır; boşluklar komşu ışınlardan doldurulur, %40'tan fazlası boşsa kesit reddedilir.
5. **Kemik yönleri.** Merkezden iki yana kesit merkezlerini izle. Her adımda düzlemi yaklaşık ±20° eğip en kısa çevreyi seç. Çevre 1,45 kattan fazla büyürse köşe var demektir: daha kısa adım ve daha geniş eğim, olmazsa sıradaki eksen adayı denenir. Son adımlar üst kol `d0` ve ön kol `d1` dışa bakan yönlerini verir.
6. **Bükülme ekseni.** `d0` ve `d1` arasındaki sapma yaklaşık 15°'den büyükse `h = normalize(d0 × d1)` ve dış yön `-(d0 + d1)`. Uzuv düzse dış yön `n`'in eksene dik bileşeni, `h` bunun eksenle çarpımıdır.
7. **Güven.** Köşe için geniş eğim, ikinci aday veya yarım kalan yürüyüş kullanıldıysa sonuç "emin değil" sayılır ve uyarı gösterilir.
8. **Kararlılık.** Eksen işareti önceki frame'e yakın tutulur. Halkalar arası dönüş `guide_curve` içindeki rotation-minimizing frame ile taşınır.

Dış taraf seçimi bükülmüş uzuvda kemiklerden gelir. Bu yüzden iç tarafa tıklamak sonucu bozmaz. Düz uzuvda tıklanan taraf dış kabul edilir.

### Doğrulama

Sentetik, oval ve 38 bin face'lik uzuvda, her bükülmede 40 rastgele tıklama **[Ölçüldü]**:

| Bükülme | Medyan hata | En büyük hata | Başarısız | Süre |
|---|---|---|---|---|
| 0° | 0,0° | 0,0° | 0 / 40 | 1,5 ms |
| 30° | 0,1° | 0,1° | 0 / 40 | 1,6 ms |
| 60° | 0,1° | 0,1° | 0 / 40 | 1,6 ms |
| 90° | 0,1° | 0,2° | 2 / 40 | 1,7 ms |

Bu temiz bir tüptür ve yanıltıcı ölçüde iyidir. Faz 0'da ilk algoritma aynı haliyle panelli robot mankenlerde çoğunlukla başarısız oldu; yukarıdaki adımlar buna göre değişti.

**Organik modeller [Ölçüldü], Faz 1 üretim koduyla.** Blender'ın CC0 insan modelleri: gerçekçi ve stilize, erkek ve kadın, 100 – 339 bin üçgen. Dirsek ve diz, yumuşak ağırlıkla bükülerek poz verildi. Her satır 320 tıklamadır (4 model, gürültüsüz ve gürültülü, 40'ar). "Doğru", iki kemik yönünün de 15° içinde olmasıdır. "Kol kuruldu", doğru tıklamalarda varsayılan ayarların geçerli mesh verme oranıdır.

| Eklem | Bükülme | Doğru | Uyarı verilen | Uyarısız yanlış | Kol kuruldu |
|---|---|---|---|---|---|
| Dirsek | dinlenme (11 – 17°) | %96 | %7 | 0 | 307 / 307 |
| Dirsek | 45° | %97 | %7 | 0 | 305 / 309 |
| Dirsek | 90° | %92 | %57 | 2 | 295 / 295 |
| Dirsek | 120° | %47 | %70 | 25 | 137 / 151 |
| Diz | dinlenme (4 – 9°) | %99 | %1 | 1 | 317 / 317 |
| Diz | 45° | %99 | %1 | 1 | 316 / 316 |
| Diz | 90° | %85 | %59 | 2 | 264 / 273 |
| Diz | 120° | %39 | %88 | 10 | 106 / 124 |

Süre, 8 süreç aynı anda çalışırken medyan: yön 22 – 33 ms, kol 50 – 170 ms.

Sonuç:

- 45°'ye kadar tahmin güvenilir. Retopo çoğunlukla bu dinlenme pozunda yapılır.
- 90°'de sonuç iyidir ama uyarıların çoğu gereksizdir.
- 120°'de tahmine güvenilmez; et ete değer ve kesit iki kemiği birden görür. Widget kurulur, kullanıcı yönü elle düzeltir.
- Panelli veya parçalı yüzey kapsam dışıdır: UE mankeninde dirsek düzlemi 7 açık parça verdi. Yeni sürüm bu modellerde denenmedi.
- Dört model beş gerçek kol ölçütünü karşılamaz; pozlar da yapaydır. Gerçek bir sculpt ile hâlâ denenmedi.

Başarısız durumda widget `n` ve görünüm yönünden kurulur, "Axis is a guess" uyarısı gösterilir.

### Alternatifler

| Yöntem | Neden birincil değil |
|---|---|
| Yalnızca face normal | Eksen etrafındaki dönüş belirsiz |
| Vertex normal ortalaması | Üçgen yoğunluğuna bağımlı; alan ağırlığı daha kararlı |
| Best-fit plane (PCA) | Küçük seçimde teğet eksenler neredeyse eşit, sonuç zıplar |
| Principal curvature | Dirsek ucu bombedir: iki eğrilik birbirine yakın, yön tanımsızlaşır. Gözenek detayı da gürültü ekler |
| Tüm uzvun iskeleti (medial axis) | Bir dirsek için ağır |

### Eğrilik davranışı

| Yüzey | Beklenen davranış |
|---|---|
| Silindirik | Eksen net, güven yüksek |
| Bombe (dirsek ucu) | Normal güvenilir, eksen kesitlerden gelir |
| Düz, geniş (avuç, gövde) | Minimum çevre belirsiz; uyarı ve elle yön |
| Eyer (iç kıvrım) | Kesit bozulabilir; merkez içeride olduğu için eksen genelde korunur |

## 6. Elbow Widget tasarımı

| Tutamaç | Tür | Etki |
|---|---|---|
| Center | Nokta | Tüm widget'ı taşır; Ctrl ile yalnızca eklemi |
| Upper | Nokta | Üst kol yönü ve uzunluğu |
| Forearm | Nokta | Ön kol yönü ve uzunluğu |
| Hinge | Halka | Bükülme eksenini uzuv etrafında döndürür |
| Joint Zone | Ok | Halkaların toplandığı bölgenin uzunluğu |

| Parametre | Varsayılan | Not |
|---|---|---|
| Rings (F) | 5 | İç taraftaki satır sayısı, en az 3 |
| Segments (N) | 12 | Komşu sınır varsa onun sayısı |
| Extra Loops (2p) | 2 | 0, 2, 4; `2p < F` |
| Extra Side | Outer | Outer veya Inner |
| Outer Arc | N / 2 sütun | Ek satırların kapladığı yay |
| Offset, Smooth | 0 | Yüzeyden mesafe ve gevşetme |
| Flip | kapalı | Üst kol ve ön kolu değiştirir |

- Dönme ve ölçek kontrolleri: tüm widget'ı döndürme Upper ve Forearm noktalarıyla, boyut Joint Zone ve uç noktalarla yapılır. Ayrı bir kutu gizmo'su aynı bilgiyi ikinci kez düzenlerdi.
- Yoğunluk iki bağımsız sayıdır (Rings, Segments). Tek bir "Density" kaydırıcısı bağlantı sayısını bozardı.

## 7. Elbow Topology Generator algoritması

### Desen

Her sütun, uzuv boyunca giden bir vertex dizisidir. İç yaydaki sütunlar F, dış yaydakiler F + 2p kenarlıdır. Komşu sütunlar `patch_solver.connect_rows` ile bağlanır. Sayılar farklıysa fonksiyon 3'e 1 quad desenini kullanır.

```
dış yay (3 kenar)      iç yay (1 kenar)
L0 ─────────────────── R0
│                    ╱ │
L1 ─────────────── a   │
│                  │   │
L2 ─────────────── b   │
│                    ╲ │
L3 ─────────────────── R1
```

Geçişler medial ve lateral yanlara düşer. Bunlar bükülme eksenine yakındır, en az gerilip sıkışan yerlerdir. Kutuplar iç kıvrımdan ve dirsek ucundan uzak kalır.

Mevcut `connect_rows` ile kurulan desen **[Ölçüldü]**:

| N | F | Ek | Face | Quad dışı | İç kutuplar | Uç halkalar |
|---|---|---|---|---|---|---|
| 8 | 3 | 2 | 36 | 0 | 4 × 3'lü, 4 × 5'li | 8 + 8 |
| 12 | 5 | 2 | 76 | 0 | 4 × 3'lü, 4 × 5'li | 12 + 12 |
| 16 | 5 | 4 | 120 | 0 | 8 × 3'lü, 8 × 5'li | 16 + 16 |
| 16 | 6 | 4 | 136 | 0 | 8 × 3'lü, 8 × 5'li | 16 + 16 |

Hepsinde non-manifold kenar ve ters face sayısı sıfır. **Uç halkalar her zaman N kaldığı için ek loop'lar komşu topolojiye taşmaz.**

- **Kural:** Bölünen satırlar yan yana gelmemeli. Yan yana geldiklerinde 6'lı kutup oluştu **[Ölçüldü]**.
- **Kural:** F, 2p'den büyük olmalı. F = 4 ve 4 ek loop'ta 5'li kutup uç halkaya düştü **[Ölçüldü]**.
- Tek ek çift ancak F tek sayıysa ekleme tam ortalanır. Hazır ayarlar: 3+2, 5+2, 5+4, 6+4.

### Adımlar

1. Üç noktadan iki kemik; eklem bölgesinde ikisini birleştiren yay.
2. Halka düzlemleri: uçlarda kemiğe dik, eklem bölgesinde tek bir çizgi etrafında yelpaze. Çizgi uzvun dışında kaldıkça düzlemler kesişmez; varsayılan Joint Zone boyu buna göre `1,6 × kalınlık × tan(bükülme / 2)` seçilir (en az bir kalınlık).
3. Halkaların yüzey kesiti ve ortak başlangıç hizası (`guide_strip`). Başlangıç noktası dış yöne (`outer`) bağlanır; geçiş sütunları böylece her halkada aynı yanda kalır.
4. Halka, yay uzunluğuna göre N noktaya bölünür.
5. Dış yaydaki ek satırlar için ara düzlemlerden kesit alınır.
6. `connect_rows` ile yüzler, sonra geçiş vertex'lerinin yüzeye oturtulması.
7. Hafif gevşetme. Uç halkalar kilitlidir.
8. Kalite ve geçerlilik kontrolü.

**Halka kesişmesi:** Keskin bükülmede düzlemler uzvun içinde kesişebilir. `guide_strip` kesişmeyi bulup düzlemleri gevşetiyor **[Kod]**. Çözülmezse commit kapanır ve "Joint Zone is too short for this bend" mesajı çıkar.

### Alternatif desenler

| Desen | Karar |
|---|---|
| Yalnızca halkalar | `Extra Loops = 0` ile zaten var |
| **Kısmi dış loop** | Varsayılan |
| Dirsek ucunda kapalı halka (inset) | Sonra; Knee ile birlikte gerekli olacak |
| Çapraz loop yönü | Ertelendi; bağlantıyı ve deformasyonu zorlaştırır |

## 8. Surface Adaptation sistemi

| Yöntem | Hata biçimi | Kullanım |
|---|---|---|
| Widget düzleminden tek yönlü ışın | Yan yüzde kayar, arka yüze ulaşmaz | Yok |
| Nearest point | İnce veya bitişik yerde yanlış duvara gider | Yalnızca yüzeye zaten yakın noktalar |
| Shrinkwrap modifier | Preview mesh'i ister; doğru duvar seçimini denetlemek zor | Yok |
| **Düzlem kesiti** | Yüzey açıksa halka açık kalır | Tüm halka vertex'leri |

- **BVH:** `source_query` nesne başına önbellek tutuyor; transform sorgu anında okunuyor. Kesitler için `contour_ops.Surface` kullanılır.
- **Sürükleme sırasında** hızlı ışın kesiti, **fare durunca ve commit'te** kesin kesit. Contour guide bugün aynı ayrımı yapıyor.

| Sorun | Önlem |
|---|---|
| Yüzeyden kopma | Commit öncesi her vertex ve face merkezinin yüzeye uzaklığı ölçülür |
| Karşı duvara sıçrama | İzdüşüm mesafesi yerel kenar uzunluğuyla sınırlanır; normal ters ise reddedilir |
| Vertex çakışması | Yay uzunluğuna göre dağıtım + `topology_check` |
| Aşırı deformasyon | `patch_solver.quality`: en-boy oranı ve en küçük açı |
| İki katmanlı yüzey (kıyafet) | Kaynak filtresi; dış katman varsayılan |
| Offset'te iç kıvrımda çakışma | Offset, komşu halka mesafesiyle sınırlanır |

Vertex'in yüzeyde olması face'in yüzeyde olduğu anlamına gelmez. Az segmentte face merkezleri içeri çöker. Bu nedenle face merkezi sapması ayrıca raporlanır, otomatik düzeltilmez; çözüm yoğunluktur.

## 9. Topology Connection sistemi

### Parite kuralı

Quad'larda `4F = sınır kenarı + 2 × iç kenar`. Bu yüzden sınır kenarlarının toplamı çift olmalıdır (Takayama ve ark. 2014). İki halka arasında `Na + Nb` tekse tamamen quad geçiş yoktur.

### Akış

```mermaid
flowchart TD
  A[Boundary loop'ları bul] --> B{Uzuv eksenini çevreliyor mu?}
  B -- hayır --> C[Serbest uç]
  B -- evet --> D[Her uç için en yakın loop]
  D --> E{Sayı eşit mi?}
  E -- evet --> F[Mevcut vertex'leri kullan veya düz geçiş]
  E -- fark çift --> G[3'e 1 quad geçişi]
  E -- fark tek --> H[Uyar: sayıyı değiştir veya 1 üçgen]
```

1. **Boundary detection:** `mesh_ops.boundary_loops`. Kapalı olmayanlar prototipte kullanılmaz.
2. **Matching:** Loop, eksen eğrisini çevrelemeli, widget ucunun dışında ve arama mesafesinde olmalı. İki uç aynı loop'u alamaz.
3. **N seçimi:** İki komşu eşitse N odur. Farklıysa yakın olan N'i verir, öteki uç geçişle kapanır. Hiç yoksa kullanıcı değeri.
4. **Correspondence:** Aynı yön, en küçük toplam kare mesafeyi veren başlangıç kayması. Tek vertex'in en yakınını almak gürültülü loop'ta burulma üretir. Sayılar eşitse halkalar da en çok yarım segment dönerek loop'un vertex'lerine oturur; iki ucun farkı sleeve boyunca yayılır. Bu yüzden ayrı bir `Twist` ayarı yok, Hinge yeterli.
5. **Uçların yeri:** Widget kurulurken bir loop'un üzerine taşan uç o loop'a çekilir. Loop'un kendi face'leri ekleme doğru uzanıyorsa ya da boyu uzvun yarısından küçük, iki katından büyükse eşleşmez.
6. **Birleştirme:** Uç halka ile sınır arasındaki mesafe yarım kenardan azsa mevcut BMVert'ler doğrudan kullanılır. Fazlaysa araya geçiş satırları girer. Mevcut vertex'ler taşınmaz.
7. **Geçişin yeri:** 3'e 1 desenleri sınıra en yakın satıra konur, sığmayan bir sonrakine geçer; kemik üzerindeki kutup daha az deforme olur.

`patch_solver.Build` eski BMVert'leri ve yeni noktaları birlikte tutuyor **[Kod]**. Sleeve ve bağlantı bu nedenle tek yapıda üretilir; sonradan "merge by distance" gerekmez.

| Durum | Davranış |
|---|---|
| Bölgede face var | Commit kapanır, çakışan face'ler vurgulanır. Otomatik silinmez |
| Uç, sınırın üstünde ve sayılar eşit | Son halkanın yerini sınırın vertex'leri alır |
| Yalnızca bir uçta komşu | O uç bağlanır, diğeri açık kalır |
| Fark tek | Varsayılan ret; `Allow Triangle` açıksa uç başına tek üçgen |
| Fark çok büyük | Bir satıra sığmayan geçiş birkaç satıra yayılır; satırlar incelebilir |
| Uzuv simetri düzlemini kesiyor | Prototipte desteklenmez, açık mesaj |

## 10. Preview ve Commit mimarisi

| Preview yeri | Karar |
|---|---|
| Edit mesh'e geçici geometri | Hayır: undo'yu kirletir, iptal riskli |
| Geçici nesne | Hayır: Outliner ve dosyaya sızabilir |
| **`Build` verisi + GPU çizim** | Evet; Patch aracı böyle çalışıyor |

- State değişir → preview "kirli" olur → bir sonraki çizimde bir kez hesaplanır. Fare olayları birikse de ara hesap yapılmaz.
- Geçersiz preview çizilir ama sorunlu yer renklenir ve Commit kapanır.

**Commit sırası:** kesin kesitler → `Build` → mesh kopyasında `validate` → `mesh_ops.transaction` içinde gerçek mesh → yeni face'leri seç → tek undo adımı. Hata olursa transaction mesh'i eski haline getirir.

**Undo:** Edit Mode undo'su yalnızca edit mesh'i geri getirir, nesne property'lerini getirmez. `core/guide_store.py` bunu çözüyor: JSON nesnede durur, revizyon numarası edit mesh'te bir layer adıyla taşınır **[Kod]**. Modül başka bir anahtar ve layer adı alacak biçimde küçükçe genelleştirilir.

- Her tutamaç sürüklemesi bir undo adımıdır.
- Commit sonrası Ctrl+Z, geometriyi kaldırır ve widget'ı geri getirir.
- **Dürüst sınır:** Preview sırasında geometri değişmez, fakat edit mesh'e görünmeyen bir loop layer'ı eklenir. Cancel ve Commit bunu ve JSON'u temizler.
- Commit edilmiş dirseği sonradan widget ile yeniden düzenlemek prototipte yoktur. Elle değişen topology'nin üzerine yazma riski taşır.

## 11. Blender API ve teknik gereksinimler

| API | Kullanım | Sınır |
|---|---|---|
| `GizmoGroup`, `Gizmo` | Tutamaçlar | Yalnızca viewport; Show Gizmo'ya bağlı |
| `target_set_operator` | Sürüklemeyi operator'e bağlama | 5.3.1'de hover ile çakışmadı; 4.2'de denenmeli |
| Modal operator | Tek sürükleme | Tüm araç oturumunu tutan modal kullanılmaz |
| `gpu`, POLYLINE shader | Preview | Çizim callback'inde ağır hesap ve veri yazma yok |
| `bmesh.from_edit_mesh` | Sınır okuma, commit | Undo sonrası eski BMVert referansları ölür |
| `BVHTree` | Işın ve en yakın nokta | Toplu sorgu yok; her nokta bir Python çağrısı |
| `evaluated_get` | Modifier'lı kaynak | Kaynak değişince BVH yenilenir |
| `ed.undo_push` | Gerekirse adım | Tercihen operator'ün `UNDO` seçeneği |

- Manifest en düşük sürümü 4.2.0. Yeni kod 4.2'de ve kurulu sürümde denenmelidir.
- Ek Python paketi veya C++ modülü gerekmez.
- BMesh ve `bpy` arka plan thread'inde güvenli değildir. Gecikmeli iş `bpy.app.timers` ile küçük adımlara bölünür.

## 12. Performans stratejisi

| İşlem | Değer | Kaynak |
|---|---|---|
| Yön tahmini, tıklama başına bir kez | medyan 24 – 45 ms (90°'ye kadar) | [Ölçüldü], 100 – 339 bin üçgen, organik |
| Hızlı kesit, halka başına | 0,56 ms | [Ölçüldü], 701 bin üçgen |
| 400 nearest sorgusu | 11 ms | [Ölçüldü], 701 bin üçgen |
| Yüzey hazırlığı, bir kez | 0,6 s | [Ölçüldü], 701 bin üçgen |
| Kesin kesit (WALK), halka başına | ~35 ms | [Doküman], 998 bin üçgen |

Buradan hesaplanan hedefler (uçtan uca ölçülmedi):

- **Sürükleme:** 9 düzlem ≈ 5 ms kesit, birkaç yüz nokta ≈ 10 ms izdüşüm. Hedef: medyan 33 ms altı.
- **Bırakınca:** kesin kesitler toplam ≈ 0,3 s; halka halka timer'a bölünür.
- **İlk kullanım:** yaklaşık 1 s'ye kadar hazırlık, bekleme imleciyle.

| Değişen | Yeniden hesaplanan |
|---|---|
| Kamera | Hiçbiri |
| Segments, Outer Arc | Yeniden örnekleme ve bağlantı; kesitler önbellekten |
| Smooth, Offset | Son oturtma |
| Hinge | Hizalama ve düzlemler |
| Tek uç noktası | Etkilenen halkalar |
| Mesh topolojisi | Sınır analizi |

Tam `validate` mesh'i kopyaladığı için sürükleme sırasında çalışmaz; fare durunca ve commit'te çalışır.

## 13. Riskler ve teknik sınırlamalar

| Risk | Etki | Önlem |
|---|---|---|
| 90° üzerinde eksen hatası (Bölüm 5) | Yanlış widget | Uyarı ve elle düzeltme |
| Parçalı veya panelli yüzey | Kesit açık kalır | Uyarı; ilk sürümde kapsam dışı |
| Kol gövdeye değiyor | Kesit birleşir | Çevreleme ve boyut sıçraması testi; hata mesajı |
| 90° üzeri bükülme | Halkalar kesişir | Gevşetme, sonra commit'i kapatma |
| Gizmo'nun Blender 4.2'de farklı davranması | Tıklama veya undo kaybı | Çözüldü: 4.2.23'te deneme ve `gui_anatomy` testi geçti |
| Desen sanatçı beklentisine uymuyor | Araç kullanılmaz | Faz 2 sonunda sanatçı testi |
| Erken genelleştirme | Yanlış arayüz | Arayüz ikinci aile yazılmadan kesinleşmez |

**Varsayımlar**

1. "Kendi ördüğü model" ifadesi kullanıcının retopo mesh'idir. Yön yine high-poly'den ölçülür.
2. Kaynak uzuv dirsek çevresinde kapalı bir kesit verir.
3. Prototipte sleeve uzvu tam sarar; kısmi yama yoktur.
4. Varsayılan N, F ve dış yay değerleri başlangıç önerisidir.
5. Ek loop'un varsayılan tarafı dıştır. Deformasyon testi bunu değiştirebilir.
6. Gizmo operator'ü sürükleme başına bir undo adımı üretir. 5.3.1 ve 4.2.23'te doğrulandı.

## 14. Modüler sistem mimarisi

```mermaid
flowchart TD
  UI[ui: bar ve panel] --> T[tools/anatomy: state, tutamaç, preview, commit]
  T --> G[geometry/anatomy: tip kaydı, frame, elbow]
  T --> ST[core/guide_store]
  G --> PS[patch_solver: Build, connect_rows, validate]
  G --> GS[guide_curve ve guide_strip]
  G --> CO[contour_ops]
  T --> SQ[source_query]
```

| Yeni dosya | İçerik |
|---|---|
| `geometry/anatomy.py` | Yön tahmini |
| `geometry/anatomy_join.py` | Sınır bulma, eşleme ve geçiş satırları |
| `geometry/anatomy_elbow.py` | Elbow parametreleri, tutamaçları, generator'ı |
| `tools/anatomy/tool.py` | Araç durumu, preview önbelleği, commit |
| `tools/anatomy/gizmos.py` | Ortak tutamaç grubu ve sürükleme operator'ü |

**"Core'dan bağımsız" yorumu:** Üretim kodu araç, UI ve GPU import etmez; arka planda test edilir. Paylaşılan `geometry` çekirdeklerini kullanır. Bunları kopyalamak iki ayrı kesit ve doğrulama sistemi yaratırdı.

**Dokunulacak mevcut yerler:** `core/context.py` (araç listesi, hover durumları, kısayollar), `core/parts/tools.py`, `core/guide_store.py`, `ui/interface.py`, `ui/bar_icons.py`, `config/identity.py`, `config/options.py`, `config/keymaps.py`, `registration.py`, araç ikonu, yardım sayfası, `tests/unit/test_architecture.py` ve `test_terminology.py`.

### Yeni tip eklemek

| Brief'teki parça | Karşılığı |
|---|---|
| Topology Definition | `AnatomyType` kaydı: kimlik, ad, ikon |
| Parameter Schema | Parametre dataclass'ı: varsayılan, sınır, etiket. Panel ve JSON buradan okunur |
| Widget Definition | `guess(frame)`, `handles(state)`, `drag(...)` |
| Generator | `build(state, surface, boundaries) -> Build` |
| Validation Rules | `check(state, build)`; ortak kontrollere ek |

- Kayıt modül düzeyinde bir sözlüktür. Taban sınıf hiyerarşisi, plugin keşfi veya harici dosya biçimi yoktur.
- Knee, Wrist, Ankle ve Neck çoğunlukla Sleeve generator'ına yeni varsayılanlar verir.
- Eye ve Shoulder yeni generator ister; UI, state, preview ve commit aynı kalır.

## 15. Aşamalı geliştirme roadmap'i

| Faz | Kapsam | Çıkış ölçütü |
|---|---|---|
| 0. Teknik deneme | Hazır gizmo + operator + undo; gerçek modellerde yön tahmini | **Bitti.** Tek undo doğrulandı, karar gizmo; yön 45°'ye kadar güvenilir (Bölüm 5) |
| 1. Çekirdek | Yön, Elbow generator, testler; UI yok | **Bitti.** Bölüm 16 geometri testleri geçer |
| 2. Etkileşim | Araç, library, tutamaçlar, preview, commit, undo | **Bitti.** Brief'teki 8 adımlık prototip akışı çalışır (`tests/gui/gui_anatomy.py`) |
| 3. Bağlantı | Sınır eşleme, N seçimi, geçişler | **Bitti.** Eşit, çift farklı ve tek farklı sınırlar doğru davranır |
| 4. Karar noktası | Sanatçı ve poz testi | Devam, desen değişikliği veya durdurma |
| 5. Sleeve ailesi | Knee (inset ile), Wrist, Ankle, Neck | Ortak widget kodu değişmeden eklenir |
| 6. Radial | Eye, Mouth | Tip arayüzü kesinleşir |
| 7. Junction | Shoulder, Hip, Hand | Ayrı araştırma ve ayrı onay |

İlk prototip Faz 0 – 2'dir. Bağlantı, prototipin minimum hedefinde yoktur; ama aracın değerini belirlediği için hemen ardından gelir.

## 16. Test ve doğrulama planı

| Seviye | Test | Kabul |
|---|---|---|
| Topoloji | N 8–32, F 3–9, p 0–2 | %100 quad, uç halkalar N, 6'lı kutup yok, non-manifold yok |
| Topoloji | 3'lü ve 5'li kutup sayıları | Eşit |
| Yön | Sentetik uzuv, 0–90°, oval, gürültülü, non-uniform scale | 5° altı medyan hata veya açık uyarı |
| Yön | Sentetik uzuv, 120° | Doğru yön veya açık uyarı |
| Yön | En az 5 gerçek karakter kolu, 90°'ye kadar, 10'ar tıklama | %90'ında elle dönüş gerektirmez |
| Yüzey | Tüm vertex'ler | Offset 0 iken yüzeyde, sayısal tolerans içinde |
| Yüzey | Açık mesh, bitişik uzuv, iki katman | Bozuk commit yok, anlaşılır mesaj |
| Bağlantı | 12/12, 12/16, 12/13, tek uç, dolu bölge | Bölüm 9 tablosu |
| Güvenlik | Preview sırasında mesh özeti | Vertex, edge ve face değişmez |
| Güvenlik | Commit sırasında zorlanmış hata | Mesh tam olarak geri gelir |
| Undo (GUI) | Sürükle, commit, undo × 2, redo × 2 | Widget ve mesh birlikte izler |
| Performans | 1M üçgen kaynak | Sürükleme medyan 33 ms, p95 50 ms altı |
| Mimari | `test_architecture` | `geometry/anatomy*` araç, UI ve GPU import etmez |
| Deformasyon | Aynı rig, 0/45/90/120°; Extra 0, Outer, Inner | Hacim kaybı ve kendini kesme karşılaştırılır |
| Ürün | 3 sanatçı, aynı kol, elle ve araçla | Süre ve tıklama belirgin azalır; sonuç kabul edilir |

Mevcut test düzeni kullanılır: `tests/unit`, `tests/blender`, `tests/gui`.

## Kaynaklar

- Takayama, Panozzo, Sorkine-Hornung (2014), Pattern-Based Quadrangulation for N-Sided Patches: https://cims.nyu.edu/gcl/papers/pattern-based-quadrangulation.pdf
- Blender 5.3 GizmoGroup: https://docs.blender.org/api/5.3/bpy.types.GizmoGroup.html
- Blender Gizmo: https://docs.blender.org/api/4.1/bpy.types.Gizmo.html
- Elbow ve knee loop yerleşimi (çelişen öneriler, düşük otorite): https://www.tripo3d.ai/blog/explore/smart-mesh-joint-loops-placement-for-elbows-and-knees ve https://cgcookie.com/community/17023-question-in-regards-to-diverse-methods-of-retopology-advantages-disadvantages
- Proje içi: `ARCHITECTURE.md`, `M15_PATCH_SOLVER.md`, `M06_SOURCE_QUERY.md`, `CONTOUR_PERFORMANCE.md`

Web kaynakları arama özetlerinden kullanıldı; tam metinleri okunmadı.
