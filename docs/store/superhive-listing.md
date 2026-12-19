# RetopoQuick — Superhive product page texts

English first (the store is in English), Turkish after it. Each block is ready to paste.
Picture names refer to the guide's pictures. The add-on ships the animations as small MP4 videos
(`retopoquick/help/media/*.mp4`); the original GIFs, for a store that wants GIFs, are in git at commit
`184eb8a` (`docs/how-to-use/media/*.gif`).

## Before you publish

- **Write your own words and use your own images.** RetopoFlow's page text, pictures and reviews belong to
  Orange Turbine. The code license (GPL) does not cover them.
- **No reviews yet.** Do not add quotes until real customers write them. Superhive shows ratings itself.
- **Say what it is based on.** The GPL requires the credit, and it keeps buyers from thinking it is the
  official RetopoFlow. The texts below already do this.
- **Check Superhive's rules for forks.** RetopoFlow 4 is sold on the same store. Ask Superhive support
  whether a GPL fork of a product on the store is accepted before you go live.
- **Blender versions:** the add-on says 4.2 or newer; it was tested on 5.3. Test on 4.2 before you
  write "4.2 – 5.3" in the details.
- **Fix the manifest license first** (GPL-3.0-or-later), so the store and the add-on say the same.

## Logo
- `docs/brand/logo-dark-text.png`: dark text, for light backgrounds (the Superhive page is light).
- `docs/brand/logo-light-text.png`: light text, for dark backgrounds (dark covers, thumbnails, videos).
- Both are 1206 x 279 px with a transparent background. For a square thumbnail, place the logo on a
  solid color, or use the quad mark on its own.

---

# ENGLISH

## Title
RetopoQuick

Logo above the text: `docs/brand/logo-dark-text.png`

## Short description (one line, under the title)
Draw clean topology right on your sculpt, without ever leaving Edit Mode.

## Tags
retopology, retopo, topology, low poly, quad, sculpt, scan, photogrammetry, game asset, character, edit mode, contours, patch, relax

## Hero
# Your sculpt is finished. Your topology isn't.

**RetopoQuick turns retopology into drawing.** Pick a tool, draw on your high-poly model, and watch
clean quads appear exactly where you want them.

No extra workspace. No setup. No jumping between programs.
**It all happens in Blender's own Edit Mode.**

Picture: `00-overview.png`

---

## Sound familiar?

- Your sculpt has **millions of polygons**, and Blender starts to crawl.
- Your scan is **a soup of triangles**. Good luck UV-unwrapping or rigging that.
- Your game engine wants **a light mesh with clean loops**, and it wants it yesterday.

Retopology fixes all of it. It just shouldn't take all week.
**RetopoQuick makes it fast. And honestly? It makes it fun.**

---

## Why artists will love it

### It's just Edit Mode. Really.
The tools live in Blender's own toolbar. Jump to any Blender tool and back whenever you like.
Your shortcuts, your other add-ons and Ctrl + Z all keep working the way you expect.
**Retopology becomes part of your workflow, not a detour from it.**

### Made for heavy models.
Millions of polygons? Bring them. RetopoQuick prepares the surface once, so drawing, symmetry and
undo stay smooth on dense sculpts and scans.
**Spend your time building topology, not waiting for Blender.**

### See only what matters.
One click on **Retopology View**: your model goes dark, your new mesh glows bright on top,
and the clutter (floor, axes, cursor, origins) disappears. One more click and your view is back.

### Spot problems before they ship.
**Topology Diagnostics** paints n-gons red and triangles yellow, live, while you work.
No more surprises when the model hits the rig or the engine.

Picture: `20-retopology-view.png`

---

## Seven tools. One flow.

### Draw — vertex by vertex
Ctrl + click and your mesh grows: an edge, a triangle, a quad. Ctrl + R over quads drops in an
edge loop, K cuts, and Alt + click selects loops just like Blender. Total control, one click at a time.
Picture: `10-draw.gif`

### Build — whole strips in one drag
Ctrl + drag and a strip of quads follows your stroke. Start or end on another strip to connect them,
draw a circle to close a ring, and Shift + wheel changes the segment count on the fly.
Picture: `12-build.gif`

### Trace — follow the form
Draw a row of edges along the shape. Draw a second row next to it, and the faces fill in between.
Perfect for laying out flow lines.
Picture: `14-trace.gif`

### Contour — loops in a single stroke
Ctrl + drag across an arm, a leg, a finger or a neck. A full loop wraps around it, **back side
included**. Shift + wheel sets the number of points.
Picture: `15-contour.gif`

### Patch — holes become clean quads
Select a border and see a live preview before anything is created. Scroll through layouts, set the
density, move the corners, and press F when it looks right.
Picture: `16-patch.gif`

### Sculpt — shape big areas fast
Grab, pinch and spread your retopology like clay, while it stays glued to the surface.
Pen pressure supported.
Picture: `17-sculpt.gif`

