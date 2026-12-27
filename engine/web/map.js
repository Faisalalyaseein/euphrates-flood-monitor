/* The interactive map of the dashboard: zoom and pan, the satellite picture of the run (works without internet),
   Esri imagery on request, the numbered places, and a rectangle that adds up the inundated area inside it. */
(function () {
  var holder = document.getElementById("efm-data");
  if (!holder || !window.L) { return; }
  var D = JSON.parse(holder.textContent);
  var EN = D.lang === "en", DIR = EN ? "ltr" : "rtl";
  function T(ar, en) { return EN ? en : ar; }               // the words in the language of the page
  var LV = { high: ["#b91c1c", "■", T("عالية", "High")], medium: ["#d97706", "◆", T("متوسطة", "Medium")], low: ["#64748b", "●", T("منخفضة", "Low")] };
  var SEP = T("، ", ", "), DU = T(" دونم", " dunam");
  var R = 6378137, DUNAM = 2500;

  var map = L.map("efm-map", { preferCanvas: true, zoomSnap: 0.5 });
  L.control.scale({ imperial: false }).addTo(map);

  // ---------------------------------------------------------- backgrounds
  var picture = L.layerGroup(D.tiles.map(function (t) { return L.imageOverlay(t.url, t.bounds); }));
  var esri = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    { maxZoom: 18, attribution: "Esri, Maxar, Earthstar Geographics" });
  var none = L.layerGroup();
  none.addTo(map);
  picture.addTo(map);

  // ---------------------------------------------------------- what was measured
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
  river.addTo(map); water.addTo(map); flood.addTo(map); missed.addTo(map);

  var markers = {}, places = L.layerGroup();
  D.sites.slice().reverse().forEach(function (s) {
    var numbered = s.rank <= 15, size = numbered ? 24 : 12;
    var icon = L.divIcon({
      className: "efm-mark " + s.level + (numbered ? "" : " small"), iconSize: [size, size],
      html: "<i></i>" + (numbered ? "<span>" + s.rank + "</span>" : "")
    });
    var mk = L.marker([s.lat, s.lon], { icon: icon, zIndexOffset: 1000 - s.rank }).bindPopup(popup(s), { maxWidth: 300 });
    markers[s.rank] = mk;
    places.addLayer(mk);
  });
  places.addTo(map);

  var over = {}, base = {};
  over[T("صورة القمر من فترة الغمر", "Satellite image of the inundation period")] = picture;
  over[T("الغمر الجديد", "New inundation")] = flood;
  over[T("مياه المقارنة (قبل الغمر)", "Water before the inundation")] = water;
  over[T("خط النهر", "River line")] = river;
  over[T("المواقع المرقّمة", "Numbered places")] = places;
  if (D.missed.length) { over[T("ما انشاف (بلا صورة)", "Not observed (no image)")] = missed; }
  base[T("بدون خلفية (يعمل بلا إنترنت)", "No background (works offline)")] = none;
  base[T("صور Esri (تحتاج إنترنت)", "Esri imagery (needs internet)")] = esri;
  L.control.layers(base, over, { collapsed: true }).addTo(map);
  // the run's picture would hide the Esri imagery, so choosing Esri switches it off (it can be ticked again)
  map.on("baselayerchange", function (e) { if (e.layer === esri) { map.removeLayer(picture); } else { picture.addTo(map); picture.eachLayer(function (l) { l.bringToBack(); }); } });
  var whole = L.latLngBounds(D.river.length ? D.river : D.bounds);
  map.fitBounds(whole, { padding: [20, 20] });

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

  // "show on the map" in the table of places
  window.efmGo = function (rank) {
    var mk = markers[rank];
    if (!mk) { return false; }
    document.getElementById("efm-map").scrollIntoView({ behavior: "smooth", block: "center" });
    if (!map.hasLayer(places)) { places.addTo(map); }
    map.setView(mk.getLatLng(), 16);
    mk.openPopup();
    return false;
  };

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
  function inside(collection, w, s, e, n) {                // m² of the polygons inside the box, and how many it touches
    var total = 0, count = 0;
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
        count += 1;
      }
    });
    return { m2: total, count: count };
  }

  var chosen = null, box = null, start = null, drawing = false, last = null;
  var button = document.getElementById("efm-rect"), panel = document.getElementById("efm-result");
  var el = document.getElementById("efm-map");

  function arm(on) {
    drawing = on;
    button.classList.toggle("on", on);
    el.style.cursor = on ? "crosshair" : "";
    map.dragging[on ? "disable" : "enable"]();
    el.style.touchAction = on ? "none" : "";
  }
  button.addEventListener("click", function () {
    arm(!drawing);
    if (drawing) { panel.innerHTML = "<p>" + T("اسحب على الخريطة لرسم المستطيل.", "Drag on the map to draw the rectangle.") + "</p>"; }
  });
  document.getElementById("efm-clear").addEventListener("click", function () {
    arm(false);
    if (box) { map.removeLayer(box); box = null; }
    last = null;
    panel.innerHTML = panel.getAttribute("data-empty");
  });
  document.getElementById("efm-all").addEventListener("click", function () { map.fitBounds(whole, { padding: [20, 20] }); });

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
      rows.push([T("الكيلومتر على النهر", "River km"), fmt(Math.min.apply(null, kms), 1) + T(" إلى ", " to ") + fmt(Math.max.apply(null, kms), 1)]);
    }
    var html = "<table>" + rows.map(function (r) { return "<tr><th>" + r[0] + "</th><td><bdi>" + r[1] + "</bdi></td></tr>"; }).join("") + "</table>";
    here.sort(function (x, y) { return x.rank - y.rank; });
    if (here.length) {
      html += "<ol>" + here.slice(0, 8).map(function (p) {
        return "<li value='" + p.rank + "'><a href='#efm-map' onclick='return efmGo(" + p.rank + ")' style='color:" + LV[p.level][0] + "'>" +
          LV[p.level][1] + " " + fmt(p.area_dunam, 1) + DU + "</a></li>";
      }).join("") + "</ol>" + (here.length > 8 ? "<p>" + T("و" + (here.length - 8) + " مواقع أخرى (في ملف CSV).", "and " + (here.length - 8) + " more places (in the CSV file).") + "</p>" : "");
    }
    html += "<p>" + links(c.lat, c.lng) + "</p><p><button id='efm-csv'>" + T("حمّل أرقام التحديد (CSV)", "Download these figures (CSV)") + "</button></p>" +
      "<p class='muted'>" + T("التحديد على الشاشة للاطلاع. الرقم المعتمد هو رقم التقرير.", "A selection on screen is for reference. The figure to quote is the report's.") + "</p>";
    panel.innerHTML = html;
    last = { rows: rows, sites: here, bounds: [w, s, e, n], flood_m2: f.m2, patches: f.count };
    document.getElementById("efm-csv").addEventListener("click", download);
  }

  function download() {
    var cell = function (v) { return '"' + String(v).replace(/"/g, '""') + '"'; };
    var lines = last.rows.map(function (r) { return [r[0], r[1]]; });
    lines.push([T("غرب، جنوب، شرق، شمال", "West, south, east, north"), last.bounds.map(function (v) { return v.toFixed(5); }).join(" ")]);
    lines.push([]);
    lines.push([T("الترتيب", "Order"), T("الدرجة", "Level"), T("دونم", "Dunam"), T("الكيلومتر", "km"), T("خط العرض", "Latitude"), T("خط الطول", "Longitude"), T("السبب", "Reason")]);
    last.sites.forEach(function (p) {
      lines.push([p.rank, LV[p.level][2], p.area_dunam, p.km, p.lat, p.lon, p.reasons.join(SEP)]);
    });
    var text = "\ufeff" + lines.map(function (l) { return l.map(cell).join(","); }).join("\r\n");
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
    a.download = "selection.csv";
    a.click();
  }

  window.efmSelect = function (w, s, e, n) {               // the same numbers for a box given as coordinates
    select(L.latLngBounds([s, w], [n, e]));
    return last;
  };
})();
