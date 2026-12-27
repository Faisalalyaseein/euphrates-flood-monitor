"""What the run is doing: the stage, the section, how many images and from where, and a log that can be read and copied."""
import time
from pathlib import Path

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .i18n import T, direction, pick

STAGES = (("search", "بحث", "Search"), ("images", "تنزيل الصور", "Images"), ("analysis", "تحليل", "Analysis"), ("report", "التقرير", "Report"))
MAX_LINES = 3000


class Activity(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines, self.running, self.started = [], False, 0.0
        self.section = self.image = self.stage = None
        self.counts = {"net": 0, "cache": 0, "failed": 0}
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        self.stages, self.now = QLabel(), QLabel()
        self.now.setWordWrap(True)
        self.now.setStyleSheet("color:#475569;")
        v.addWidget(self.stages)
        v.addWidget(self.now)
        row = QHBoxLayout()
        self.b_log, self.b_copy = QPushButton(), QPushButton()
        self.b_log.setFlat(True)
        self.b_log.setCheckable(True)
        self.b_copy.setFlat(True)
        self.b_log.toggled.connect(self._show_log)
        self.b_copy.clicked.connect(self.copy)
        row.addWidget(self.b_log)
        row.addStretch(1)
        row.addWidget(self.b_copy)
        v.addLayout(row)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(110)
        self.log.setMaximumHeight(170)
        v.addWidget(self.log)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._draw)
        self.language_changed()

    # ------------------------------------------------------------ what the panel calls
    def language_changed(self):
        self.setLayoutDirection(direction())
        self.log.setLayoutDirection(direction())
        self.b_copy.setText(T("انسخ السجل", "Copy the log"))
        self._show_log(self.b_log.isChecked())
        self._draw()

    def start(self, what=""):
        self.lines, self.running, self.started = [], True, time.time()
        self.section = self.image = self.stage = None
        self.counts = {"net": 0, "cache": 0, "failed": 0}
        self.log.clear()
        self.add(what or T("بدأ التشغيل.", "The run started."))
        self.timer.start()
        self._draw()

    def note(self, e):          # not "event": QWidget has its own
        kind = e.get("kind")
        if kind == "stage":
            self.stage = e.get("stage")
            if self.stage == "report":
                self.add(T("يكتب النتائج والتقرير…", "Writing the results and the report…"))
            elif self.stage == "confirm":
                self.add(T("يقارن نتيجة الرادار بالصور البصرية…", "Comparing the radar result with optical images…"))
        elif kind == "section":
            self.section, self.image = (e["n"], e["of"]), None
            self.add(T(f"القطاع {e['n']} من {e['of']}: يبحث عن الصور", f"Section {e['n']} of {e['of']}: looking for images"))
        elif kind == "image_start":
            self.image = (e["i"], e["n"], e["day"])
        elif kind == "image":
            self.counts = {k: e.get(k, 0) for k in self.counts}
            source = {"net": T("نزلت من الإنترنت", "downloaded"), "cache": T("مخزّنة سابقاً", "already on this computer"),
                      "failed": T("تعذرت", "failed")}[e["source"]]
            self.add(f"   {T('صورة', 'image')} \u2066{e['day']}\u2069 ({e['i']}/{e['n']}): {source}" + (T(f"، {e['seconds']:.0f} ث", f", {e['seconds']:.0f} s") if e["source"] == "net" else ""))
        self._draw()

    def say(self, text):
        """A line of the engine or the tool: only warnings, errors and the parts of a long stretch are kept."""
        if text.startswith("WARNING:"):
            self.add("⚠ " + pick(text[8:].strip()))
        elif text.startswith("Part "):
            words = text.split()
            self.add(T(f"الجزء {words[1]} من {words[3]}", f"Part {words[1]} of {words[3]}"))

    def finish(self, ok, run_dir=None, why=""):
        if not self.running:
            return
        self.running = False
        self.timer.stop()
        if ok:
            self.stage = "done"
            c = self.counts
            self.add(T(f"اكتمل خلال {self.elapsed()}. صور من الإنترنت {c['net']}، مخزّنة سابقاً {c['cache']}، تعذرت {c['failed']}.",
                       f"Done in {self.elapsed()}. Images downloaded {c['net']}, already here {c['cache']}, failed {c['failed']}."))
        else:
            self.add(T("لم يكتمل. ", "Did not finish. ") + pick(why or ""))
            self.b_log.setChecked(True)
        self._draw()
        if ok and run_dir:
            try:
                (Path(run_dir) / "run_log.txt").write_text("\n".join(self.lines), encoding="utf-8")
            except OSError:
                pass

    def add(self, text):
        line = f"{time.strftime('%H:%M:%S')}  {text}"
        self.lines.append(line)
        del self.lines[:-MAX_LINES]
        self.log.appendPlainText(line)

    def copy(self):
        QApplication.clipboard().setText("\n".join(self.lines))

    # ------------------------------------------------------------ drawing
    def elapsed(self):
        s = int(time.time() - self.started) if self.started else 0
        return f"{s // 60:02d}:{s % 60:02d}"

    def summary(self):
        parts = []
        if self.section:
            parts.append(T(f"القطاع {self.section[0]} من {self.section[1]}", f"section {self.section[0]} of {self.section[1]}"))
        if self.image and self.stage == "images":
            parts.append(T(f"صورة {self.image[0]} من {self.image[1]}", f"image {self.image[0]} of {self.image[1]}"))
        c = self.counts
        if c["net"] or c["cache"]:
            parts.append(T(f"من الإنترنت {c['net']}، مخزّنة {c['cache']}", f"downloaded {c['net']}, already here {c['cache']}"))
        if c["failed"]:
            parts.append(T(f"تعذرت {c['failed']}", f"failed {c['failed']}"))
        parts.append(f"\u2066{self.elapsed()}\u2069")
        return " · ".join(parts)

    def _draw(self):
        seen = bool(self.lines)
        current = "report" if self.stage == "confirm" else self.stage
        keys = [k for k, _, _ in STAGES]
        chips = []
        for key, ar, en in STAGES:
            name = T(ar, en)
            if current == "done":
                chips.append(f"<span style='color:#00796B'>✓ {name}</span>")
            elif key == current:
                chips.append(f"<b style='color:#00796B'>● {name}</b>")
            else:
                chips.append(f"<span style='color:#94a3b8'>○ {name}</span>")
        self.stages.setText("&nbsp;&nbsp;".join(chips))
        self.stages.setVisible(self.running or current in keys or current == "done")
        self.now.setText(self.summary() if self.running else "")
        self.now.setVisible(self.running)
        self.b_log.setVisible(seen)
        self.b_copy.setVisible(seen and self.b_log.isChecked())

    def _show_log(self, on):
        self.log.setVisible(on)
        self.b_log.setText(T("أخفِ سجل العمليات ▴", "Hide the log ▴") if on else T("سجل العمليات ▾", "Activity log ▾"))
        self.b_copy.setVisible(on and bool(self.lines))