### Relax — instant cleanup
Brush over messy spots and watch the quads even out, still sitting right on the model.
Pen pressure supported.
Picture: `18-relax.gif`

---

## Bonus: a toolbox for any mesh

RetopoQuick also adds handy helpers to Blender's Edit Mode menus, under **RetopoQuick**.
They work on any mesh, retopology or not.

- **Relax** — smooth a selection and keep its shape
- **Even** — space loops, edges and faces evenly
- **Twist** — twist loops around their own axis
- **Diamond** — add a diamond junction along an edge chain
- **Flow Rotate** — turn the face flow inside a region
- **Curve Edit** — bend loops, strips and patches with curve handles (Alt + C)
- **Auto Fill** — fill a selected border with quads
- **Analyze & Repair** — find duplicate vertices, loose parts, flipped faces, holes, n-gons and
  vertices that drifted off the surface, and fix them in one step

---

## The little things that make a big difference

- **Symmetry** — build one side, get the other for free. Mirror on X, Y or Z, with a guide line
  that shows exactly where the middle is.
- **Smart Fill** — hover over a closed empty area and a ghost fill appears. **Double-click to keep it.**
- **Your keys, your way** — change every shortcut right in the panel.
- **Color themes** — Orange, Green or Blue.
- **Step-by-step guide** — included, in English and Turkish.

---

## From sculpt to game-ready

Retopology is one of the most repetitive jobs in 3D. It doesn't have to be the most frustrating.
Characters, props, environments, scans: **RetopoQuick gets your topology done, right inside Edit Mode.**

**Select. Draw. Build. Done.**

---

## Credits
RetopoQuick is a modernized and extended version of RetopoFlow 3 by CG Cookie / Orange Turbine,
released under the GNU GPL. It is an independent project and is not made or supported by Orange Turbine.

## FAQ
**Which Blender version do I need?**
Blender 4.2 or newer.

**Will it handle my million-polygon sculpt?**
Yes. That is exactly what it was built for.

**Does it replace auto-remeshers?**
It works great next to them. Use a remesher for a quick base, and RetopoQuick where the topology
really matters: faces, hands, anything that bends.

**How do I undo?**
With Blender's normal Ctrl + Z.

## Details (sidebar)
- Blender Extension Compatible: Yes
- Blender Version: 4.2+
- Extension Type: Add-on
- License: GPL

---

# TÜRKÇE

## Başlık
RetopoQuick

Metnin üstündeki logo: `docs/brand/logo-dark-text.png`

## Kısa açıklama
Temiz topolojiyi doğrudan sculpt'ının üstüne çiz, Edit Mode'dan hiç çıkmadan.

## Giriş
# Sculpt bitti. Topoloji bitmedi.

**RetopoQuick retopolojiyi çizime dönüştürür.** Bir araç seç, yüksek poligonlu modelinin üstüne çiz,
temiz dörtgenler tam istediğin yerde belirsin.

Ekstra çalışma alanı yok. Kurulum yok. Programlar arasında gidip gelmek yok.
**Hepsi Blender'ın kendi Edit Mode'unda.**

Görsel: `00-overview.png`

---

## Tanıdık geldi mi?

- Sculpt'ın **milyonlarca poligon** ve Blender sürünmeye başlıyor.
- Taradığın model **bir üçgen çorbası**. UV açmak ya da rig'lemek? Kolay gelsin.
- Oyun motorun **hafif ve temiz halkalı bir model** istiyor, hem de dün.

Retopoloji hepsini çözer. Ama bir haftanı almamalı.
**RetopoQuick işi hızlandırır. Hatta açık konuşalım: eğlenceli yapar.**

---

## Neden seveceksin

### Sadece Edit Mode. Gerçekten.
Araçlar Blender'ın kendi araç çubuğunda. İstediğin an herhangi bir Blender aracına geç, geri dön.
Kısayolların, diğer eklentilerin ve Ctrl + Z beklediğin gibi çalışmaya devam eder.
**Retopoloji iş akışından bir sapma değil, onun bir parçası olur.**

### Ağır modeller için yapıldı.
Milyonlarca poligon mu? Getir. RetopoQuick yüzeyi bir kez hazırlar; yoğun sculpt ve taramalarda
çizim, simetri ve geri alma akıcı kalır.
**Vaktini Blender'ı beklemeye değil, topoloji kurmaya harca.**

### Sadece önemli olanı gör.
**Retopology View**'a tek tık: model koyulaşır, yeni ağın üstte parlar, kalabalık (zemin, eksenler,
imleç, obje merkezleri) kaybolur. Bir tık daha, görünümün geri gelir.

### Sorunları teslimden önce yakala.
**Topology Diagnostics** sen çalışırken n-gonları kırmızıya, üçgenleri sarıya boyar.
Model rig'e ya da oyun motoruna girdiğinde sürpriz yok.

Görsel: `20-retopology-view.png`

---

## Yedi araç. Tek akış.

