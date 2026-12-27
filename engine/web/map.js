/* The "explore" tab of the dashboard: the map with its toolbar, the side list of places, the rectangle that adds up the
   inundated area inside it, printing and the KMZ export. Everything works from the one file, without internet. */
(function () {
  var holder = document.getElementById("efm-data");
  if (!holder || !window.L) { return; }
  var D = JSON.parse(holder.textContent);
  var EN = D.lang === "en", DIR = EN ? "ltr" : "rtl";
  function T(ar, en) { return EN ? en : ar; }               // the words in the language of the page
  var LV = { high: ["#b91c1c", "■", T("عالية", "High")], medium: ["#d97706", "◆", T("متوسطة", "Medium")], low: ["#64748b", "●", T("منخفضة", "Low")] };
  var SEP = T("، ", ", "), DU = T(" دونم", " dunam");
  var R = 6378137, DUNAM = 2500;
  var $ = function (id) { return document.getElementById(id); };

  var map = L.map("efm-map", { preferCanvas: true, zoomSnap: 0.5, zoomControl: false });
  L.control.scale({ imperial: false }).addTo(map);

  // ---------------------------------------------------------- backgrounds and layers
  var picture = L.layerGroup(D.tiles.map(function (t) { return L.imageOverlay(t.url, t.bounds); }));
  var esri = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    { maxZoom: 18, attribution: "Esri, Maxar, Earthstar Geographics" });
  picture.addTo(map);

  var water = L.geoJSON(D.water, { interactive: false, style: { color: "#1f78b4", weight: 0.5, fillOpacity: 0.55 } });
  var flood = L.geoJSON(D.flood, {
    style: { color: "#e65014", weight: 1.5, fillColor: "#e65014", fillOpacity: 0.75 },
    onEachFeature: function (f, layer) {
      var m2 = f.properties.m2;
      layer.bindPopup("<div dir='" + DIR + "'><b>" + T("غمر جديد", "New inundation") + "</b><br>" + fmt(m2 / DUNAM, 2) + DU + " (" + fmt(m2, 0) + T(" م²", " m²") + ")</div>");
    }
  });
  var river = L.polyline(D.river, { color: "#14289f", weight: 1.5, dashArray: "6 5", interactive: false });
  var missed = L.layerGroup(D.missed.map(function (l) { return L.polyline(l, { color: "#7e22ce", weight: 6, opacity: 0.8 }); }));
  var districts = L.geoJSON(D.districts, {
    interactive: false, style: { color: "#ffffff", weight: 1.6, dashArray: "8 5", fill: false },
    onEachFeature: function (f, layer) { layer.bindTooltip(f.properties.name, { permanent: true, direction: "center", className: "efm-district" }); }
  });
  river.addTo(map); water.addTo(map); flood.addTo(map); missed.addTo(map); districts.addTo(map);

  var markers = {}, places = L.layerGroup();
  D.sites.slice().reverse().forEach(function (s) {
    var numbered = s.rank <= 15, size = numbered ? 24 : 12;
    var icon = L.divIcon({
      className: "efm-mark " + s.level + (numbered ? "" : " small"), iconSize: [size, size],
      html: "<i></i>" + (numbered ? "<span>" + s.rank + "</span>" : "")
    });
    var mk = L.marker([s.lat, s.lon], { icon: icon, zIndexOffset: 1000 - s.rank }).bindPopup(popup(s), { maxWidth: 300 });
    mk.on("click", function () { side("places"); highlight(s.rank, true); });
    markers[s.rank] = mk;
    places.addLayer(mk);
  });
  places.addTo(map);

  var whole = L.latLngBounds(D.river.length ? D.river : D.bounds);
  var fitted = false;
  function shown() {                                        // a map drawn while its tab is hidden has no size
    map.invalidateSize();
    if (!fitted && $("efm-map").offsetWidth) { map.fitBounds(whole, { padding: [20, 20], animate: false }); fitted = true; }
  }
  map.setView(whole.getCenter(), 9);
  document.addEventListener("efm-view", function (e) { if (e.detail === "map") { shown(); } });

  function fmt(v, d) { return v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function esc(t) { var d = document.createElement("div"); d.textContent = t; return d.innerHTML; }
  function links(lat, lon) {
    var p = lat.toFixed(5) + "," + lon.toFixed(5);
    return "<a target='_blank' rel='noopener' href='https://www.google.com/maps?q=" + p + "&t=k'><bdi>" + T("خرائط Google", "Google Maps") + "</bdi></a> · " +
      "<a target='_blank' rel='noopener' href='https://browser.dataspace.copernicus.eu/?zoom=15&lat=" + lat.toFixed(5) +
      "&lng=" + lon.toFixed(5) + "'><bdi>Copernicus Browser</bdi></a>";
  }
  function popup(s) {
    var lv = LV[s.level];
    return "<div dir='" + DIR + "'><b style='color:" + lv[0] + "'>" + s.rank + ". " + lv[1] + " " + lv[2] + "</b><br>" +
      esc(s.reasons.join(SEP)) + "<br>" + fmt(s.area_dunam, 1) + DU + SEP + T("كم ", "km ") + fmt(s.km, 1) +
      "<br>" + T("الثقة: ", "Confidence: ") + esc(s.confidence) + (s.confidence_reasons.length ? " (" + esc(s.confidence_reasons.join(SEP)) + ")" : "") +
      "<br><bdi dir='ltr'>" + s.lat.toFixed(5) + ", " + s.lon.toFixed(5) + "</bdi><br>" + links(s.lat, s.lon) + "</div>";
  }

  // ---------------------------------------------------------- the side panel
  function side(name) {
    ["places", "sel", "layers"].forEach(function (n) { $("s-" + n).hidden = n !== name; });
    Array.prototype.forEach.call(document.querySelectorAll("#efm-side .stabs button"), function (b) { b.classList.toggle("on", b.dataset.s === name); });
  }
  Array.prototype.forEach.call(document.querySelectorAll("#efm-side .stabs button"), function (b) {
    b.addEventListener("click", function () { side(b.dataset.s); });
  });

  var on = { high: true, medium: true, low: true }, range = null;
  function visible() {
    var q = $("efm-q").value.trim().toLowerCase(), by = $("efm-sort").value;
    var list = D.sites.filter(function (s) {
      if (!on[s.level]) { return false; }
      if (range && (s.km < range[0] || s.km > range[1])) { return false; }
      return !q || String(s.rank) === q || (s.reasons.join(" ") + " " + s.confidence).toLowerCase().indexOf(q) >= 0;
    });
    list.sort(function (a, b) { return by === "area" ? b.area_dunam - a.area_dunam : by === "km" ? a.km - b.km : a.rank - b.rank; });
    return list;
  }
  function refresh() {
    var list = visible();
    places.clearLayers();
    list.slice().reverse().forEach(function (s) { places.addLayer(markers[s.rank]); });
    $("efm-n").textContent = list.length === D.sites.length ? D.sites.length : list.length + "/" + D.sites.length;
    $("efm-list").innerHTML = list.length ? list.map(function (s) {
      var lv = LV[s.level];
      return "<li data-r='" + s.rank + "' tabindex='0' style='--c:" + lv[0] + "'><b class='num'>" + s.rank + "</b><div><div class='top'><span>" + lv[1] + " " + lv[2] +
        "</span><span><bdi>" + fmt(s.area_dunam, 1) + "</bdi>" + DU + "</span><span>" + T("كم ", "km ") + "<bdi>" + fmt(s.km, 1) + "</bdi></span></div><div class='why'>" +
        esc(s.reasons.join(SEP)) + "</div><div class='muted'>" + esc(s.confidence) + "</div></div></li>";
    }).join("") : "<li class='none'>" + (D.sites.length ? T("لا يوجد موقع بهذا الفلتر.", "No place matches this filter.") : T("لا توجد مساحات غمر جديدة.", "No new inundation.")) + "</li>";
    $("efm-range").hidden = !range;
    if (range) { $("efm-range-text").textContent = T("المعروض: كيلومتر ", "Showing km ") + range[0] + " - " + range[1]; }
  }
  function highlight(rank, scroll) {
    Array.prototype.forEach.call($("efm-list").children, function (li) {
      var mine = li.dataset.r === String(rank);
      li.classList.toggle("sel", mine);
      if (mine && scroll) { li.scrollIntoView({ block: "nearest" }); }
    });
  }
  function go(rank) {
    var mk = markers[rank];
    if (!mk) { return false; }
    if (window.efmShow) { window.efmShow("map"); }
    shown();
    if (!map.hasLayer(places)) { places.addTo(map); }
    if (!places.hasLayer(mk)) { places.addLayer(mk); }
    map.setView(mk.getLatLng(), 16, { animate: false });
    mk.openPopup();
    side("places");
    highlight(rank, true);
    return false;
  }
  window.efmGo = go;
  window.efmSection = function (a, b) {                     // one stretch of the river, chosen on the statistics tab
    range = [a, b];
    $("efm-q").value = "";
    if (window.efmShow) { window.efmShow("map"); }
    shown();
    side("places");
    refresh();
    var here = visible();
    if (here.length) { map.fitBounds(L.latLngBounds(here.map(function (s) { return [s.lat, s.lon]; })), { padding: [60, 60], maxZoom: 15, animate: false }); }
    return false;
  };
  $("efm-list").addEventListener("click", function (e) { var li = e.target.closest("li[data-r]"); if (li) { go(Number(li.dataset.r)); } });
  $("efm-list").addEventListener("keydown", function (e) { if (e.key === "Enter") { var li = e.target.closest("li[data-r]"); if (li) { go(Number(li.dataset.r)); } } });
  $("efm-q").addEventListener("input", function () { refresh(); });
  $("efm-sort").addEventListener("change", function () { refresh(); });
  $("efm-range-clear").addEventListener("click", function () { range = null; refresh(); });
  Array.prototype.forEach.call(document.querySelectorAll("#efm-levels button"), function (b) {
    b.addEventListener("click", function () {
      var lv = b.dataset.l;
      on[lv] = !on[lv];
      b.classList.toggle("on", on[lv]);
      refresh();
    });
  });

  // the layers tab
  var bases = [["none", T("صورة التشغيل (بلا إنترنت)", "The run's own picture (offline)")], ["esri", T("صور Esri (تحتاج إنترنت)", "Esri imagery (needs internet)")]];
  var overlays = [
    [T("صورة القمر من فترة الغمر", "Satellite image of the inundation period"), picture, null],
    [T("الغمر الجديد", "New inundation"), flood, "#e65014"],
    [T("مياه المقارنة (قبل الغمر)", "Water before the inundation"), water, "#1f78b4"],
    [T("خط النهر", "River line"), river, "#14289f"],
    [T("المواقع المرقّمة", "Numbered places"), places, "#b91c1c"],
    [T("حدود الأقضية (تقريبية)", "District boundaries (approximate)"), districts, "#94a3b8"]
  ];
  if (D.missed.length) { overlays.push([T("ما انشاف (بلا صورة)", "Not observed (no image)"), missed, "#7e22ce"]); }
  var first = navigator.onLine === false ? "none" : "esri";          // the run's own picture is the fallback without internet
  $("efm-layers").innerHTML = "<p class='muted'>" + T("الخلفية", "Background") + "</p>" +
    bases.map(function (b) { return "<label><input type='radio' name='efm-base' value='" + b[0] + "'" + (b[0] === first ? " checked" : "") + "> " + b[1] + "</label>"; }).join("") +
    "<p class='muted'>" + T("الطبقات", "Layers") + "</p>" +
    overlays.map(function (o, i) {
      return "<label><input type='checkbox' data-i='" + i + "' checked> " + (o[2] ? "<i style='background:" + o[2] + "'></i>" : "") + o[0] + "</label>";
    }).join("");
  function background(value) {
    var box = $("efm-layers").querySelector("input[data-i='0']");        // the run's picture would hide the Esri imagery
    $("efm-layers").querySelector("input[name='efm-base'][value='" + value + "']").checked = true;
    if (value === "esri") { esri.addTo(map); esri.bringToBack(); map.removeLayer(picture); box.checked = false; }
    else { map.removeLayer(esri); picture.addTo(map); picture.eachLayer(function (l) { l.bringToBack(); }); box.checked = true; }
  }
  var loaded = false;                                                   // connected, but Esri does not answer
  esri.on("tileload", function () { loaded = true; });
  esri.on("tileerror", function () { if (!loaded && map.hasLayer(esri)) { background("none"); } });
  background(first);
  $("efm-layers").addEventListener("change", function (e) {
    var t = e.target;
    if (t.name === "efm-base") { background(t.value); return; }
    var layer = overlays[Number(t.dataset.i)][1];
    if (t.checked) { layer.addTo(map); if (layer === picture) { picture.eachLayer(function (l) { l.bringToBack(); }); } } else { map.removeLayer(layer); }
  });

  // ---------------------------------------------------------- the rectangle
  function ringArea(r) {                                   // square metres of a lon/lat ring on the sphere
    var sum = 0, rad = Math.PI / 180;
    for (var i = 0; i < r.length; i++) {
      var a = r[i], b = r[(i + 1) % r.length];
      sum += (b[0] - a[0]) * rad * (2 + Math.sin(a[1] * rad) + Math.sin(b[1] * rad));
    }
    return Math.abs(sum) * R * R / 2;
  }
  function clipEdge(ring, axis, limit, keepAbove) {
    var out = [];
    for (var i = 0; i < ring.length; i++) {
      var a = ring[i], b = ring[(i + 1) % ring.length];
      var ina = keepAbove ? a[axis] >= limit : a[axis] <= limit;
      var inb = keepAbove ? b[axis] >= limit : b[axis] <= limit;
      if (ina) { out.push(a); }
      if (ina !== inb) {
        var t = (limit - a[axis]) / (b[axis] - a[axis]);
        out.push([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]);
      }
    }
    return out;
  }
  function clip(ring, w, s, e, n) {
    ring = clipEdge(ring, 0, w, true);
    ring = clipEdge(ring, 0, e, false);
    ring = clipEdge(ring, 1, s, true);
    return clipEdge(ring, 1, n, false);
  }
  function inside(collection, w, s, e, n) {                // m² of the polygons inside the box, and which ones it touches
    var total = 0, hit = [];
    collection.features.forEach(function (f) {
      var g = f.geometry, parts = g.type === "Polygon" ? [g.coordinates] : g.coordinates, full = 0, cut = 0;
      parts.forEach(function (rings) {
        rings.forEach(function (ring, i) {
          var sign = i === 0 ? 1 : -1;                     // the other rings are holes
          full += sign * ringArea(ring);
          var c = clip(ring, w, s, e, n);
          if (c.length > 2) { cut += sign * ringArea(c); }
        });
      });
      if (full > 0 && cut > 0.5) {
        total += f.properties.m2 * Math.min(cut / full, 1);    // scaled to the area measured by the analysis
        hit.push(f);
      }
    });
    return { m2: total, count: hit.length, hit: hit };
  }

  var box = null, start = null, drawing = false, last = null;
  var panel = $("efm-result"), el = $("efm-map");

  function arm(value) {
    drawing = value;
    $("efm-rect").classList.toggle("on", value);
    $("efm-pan").classList.toggle("on", !value);
    el.style.cursor = value ? "crosshair" : "";
    map.dragging[value ? "disable" : "enable"]();
    el.style.touchAction = value ? "none" : "";
  }
  $("efm-pan").addEventListener("click", function () { arm(false); });
  $("efm-rect").addEventListener("click", function () {
    arm(!drawing);
    if (drawing) { side("sel"); panel.innerHTML = "<p>" + T("اسحب على الخارطة لرسم المستطيل.", "Drag on the map to draw the rectangle.") + "</p>"; }
  });
  $("efm-clear").addEventListener("click", function () {
    arm(false);
    if (box) { map.removeLayer(box); box = null; }
    last = null;
    panel.innerHTML = panel.getAttribute("data-empty");
    range = null;
    refresh();
  });
  $("efm-all").addEventListener("click", function () { map.closePopup(); map.fitBounds(whole, { padding: [20, 20] }); });
  $("efm-zin").addEventListener("click", function () { map.zoomIn(); });
  $("efm-zout").addEventListener("click", function () { map.zoomOut(); });
  $("efm-hide").addEventListener("click", function () {
    $("efm-ex").classList.toggle("noside");
    this.classList.toggle("on", $("efm-ex").classList.contains("noside"));
    map.invalidateSize();
  });

  function at(ev) { return map.containerPointToLatLng(map.mouseEventToContainerPoint(ev)); }
  el.addEventListener("pointerdown", function (ev) {
    if (!drawing || ev.button > 0 || ev.target.closest(".leaflet-control")) { return; }
    ev.preventDefault();
    start = at(ev);
    if (box) { map.removeLayer(box); }
    box = L.rectangle([start, start], { color: "#111827", weight: 2, dashArray: "4 3", fillOpacity: 0.06, interactive: false }).addTo(map);
    el.setPointerCapture(ev.pointerId);
  });
  el.addEventListener("pointermove", function (ev) { if (start) { box.setBounds(L.latLngBounds(start, at(ev))); } });
  el.addEventListener("pointerup", function (ev) {
    if (!start) { return; }
    var b = L.latLngBounds(start, at(ev));
    start = null;
    box.setBounds(b);
    arm(false);
    select(b);
  });

  function select(b) {
    var w = b.getWest(), s = b.getSouth(), e = b.getEast(), n = b.getNorth();
    var f = inside(D.flood, w, s, e, n), ref = inside(D.water, w, s, e, n);
    var here = D.sites.filter(function (p) { return b.contains([p.lat, p.lon]); });
    var count = { high: 0, medium: 0, low: 0 }, farm = 0;
    here.forEach(function (p) { count[p.level] += 1; farm += p.farm_dunam || 0; });
    var wide = map.distance([b.getCenter().lat, w], [b.getCenter().lat, e]) / 1000;
    var tall = map.distance([s, w], [n, w]) / 1000;
    var c = b.getCenter();
    var rows = [
      [T("الغمر الجديد داخل المستطيل", "New inundation inside the rectangle"), fmt(f.m2 / DUNAM, 1) + DU],
      [T("بالمتر المربع", "In square metres"), fmt(f.m2, 0) + T(" م²", " m²")],
      [T("بالكيلومتر المربع", "In square kilometres"), fmt(f.m2 / 1e6, 3) + T(" كم²", " km²")],
      [T("عدد البقع", "Patches"), String(f.count)],
      [T("مياه المقارنة (قبل الغمر)", "Water before the inundation"), fmt(ref.m2 / DUNAM, 0) + DU],
      [T("أبعاد المستطيل", "Rectangle size"), fmt(wide, 2) + " × " + fmt(tall, 2) + T(" كم", " km")],
      [T("المواقع", "Places"), LV.high[2] + " " + count.high + SEP + LV.medium[2] + " " + count.medium + SEP + LV.low[2] + " " + count.low],
      [T("زراعة وأشجار مغمورة في هذه المواقع", "Crops and trees under water at these places"), fmt(farm, 1) + DU]
    ];
    if (here.length) {
      var kms = here.map(function (p) { return p.km; });
      rows.push([T("كم من نقطة البداية", "km from the start"), fmt(Math.min.apply(null, kms), 1) + T(" إلى ", " to ") + fmt(Math.max.apply(null, kms), 1)]);
    }
    var html = "<table>" + rows.map(function (r) { return "<tr><th>" + r[0] + "</th><td><bdi>" + r[1] + "</bdi></td></tr>"; }).join("") + "</table>";
    here.sort(function (x, y) { return x.rank - y.rank; });
    if (here.length) {
      html += "<ol>" + here.slice(0, 8).map(function (p) {
        return "<li value='" + p.rank + "'><a href='#map' onclick='return efmGo(" + p.rank + ")' style='color:" + LV[p.level][0] + "'>" +
          LV[p.level][1] + " " + fmt(p.area_dunam, 1) + DU + "</a></li>";
      }).join("") + "</ol>" + (here.length > 8 ? "<p>" + T("و" + (here.length - 8) + " مواقع أخرى (في ملف CSV).", "and " + (here.length - 8) + " more places (in the CSV file).") + "</p>" : "");
    }
    html += "<p>" + links(c.lat, c.lng) + "</p><p><button type='button' id='efm-csv'>" + T("حمّل أرقام التحديد (CSV)", "Download these figures (CSV)") + "</button> " +
      "<button type='button' id='efm-kmz-sel'>" + T("صدّر التحديد (KMZ)", "Export the selection (KMZ)") + "</button></p>" +
      "<p class='muted'>" + T("التحديد على الشاشة للاطلاع. الرقم المعتمد هو رقم التقرير.", "A selection on screen is for reference. The figure to quote is the report's.") + "</p>";
    panel.innerHTML = html;
    side("sel");
    last = { rows: rows, sites: here, patches_hit: f.hit, bounds: [w, s, e, n], flood_m2: f.m2, patches: f.count };
    $("efm-csv").addEventListener("click", csv);
    $("efm-kmz-sel").addEventListener("click", function () { kmzDownload("selection"); });
  }

  function save(data, type, name) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([data], { type: type }));
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }
  function csv() {
    var cell = function (v) { return '"' + String(v).replace(/"/g, '""') + '"'; };
    var lines = last.rows.map(function (r) { return [r[0], r[1]]; });
    lines.push([T("غرب، جنوب، شرق، شمال", "West, south, east, north"), last.bounds.map(function (v) { return v.toFixed(5); }).join(" ")]);
    lines.push([]);
    lines.push([T("الترتيب", "Order"), T("الدرجة", "Level"), T("دونم", "Dunam"), T("الكيلومتر", "km"), T("خط العرض", "Latitude"), T("خط الطول", "Longitude"), T("السبب", "Reason")]);
    last.sites.forEach(function (p) {
      lines.push([p.rank, LV[p.level][2], p.area_dunam, p.km, p.lat, p.lon, p.reasons.join(SEP)]);
    });
    save("\ufeff" + lines.map(function (l) { return l.map(cell).join(","); }).join("\r\n"), "text/csv;charset=utf-8", "selection.csv");
  }

  // ---------------------------------------------------------- KMZ (a zip holding one KML), made in the browser
  function xml(t) { return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
  function kml(sites, patches, title) {
    var abgr = { high: "ff1c1cb9", medium: "ff0677d9", low: "ff8b7464" };
    var out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>', "<name>" + xml(title) + "</name>"];
    Object.keys(abgr).forEach(function (lv) { out.push('<Style id="' + lv + '"><IconStyle><color>' + abgr[lv] + "</color></IconStyle></Style>"); });
    out.push('<Style id="patch"><LineStyle><color>ff1450e6</color><width>2</width></LineStyle><PolyStyle><color>991450e6</color></PolyStyle></Style>');
    out.push("<Folder><name>" + xml(T("المواقع", "Places")) + "</name>");
    sites.forEach(function (s) {
      var text = [LV[s.level][2], fmt(s.area_dunam, 1) + DU, T("كم ", "km ") + fmt(s.km, 1), s.reasons.join(SEP), T("الثقة: ", "Confidence: ") + s.confidence,
        T("تقدير من صور الأقمار، غير متحقق ميدانياً", "Estimated from satellite images, not field-verified")];
      out.push("<Placemark><name>" + s.rank + "</name><description>" + xml(text.join("\n")) + "</description><styleUrl>#" + s.level +
        "</styleUrl><Point><coordinates>" + s.lon + "," + s.lat + ",0</coordinates></Point></Placemark>");
    });
    out.push("</Folder><Folder><name>" + xml(T("مساحات الغمر", "Inundated areas")) + "</name>");
    var ring = function (r) { return "<LinearRing><coordinates>" + r.map(function (c) { return c[0] + "," + c[1] + ",0"; }).join(" ") + "</coordinates></LinearRing>"; };
    patches.forEach(function (f, i) {
      var g = f.geometry, parts = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
      var shapes = parts.map(function (rings) {
        return "<Polygon><tessellate>1</tessellate><outerBoundaryIs>" + ring(rings[0]) + "</outerBoundaryIs>" +
          rings.slice(1).map(function (h) { return "<innerBoundaryIs>" + ring(h) + "</innerBoundaryIs>"; }).join("") + "</Polygon>";
      });
      out.push("<Placemark><name>" + (i + 1) + "</name><description>" + xml(fmt(f.properties.m2 / DUNAM, 2) + DU) + "</description><styleUrl>#patch</styleUrl>" +
        (shapes.length > 1 ? "<MultiGeometry>" + shapes.join("") + "</MultiGeometry>" : shapes[0]) + "</Placemark>");
    });
    out.push("</Folder></Document></kml>");
    return out.join("\n");
  }
  var CRC = (function () {
    var t = [];
    for (var n = 0; n < 256; n++) {
      var c = n;
      for (var k = 0; k < 8; k++) { c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; }
      t[n] = c >>> 0;
    }
    return t;
  })();
  function crc32(bytes) {
    var c = 0xffffffff;
    for (var i = 0; i < bytes.length; i++) { c = CRC[(c ^ bytes[i]) & 255] ^ (c >>> 8); }
    return (c ^ 0xffffffff) >>> 0;
  }
  function zip(name, data) {                                // one file, stored without compression
    var id = new TextEncoder().encode(name), crc = crc32(data), size = data.length;
    var out = new Uint8Array(30 + id.length + size + 46 + id.length + 22), v = new DataView(out.buffer), p = 0;
    function u16(x) { v.setUint16(p, x, true); p += 2; }
    function u32(x) { v.setUint32(p, x, true); p += 4; }
    function bytes(b) { out.set(b, p); p += b.length; }
    u32(0x04034b50); u16(20); u16(0x0800); u16(0); u16(0); u16(0x5A21); u32(crc); u32(size); u32(size); u16(id.length); u16(0); bytes(id); bytes(data);
    var central = p;
    u32(0x02014b50); u16(20); u16(20); u16(0x0800); u16(0); u16(0); u16(0x5A21); u32(crc); u32(size); u32(size); u16(id.length);
    u16(0); u16(0); u16(0); u16(0); u32(0); u32(0); bytes(id);
    var length = p - central;
    u32(0x06054b50); u16(0); u16(0); u16(1); u16(1); u32(length); u32(central); u16(0);
    return out;
  }
  function kmz(mode, ranks) {
    var sites = D.sites, patches = D.flood.features;
    if (mode === "filtered") { sites = visible(); }
    if (mode === "ranks") { sites = D.sites.filter(function (s) { return ranks.indexOf(s.rank) >= 0; }); }
    if (mode === "selection") {
      if (!last) { return null; }
      sites = last.sites; patches = last.patches_hit;
    }
    return zip("doc.kml", new TextEncoder().encode(kml(sites, patches, T("الغمر على نهر الفرات", "Inundation along the Euphrates"))));
  }
  function kmzDownload(mode, ranks) {
    var data = kmz(mode, ranks);
    if (data) { save(data, "application/vnd.google-earth.kmz", "inundation_" + mode + ".kmz"); }
  }
  $("efm-kmz").addEventListener("click", function (e) {
    e.stopPropagation();
    $("efm-kmz-menu").hidden = !$("efm-kmz-menu").hidden;
    $("efm-kmz-menu").querySelector("[data-m='selection']").disabled = !last;
  });
  $("efm-kmz-menu").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-m]");
    if (b) { kmzDownload(b.dataset.m); $("efm-kmz-menu").hidden = true; }
  });
  document.addEventListener("click", function (e) { if (!e.target.closest("#efm-kmz-menu")) { $("efm-kmz-menu").hidden = true; } });

  // ---------------------------------------------------------- printing the map as it is on screen
  var paper = null;                                         // the page lies on its side only while the map is printed
  function printing(value) {
    var view = map.getBounds();
    if (value) { paper = document.createElement("style"); paper.textContent = "@page{size:A4 landscape;margin:7mm}"; document.head.appendChild(paper); }
    else if (paper) { paper.remove(); paper = null; }
    document.body.classList.toggle("print-map", value);
    map.invalidateSize({ animate: false });
    map.fitBounds(view, { animate: false });
  }
  $("efm-print").addEventListener("click", function () {
    printing(true);
    setTimeout(function () { window.print(); printing(false); }, 600);     // time for the map to redraw at paper size
  });

  refresh();
  window.efmSelect = function (w, s, e, n) {               // the same numbers for a box given as coordinates
    select(L.latLngBounds([s, w], [n, e]));
    return last;
  };
  window.efmView = function () { return { zoom: map.getZoom(), width: map.getSize().x }; };
  window.efmKmz = kmz;
  window.efmKmzDownload = kmzDownload;
})();
