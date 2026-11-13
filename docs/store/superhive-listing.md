# RetopoQuick — Superhive product page texts

English first (the store is in English), Turkish after it. Each block is ready to paste.
Picture names refer to `docs/how-to-use/media/` (the same files can be used on the store).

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

---

# ENGLISH

## Title
RetopoQuick

## Short description (one line, under the title)
Fast, sketch-based retopology tools that live in Blender's Edit Mode.

## Tags
retopology, retopo, topology, low poly, quad, sculpt, scan, photogrammetry, game asset, character, edit mode, contours, patch, relax

## Hero
**Your sculpt is done. Now make it usable.**

RetopoQuick lets you draw clean, low-poly topology right on top of your high-poly model.
No special mode, no separate window. Pick a tool in the Edit Mode toolbar and start drawing.

Picture: `00-overview.png`

## The problem
- Your sculpt has millions of polygons and Blender slows down.
- Your scan or download is a mess of triangles. It is hard to UV and hard to rig.
- Your game engine wants a light mesh with clean loops.

The answer is retopology: a new, clean mesh built on the surface of the old one.
RetopoQuick makes that job quick, and a lot less boring.

## Why RetopoQuick
**It is just Edit Mode.**
The tools sit in Blender's own toolbar. Switch to any Blender tool and back at any time.
Your shortcuts, your other add-ons and Blender's undo all keep working.

**Built for heavy models.**
RetopoQuick is tuned for sources with millions of polygons. The surface is prepared once, so
drawing, symmetry and undo stay responsive on dense sculpts and scans.

**See what you are doing.**
One click on **Retopology View** makes your model dark and your new mesh bright orange, always in
front. Floor, axes, cursor and origins get out of the way. Click again to get your view back.

**Catch problems while you work.**
**Topology Diagnostics** colors n-gons red and triangles yellow, live, as you edit.

Picture: `20-retopology-view.png`

## The tools

**Draw: vertex by vertex**
Hold Ctrl and click to place vertices. Each click joins the selection: an edge, a triangle, then a quad.
Hold Shift over quads to insert an edge loop. Hold Alt to cut.
Picture: `10-draw.gif`

**Build: strips of quads**
Hold Ctrl and drag to lay down a strip of quads along your stroke. Start or end on another strip to
connect them. Draw a closed circle to get a ring. Shift + wheel changes the segment count.
Picture: `12-build.gif`

**Trace: rows of edges**
Hold Ctrl and drag to trace a row of edges. Trace a second row next to a selected one, and faces
fill the space between.
Picture: `14-trace.gif`

**Contour: loops around arms and legs**
Hold Ctrl and drag a line across a tube-like form. A loop wraps all the way around it, also on the
back. Shift + wheel sets the number of points. Ideal for arms, legs, fingers and necks.
Picture: `15-contour.gif`

**Patch: fill holes with clean quads**
Select the border of a hole. Patch shows a preview before anything is made. Scroll through
layouts, set the density, move the corners, then press F.
Picture: `16-patch.gif`

**Sculpt: move big areas**
Brush your mesh into place. Grab, pinch and spread, while everything stays on the surface.
Supports pen pressure.
Picture: `17-sculpt.gif`

**Relax: even spacing**
Brush over messy spots and the quads even out. The shape stays stuck to the model.
Supports pen pressure.
Picture: `18-relax.gif`

## Helpers in Edit Mode
These work on any mesh in Edit Mode, also outside retopology. You find them in Edit Mode's menus under **RetopoQuick**.

- **Relax**: smooth the selection while keeping its shape
- **Even**: space loops, edges and faces evenly
- **Twist**: twist loops around their own axis
- **Diamond**: add a diamond junction along an edge chain
- **Flow Rotate**: turn the flow of the faces inside a region
- **Curve Edit**: bend a loop, strip or patch with curve handles (Alt + C)
- **Auto Fill**: fill the selected border with quads
- **Analyze and Repair**: find duplicate vertices, loose parts, flipped faces, holes, n-gons and
  vertices off the surface, and fix them in one step

## And more
- **Symmetry**: one button adds mirroring on X, Y or Z, with a line that shows the middle.
- **Smart Fill**: move the mouse into an empty, closed area and a ghost fill appears. Double-click to keep it.
- **Color themes**: Orange, Green or Blue.
- **Your own keys**: change every shortcut in the panel.
- **Step-by-step guide**: included, in English and Turkish.

## Credits
RetopoQuick is a modernized and extended version of RetopoFlow 3 by CG Cookie / Orange Turbine,
released under the GNU GPL. It is an independent project and is not made or supported by Orange Turbine.

## FAQ
**Which Blender version do I need?**
Blender 4.2 or newer.

**Will it handle my million-polygon sculpt?**
Yes. That is what it was built for.

**Does it replace auto-remeshers?**
It works well next to them. Use a remesher for a quick base, and RetopoQuick where the topology
must be right: faces, hands, anything that bends.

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

## Kısa açıklama
Blender'ın Edit Mode'unda çalışan, çizerek kullanılan hızlı retopoloji araçları.

## Giriş
**Sculpt bitti. Şimdi kullanılabilir hale getir.**

RetopoQuick ile yüksek poligonlu modelinin tam üstüne temiz, düşük poligonlu topoloji çizersin.
Ayrı bir mod yok, ayrı bir pencere yok. Edit Mode araç çubuğundan bir araç seç ve çizmeye başla.

Görsel: `00-overview.png`