### Draw — vertex vertex
Ctrl + tık, ağın büyüsün: bir kenar, bir üçgen, bir dörtgen. Dörtgenlerin üstünde Shift ile kenar
halkası ekle, Alt ile kes. Her tıkta tam kontrol.
Görsel: `10-draw.gif`

### Build — tek sürüklemede koca şeritler
Ctrl + sürükle, dörtgen şeridi çizgini takip etsin. Başka bir şeritte başla ya da bitir, ikisi
birleşsin; daire çiz, halka kapansın. Shift + tekerlek bölüm sayısını anında değiştirir.
Görsel: `12-build.gif`

### Trace — formu takip et
Şekil boyunca bir kenar dizisi çiz. Yanına ikincisini çiz, aradaki yüzler kendiliğinden dolsun.
Akış çizgilerini kurmak için birebir.
Görsel: `14-trace.gif`

### Contour — tek çizgide halka
Bir kolun, bacağın, parmağın ya da boynun üstünden Ctrl + sürükle. Tam bir halka etrafını sarar,
**arka taraf dahil**. Shift + tekerlek nokta sayısını ayarlar.
Görsel: `15-contour.gif`

### Patch — delikler temiz dörtgenlere dönüşür
Bir sınırı seç, hiçbir şey oluşmadan canlı önizlemeyi gör. Düzenler arasında gez, yoğunluğu ayarla,
köşeleri taşı, içine sinince F'ye bas.
Görsel: `16-patch.gif`

### Sculpt — büyük bölgeleri hızla şekillendir
Retopolojini kil gibi tut, topla, aç; o hep yüzeye yapışık kalsın. Kalem basıncı destekli.
Görsel: `17-sculpt.gif`

### Relax — anında temizlik
Dağınık yerlerin üstünden fırçayla geç, dörtgenler eşitlensin, hâlâ modelin tam üstünde.
Kalem basıncı destekli.
Görsel: `18-relax.gif`

---

## Bonus: her model için bir alet çantası

RetopoQuick, Blender'ın Edit Mode menülerine **RetopoQuick** altında kullanışlı yardımcılar da ekler.
Retopoloji olsun olmasın, her modelde çalışırlar.

- **Relax** — seçimi şeklini koruyarak yumuşat
- **Even** — halkaları, kenarları ve yüzleri eşit aralıkla diz
- **Twist** — halkaları kendi eksenleri etrafında döndür
- **Diamond** — bir kenar zinciri boyunca elmas kavşak ekle
- **Flow Rotate** — bir bölgedeki yüzlerin akışını çevir
- **Curve Edit** — halkaları, şeritleri ve yamaları eğri tutamaçlarıyla bük (Alt + C)
- **Auto Fill** — seçili sınırı dörtgenlerle doldur
- **Analyze & Repair** — çift vertexleri, kopuk parçaları, ters yüzleri, delikleri, n-gonları ve
  yüzeyden kayan vertexleri bul, tek adımda düzelt

---

## Büyük fark yaratan küçük şeyler

- **Symmetry** — bir tarafı kur, diğeri bedava. X, Y ya da Z'de yansıt; ortayı tam gösteren bir
  çizgiyle.
- **Smart Fill** — kapalı boş bir alanın üstüne gel, hayalet bir dolgu belirsin. **Tutmak için çift tıkla.**
- **Senin tuşların** — her kısayolu doğrudan panelden değiştir.
- **Renk temaları** — Turuncu, Yeşil ya da Mavi.
- **Adım adım rehber** — İngilizce ve Türkçe olarak dahil.

---

## Sculpt'tan oyuna hazır modele

Retopoloji 3D'nin en tekrarlı işlerinden biri. En sinir bozucusu olmak zorunda değil.
Karakter, obje, çevre, tarama: **RetopoQuick topolojini bitirir, hem de Edit Mode'un içinde.**

**Seç. Çiz. Kur. Bitti.**

---

## Emeği geçenler
RetopoQuick, CG Cookie / Orange Turbine'in GNU GPL ile yayımlanan RetopoFlow 3'ünün yenilenmiş ve
genişletilmiş bir sürümüdür. Bağımsız bir projedir; Orange Turbine tarafından yapılmamış ya da
desteklenmemektedir.

## Sık sorulanlar
**Hangi Blender sürümü gerekli?**
Blender 4.2 veya daha yeni.

**Milyon poligonlu sculpt'ımı kaldırır mı?**
Evet. Tam olarak bunun için yapıldı.

**Otomatik remesher'ların yerini alır mı?**
Onlarla harika çalışır. Hızlı bir temel için remesher kullan; topolojinin gerçekten önemli olduğu
yerlerde RetopoQuick: yüz, eller, bükülen her şey.

**Nasıl geri alırım?**
Blender'ın normal Ctrl + Z'si ile.

## Detaylar (yan panel)
- Blender Extension Compatible: Yes
- Blender Version: 4.2+
- Extension Type: Add-on
- License: GPL
