(function () {
  // language: saved choice, else the browser's language
  var root = document.documentElement;
  var saved = null;
  try { saved = localStorage.getItem('rq-guide-lang'); } catch (e) {}
  var nav = (navigator.language || 'en').toLowerCase();
  setLang(saved || (nav.indexOf('tr') === 0 ? 'tr' : 'en'));
  function setLang(l) {
    root.setAttribute('data-lang', l);
    root.setAttribute('lang', l);
    document.querySelectorAll('[data-set-lang]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-set-lang') === l));
    });
    try { localStorage.setItem('rq-guide-lang', l); } catch (e) {}
  }
  document.querySelectorAll('[data-set-lang]').forEach(function (b) {
    b.addEventListener('click', function () { setLang(b.getAttribute('data-set-lang')); });
  });

  var zoom = document.createElement('dialog'), zoomImg = document.createElement('img');
  var zoomVid = document.createElement('video');
  zoomVid.muted = true; zoomVid.loop = true; zoomVid.autoplay = true; zoomVid.playsInline = true;
  zoom.className = 'zoom';
  zoom.appendChild(zoomImg);
  zoom.appendChild(zoomVid);
  zoom.addEventListener('click', function () { zoom.close(); });
  zoom.addEventListener('close', function () { zoomVid.pause(); zoomVid.removeAttribute('src'); zoomVid.load(); });
  document.body.appendChild(zoom);

  // media: the picture if its file is there, otherwise a slot that names the file to add
  document.querySelectorAll('figure.media').forEach(function (fig) {
    var file = fig.getAttribute('data-file');
    var descs = Array.prototype.slice.call(fig.querySelectorAll('[data-desc]'));
    // a video (the animations: MP4, playing like a GIF) or a picture
    var isVideo = /\.mp4$/i.test(file);
    var img = document.createElement(isVideo ? 'video' : 'img');
    if (isVideo) {
      img.muted = true; img.loop = true; img.autoplay = true; img.playsInline = true;
      img.setAttribute('muted', ''); img.setAttribute('playsinline', '');
      img.preload = 'auto';
      img.setAttribute('aria-label', descs.length ? descs[0].textContent : file);
    } else {
      img.loading = 'lazy';
      img.alt = descs.length ? descs[0].textContent : file;
    }
    var cap = document.createElement('figcaption');
    descs.forEach(function (d) { d.removeAttribute('data-desc'); cap.appendChild(d); });
    function slot() {
      if (fig.querySelector('.slot')) return;
      img.remove();
      var s = document.createElement('div');
      s.className = 'slot';
      var c = document.createElement('code'); c.textContent = file;
      s.appendChild(c);
      var kind = document.createElement('span');
      kind.textContent = isVideo ? 'MP4' : /\.gif$/i.test(file) ? 'GIF' : 'PNG';
      s.appendChild(kind);
      fig.insertBefore(s, cap);
    }
    img.addEventListener('error', slot);
    if (fig.dataset.w) { img.width = fig.dataset.w; img.height = fig.dataset.h; }
    img.addEventListener('click', function () {
      zoomImg.hidden = isVideo; zoomVid.hidden = !isVideo;
      if (isVideo) { zoomVid.src = img.src; zoomVid.play(); }
      else { zoomImg.src = img.src; zoomImg.alt = img.alt; }
      zoom.showModal();
    });
    img.src = file;
    fig.appendChild(img);
    fig.appendChild(cap);
  });
})();