## Sorun
- Sculpt'ın milyonlarca poligon ve Blender yavaşlıyor.
- Taradığın ya da indirdiğin model üçgen yığını. UV açmak da rig'lemek de zor.
- Oyun motorun hafif ve temiz halkalı bir model istiyor.

Çözüm retopoloji: eski modelin yüzeyine yeni, temiz bir ağ kurmak.
RetopoQuick bu işi hızlandırır ve çok daha az sıkıcı yapar.

## Neden RetopoQuick
**Sadece Edit Mode.**
Araçlar Blender'ın kendi araç çubuğunda. İstediğin an herhangi bir Blender aracına geçip geri dön.
Kısayolların, diğer eklentilerin ve Blender'ın geri alması çalışmaya devam eder.

**Ağır modeller için yapıldı.**
RetopoQuick milyonlarca poligonlu kaynaklar için ayarlandı. Yüzey bir kez hazırlanır; böylece yoğun
sculpt ve taramalarda çizim, simetri ve geri alma akıcı kalır.

**Ne yaptığını gör.**
**Retopology View**'a tek tıkla model koyulaşır, yeni ağın parlak turuncu olur ve hep önde durur.
Zemin, eksenler, imleç ve obje merkezleri aradan çekilir. Tekrar tıkla, görünümün geri gelsin.

**Sorunları çalışırken yakala.**
**Topology Diagnostics** sen düzenlerken n-gonları kırmızıya, üçgenleri sarıya boyar.

Görsel: `20-retopology-view.png`

## Araçlar

**Draw: vertex vertex**
Ctrl'yi basılı tutup tıklayarak vertex yerleştir. Her tık seçime bağlanır: bir kenar, bir üçgen, sonra
bir dörtgen. Dörtgenlerin üzerinde Shift ile kenar halkası ekle. Alt ile kes.
Görsel: `10-draw.gif`

**Build: dörtgen şeritleri**
Ctrl'yi basılı tutup sürükle, çizgin boyunca dörtgen şeridi oluşsun. Başka bir şeritte başlar ya da
bitirirsen ikisi birleşir. Kapalı daire çizersen halka olur. Shift + tekerlek bölüm sayısını değiştirir.
Görsel: `12-build.gif`

**Trace: kenar dizileri**
Ctrl'yi basılı tutup sürükleyerek bir kenar dizisi çiz. Seçili bir dizinin yanına ikincisini çiz,
aradaki boşluk yüzlerle dolsun.
Görsel: `14-trace.gif`

**Contour: kol ve bacak etrafında halkalar**
Boru gibi bir formun üzerinden Ctrl ile çizgi çek. Bir halka, arka taraf dahil, etrafını tamamen sarar.
Shift + tekerlek nokta sayısını ayarlar. Kol, bacak, parmak ve boyun için ideal.
Görsel: `15-contour.gif`

**Patch: delikleri temiz dörtgenlerle doldur**
Bir deliğin sınırını seç. Patch hiçbir şey oluşturmadan önce önizleme gösterir. Düzenler arasında
gez, yoğunluğu ayarla, köşeleri taşı, sonra F'ye bas.
Görsel: `16-patch.gif`

**Sculpt: büyük bölgeleri taşı**
Ağını fırçayla yerine it. Tut, topla, aç; her şey yüzeyde kalır. Kalem basıncını destekler.
Görsel: `17-sculpt.gif`

**Relax: eşit aralıklar**
Dağınık yerlerin üzerinden fırçayla geç, dörtgenler eşitlensin. Şekil modele yapışık kalır.
Kalem basıncını destekler.
Görsel: `18-relax.gif`

## Edit Mode yardımcıları
Bunlar Edit Mode'da her modelde çalışır, retopoloji dışında da. Edit Mode menülerinde **RetopoQuick** altında bulursun.

- **Relax**: seçimi şeklini koruyarak yumuşat
- **Even**: halkaları, kenarları ve yüzleri eşit aralıkla diz
- **Twist**: halkaları kendi eksenleri etrafında döndür
- **Diamond**: bir kenar zinciri boyunca elmas kavşak ekle
- **Flow Rotate**: bir bölgedeki yüzlerin akış yönünü çevir
- **Curve Edit**: bir halkayı, şeridi ya da yamayı eğri tutamaçlarıyla bük (Alt + C)
- **Auto Fill**: seçili sınırı dörtgenlerle doldur
- **Analyze ve Repair**: çift vertexleri, kopuk parçaları, ters yüzleri, delikleri, n-gonları ve
  yüzeyden kopan vertexleri bul, tek adımda düzelt

## Dahası
- **Symmetry**: tek tuşla X, Y ya da Z ekseninde yansıtma; ortayı gösteren bir çizgiyle.
- **Smart Fill**: fareyi boş ve kapalı bir alana götür, hayalet bir dolgu görünür. Tutmak için çift tıkla.
- **Renk temaları**: Turuncu, Yeşil ya da Mavi.
- **Kendi tuşların**: her kısayolu panelden değiştir.
- **Adım adım rehber**: İngilizce ve Türkçe olarak dahil.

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
Onlarla birlikte iyi çalışır. Hızlı bir temel için remesher kullan; topolojinin doğru olması gereken
yerlerde RetopoQuick kullan: yüz, eller, bükülen her şey.

**Nasıl geri alırım?**
Blender'ın normal Ctrl + Z'si ile.

## Detaylar (yan panel)
- Blender Extension Compatible: Yes
- Blender Version: 4.2+
- Extension Type: Add-on
- License: GPL
