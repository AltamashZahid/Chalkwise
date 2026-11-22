// Strokes drawn on top of PDF pages, kept in PDF page coordinates (points, origin bottom-left,
// unrotated) so they stay put at any zoom and can be written into the PDF as ink annotations.
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:pdfrx/pdfrx.dart';

enum Tool { hand, pen, highlighter, eraser }

class Stroke {
  Stroke({required this.page, required this.color, required this.width, this.highlighter = false});

  final int page; // 1-based page number
  final Color color;
  final double width; // in PDF points
  final bool highlighter;
  final List<PdfPoint> points = [];

  /// Highlighters are see-through so the text underneath stays readable.
  Color get paintColor => highlighter ? color.withValues(alpha: 0.38) : color;

  Rect get bounds {
    var l = double.infinity, t = double.infinity, r = -double.infinity, b = -double.infinity;
    for (final p in points) {
      l = math.min(l, p.x);
      r = math.max(r, p.x);
      t = math.min(t, p.y);
      b = math.max(b, p.y);
    }
    return Rect.fromLTRB(l, t, r, b).inflate(width / 2);
  }

  /// The same curve the painter draws (quadratic curves through the midpoints), as a dense
  /// polyline, so the saved ink looks exactly like what you drew on screen.
  List<PdfPoint> smoothed() {
    if (points.length < 3) return List.of(points);
    final out = <PdfPoint>[points.first];
    var start = points.first;
    for (var i = 1; i < points.length - 1; i++) {
      final c = points[i];
      final end = PdfPoint((c.x + points[i + 1].x) / 2, (c.y + points[i + 1].y) / 2);
      // roughly one point every 2 pt along the curve, so long sweeps stay round
      final len = math.sqrt(Stroke._dist2(start, c)) + math.sqrt(Stroke._dist2(c, end));
      final steps = (len / 2).ceil().clamp(2, 24);
      for (var k = 1; k <= steps; k++) {
        final t = k / steps, u = 1 - t;
        out.add(PdfPoint(u * u * start.x + 2 * u * t * c.x + t * t * end.x, u * u * start.y + 2 * u * t * c.y + t * t * end.y));
      }
      start = end;
    }
    out.add(points.last);
    return out;
  }

  bool hits(PdfPoint p, double radius) {
    final r = radius + width / 2;
    if (points.length == 1) return _dist2(points.first, p) <= r * r;
    for (var i = 1; i < points.length; i++) {
      if (_segDist2(p, points[i - 1], points[i]) <= r * r) return true;
    }
    return false;
  }

  static double _dist2(PdfPoint a, PdfPoint b) => (a.x - b.x) * (a.x - b.x) + (a.y - b.y) * (a.y - b.y);

  static double _segDist2(PdfPoint p, PdfPoint a, PdfPoint b) {
    final dx = b.x - a.x, dy = b.y - a.y;
    final len2 = dx * dx + dy * dy;
    var t = len2 == 0 ? 0.0 : ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2;
    t = t.clamp(0.0, 1.0);
    return _dist2(p, PdfPoint(a.x + t * dx, a.y + t * dy));
  }
}

sealed class _Op {}

class _Add extends _Op {
  _Add(this.stroke);
  final Stroke stroke;
}

class _Erase extends _Op {
  _Erase(this.strokes);
  final List<Stroke> strokes;
}

/// All unsaved drawing, with undo/redo and a short fade-out animation for erased strokes.
class InkModel extends ChangeNotifier {
  final List<Stroke> strokes = [];
  final List<_Op> _undo = [], _redo = [];
  Stroke? live;

  /// Strokes being erased -> animation start time (they shrink and fade for [fadeTime]).
  final Map<Stroke, Duration> fading = {};
  static const fadeTime = Duration(milliseconds: 260);
  Duration now = Duration.zero;
  Ticker? _ticker;

  bool get canUndo => _undo.isNotEmpty;
  bool get canRedo => _redo.isNotEmpty;
  bool get isDirty => strokes.isNotEmpty;

  void begin(Stroke s, PdfPoint p) {
    live = s..points.add(p);
    notifyListeners();
  }

  void extend(PdfPoint p) {
    final s = live;
    if (s == null) return;
    final last = s.points.last;
    if ((last.x - p.x).abs() + (last.y - p.y).abs() < 0.6) return; // skip jitter
    s.points.add(p);
    notifyListeners();
  }

