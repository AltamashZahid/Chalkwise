// Writes strokes into the PDF as real Ink annotations (the same kind the desktop app makes),
// using PDFium through pdfrx's native document handle. Works fully offline.
import 'dart:ffi';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:pdfium_dart/pdfium_dart.dart' as pdfium_bindings;
import 'package:pdfrx/pdfrx.dart';

import 'ink.dart';

pdfium_bindings.PDFium? _pdfium;
pdfium_bindings.PDFium get _lib => _pdfium ??= pdfium_bindings.getPdfium(modulePath: Pdfrx.pdfiumModulePath);


/// Adds [strokes] to [doc] (in memory) and returns the bytes of the updated PDF.
Future<Uint8List> burnStrokes(PdfDocument doc, List<Stroke> strokes) async {
  if (strokes.isNotEmpty) {
    await doc.useNativeDocumentHandle((handle) {
      using((arena) => _write(arena, pdfium_bindings.FPDF_DOCUMENT.fromAddress(handle), strokes));
    });
  }
  return await doc.encodePdf();
}

void _write(Arena arena, pdfium_bindings.FPDF_DOCUMENT document, List<Stroke> strokes) {
  final pdf = _lib;
  final byPage = <int, List<Stroke>>{};
  for (final s in strokes) {
    if (s.points.isNotEmpty) byPage.putIfAbsent(s.page, () => []).add(s);
  }
  for (final entry in byPage.entries) {
    final page = pdf.FPDF_LoadPage(document, entry.key - 1);
    if (page == nullptr) continue;
    try {
      // Viewer coordinates start at the visible (crop) box corner; annotations use page space.
      final l = arena<Float>(), b = arena<Float>(), r = arena<Float>(), t = arena<Float>();
      var ox = 0.0, oy = 0.0;
      if (pdf.FPDFPage_GetCropBox(page, l, b, r, t) != 0 || pdf.FPDFPage_GetMediaBox(page, l, b, r, t) != 0) {
        ox = l.value;
        oy = b.value;
      }
      for (final s in entry.value) {
        _addInk(arena, pdf, page, s, ox, oy);
      }
    } finally {
      pdf.FPDF_ClosePage(page);
    }
  }
}

void _addInk(Arena arena, pdfium_bindings.PDFium pdf, pdfium_bindings.FPDF_PAGE page, Stroke s, double ox, double oy) {
  final annot = pdf.FPDFPage_CreateAnnot(page, pdfium_bindings.FPDF_ANNOT_INK);
  if (annot == nullptr) return;
  try {
    final c = s.color;
    final alpha = s.highlighter ? 97 : 255; // matches Stroke.paintColor
    pdf.FPDFAnnot_SetColor(annot, pdfium_bindings.FPDFANNOT_COLORTYPE.FPDFANNOT_COLORTYPE_Color, (c.r * 255).round(), (c.g * 255).round(), (c.b * 255).round(), alpha);
    pdf.FPDFAnnot_SetBorder(annot, 0, 0, s.width);

    final line = s.smoothed();
    final pts = arena<pdfium_bindings.FS_POINTF>(line.length);
    for (var i = 0; i < line.length; i++) {
      pts[i].x = line[i].x + ox;
      pts[i].y = line[i].y + oy;
    }
    pdf.FPDFAnnot_AddInkStroke(annot, pts, line.length);

    final bounds = s.bounds.inflate(1);
    final rect = arena<pdfium_bindings.FS_RECTF>();
    rect.ref
      ..left = bounds.left + ox
      ..right = bounds.right + ox
      ..bottom = bounds.top + oy // Rect.top holds the smaller y (PDF y grows upwards)
      ..top = bounds.bottom + oy;
    pdf.FPDFAnnot_SetRect(annot, rect);
    pdf.FPDFAnnot_SetFlags(annot, pdfium_bindings.FPDF_ANNOT_FLAG_PRINT);
    _setString(arena, pdf, annot, 'T', 'PDF Reader (mobile)');
  } finally {
    pdf.FPDFPage_CloseAnnot(annot);
  }
}

void _setString(Arena arena, pdfium_bindings.PDFium pdf, pdfium_bindings.FPDF_ANNOTATION annot, String key, String value) {
  pdf.FPDFAnnot_SetStringValue(annot, key.toNativeUtf8(allocator: arena).cast(), _wide(arena, value));
}

Pointer<pdfium_bindings.FPDF_WCHAR> _wide(Arena arena, String s) {
  final units = s.codeUnits;
  final p = arena<pdfium_bindings.FPDF_WCHAR>(units.length + 1);
  for (var i = 0; i < units.length; i++) {
    p[i] = units[i];
  }
  p[units.length] = 0;
  return p;
}