  void end() {
    final s = live;
    if (s == null) return;
    live = null;
    strokes.add(s);
    _undo.add(_Add(s));
    _redo.clear();
    notifyListeners();
  }

  void cancel() {
    if (live == null) return;
    live = null;
    notifyListeners();
  }

  /// Erase every unsaved stroke on [page] that passes within [radius] points of [p].
  void eraseAt(int page, PdfPoint p, double radius) {
    final hit = strokes.where((s) => s.page == page && s.hits(p, radius)).toList();
    if (hit.isEmpty) return;
    strokes.removeWhere(hit.contains);
    _undo.add(_Erase(hit));
    _redo.clear();
    _fade(hit);
    notifyListeners();
  }

  void undo() {
    if (_undo.isEmpty) return;
    final op = _undo.removeLast();
    switch (op) {
      case _Add(:final stroke):
        strokes.remove(stroke);
        _fade([stroke]);
      case _Erase(strokes: final list):
        strokes.addAll(list);
    }
    _redo.add(op);
    notifyListeners();
  }

  void redo() {
    if (_redo.isEmpty) return;
    final op = _redo.removeLast();
    switch (op) {
      case _Add(:final stroke):
        strokes.add(stroke);
      case _Erase(strokes: final list):
        strokes.removeWhere(list.contains);
        _fade(list);
    }
    _undo.add(op);
    notifyListeners();
  }

  void clear() {
    strokes.clear();
    _undo.clear();
    _redo.clear();
    live = null;
    fading.clear();
    notifyListeners();
  }

  void _fade(List<Stroke> list) {
    for (final s in list) {
      fading[s] = now;
    }
    _ticker ??= Ticker((elapsed) {
      now = elapsed;
      fading.removeWhere((_, start) => now - start > fadeTime);
      if (fading.isEmpty) {
        _ticker!.stop();
        _ticker!.dispose();
        _ticker = null;
        now = Duration.zero;
      }
      notifyListeners();
    })
      ..start();
  }

  @override
  void dispose() {
    _ticker?.dispose();
    super.dispose();
  }
}

/// Paints the unsaved strokes of one page. Repaints by listening to the model, so the PDF
/// viewer itself never has to rebuild while you draw.
class PagePainter extends CustomPainter {
  PagePainter(this.model, this.page, {this.extra}) : super(repaint: model);

  final InkModel model;
  final PdfPage page;
  final List<Stroke>? extra; // just-saved strokes, shown until the reloaded page renders them

  @override
  void paint(Canvas canvas, Size size) {
    final n = page.pageNumber;
    final scale = size.height / page.height;
    for (final s in [...?extra, ...model.strokes]) {
      if (s.page == n) _draw(canvas, size, scale, s, 1.0);
    }
    for (final e in model.fading.entries) {
      if (e.key.page != n) continue;
      final t = ((model.now - e.value).inMicroseconds / InkModel.fadeTime.inMicroseconds).clamp(0.0, 1.0);
      _draw(canvas, size, scale, e.key, 1 - Curves.easeIn.transform(t));
    }
    final live = model.live;
    if (live != null && live.page == n) _draw(canvas, size, scale, live, 1.0);
  }

  void _draw(Canvas canvas, Size size, double scale, Stroke s, double life) {
    if (life <= 0) return;
    final pts = [for (final p in s.points) p.toOffset(page: page, scaledPageSize: size)];
    final paint = Paint()
      ..color = s.paintColor.withValues(alpha: s.paintColor.a * life)
      ..strokeWidth = s.width * scale * (0.6 + 0.4 * life)
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..isAntiAlias = true;
    if (pts.length == 1) {
      canvas.drawPoints(ui.PointMode.points, pts, paint);
      return;
    }
    // smooth the polyline with quadratic curves through the midpoints
    final path = Path()..moveTo(pts.first.dx, pts.first.dy);
    for (var i = 1; i < pts.length - 1; i++) {
      final mid = (pts[i] + pts[i + 1]) / 2;
      path.quadraticBezierTo(pts[i].dx, pts[i].dy, mid.dx, mid.dy);
    }
    path.lineTo(pts.last.dx, pts.last.dy);
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(PagePainter old) => old.model != model || old.page != page || old.extra != extra;
}
