// The PDF editor screen: read, draw with finger or pen, highlight, erase, undo, save, share.
import 'dart:io';
import 'dart:math' as math;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:pdfrx/pdfrx.dart';
import 'package:share_plus/share_plus.dart';

import 'ink.dart';
import 'library.dart';
import 'pdf_writer.dart';
import 'toolbar.dart';

class EditorScreen extends StatefulWidget {
  const EditorScreen({super.key, required this.file});

  final File file;

  @override
  State<EditorScreen> createState() => _EditorScreenState();
}

class _EditorScreenState extends State<EditorScreen> {
  final controller = PdfViewerController();
  final ink = InkModel();

  late File file = widget.file;
  Uint8List? bytes;
  int rev = 0;
  // unique per editing session, so pdfrx never hands back a cached copy from an earlier visit
  final _session = DateTime.now().microsecondsSinceEpoch;

  Tool tool = Tool.pen;
  Color penColor = penColors[1];
  double penWidth = 2.5;
  Color hlColor = highlightColors[0];
  double hlWidth = 14;
  bool paletteOpen = false;

  bool saving = false;
  bool justSaved = false;
  Matrix4? restoreMatrix;
  List<Stroke>? savedStrokes; // drawn on screen until the re-opened PDF shows them

  int? pageNumber;
  int pageCount = 0;
  bool showPageChip = false;
  int _chipToken = 0;

  // touch handling while a drawing tool is active
  final Map<int, Offset> _pointers = {};
  bool _gesturing = false; // two-finger zoom/pan in progress (until all fingers lift)
  Matrix4? _m0;
  Offset _f0 = Offset.zero;
  double _d0 = 1;

  @override
  void initState() {
    super.initState();
    ink.addListener(_onInk);
    file.readAsBytes().then((b) => mounted ? setState(() => bytes = b) : null);
  }

  @override
  void dispose() {
    ink.removeListener(_onInk);
    ink.dispose();
    super.dispose();
  }

  bool _wasDirty = false;
  bool _couldUndo = false, _couldRedo = false;

  void _onInk() {
    // rebuild the app bar only when its buttons change state, not on every pen move
    if (ink.isDirty != _wasDirty || ink.canUndo != _couldUndo || ink.canRedo != _couldRedo) {
      _wasDirty = ink.isDirty;
      _couldUndo = ink.canUndo;
      _couldRedo = ink.canRedo;
      setState(() {});
    }
  }

  // ------------------------------------------------------------------ input
  PdfPageHitTestResult? _hit(Offset local) =>
      controller.isReady ? controller.getPdfPageHitTestResult(local, useDocumentLayoutCoordinates: false) : null;

  double get _eraserRadius => 14 / math.max(controller.currentZoom, 0.05);

  void _down(PointerDownEvent e) {
    _pointers[e.pointer] = e.localPosition;
    if (_pointers.length == 1 && !_gesturing) {
      if (paletteOpen) setState(() => paletteOpen = false);
      final hit = _hit(e.localPosition);
      if (hit == null) return;
      if (tool == Tool.eraser) {
        ink.eraseAt(hit.page.pageNumber, hit.offset, _eraserRadius);
      } else {
        final hl = tool == Tool.highlighter;
        ink.begin(
          Stroke(page: hit.page.pageNumber, color: hl ? hlColor : penColor, width: hl ? hlWidth : penWidth, highlighter: hl),
          hit.offset,
        );
      }
    } else if (_pointers.length == 2) {
      ink.cancel(); // second finger: it's a zoom, not a stroke
      _gesturing = true;
      _startPinch();
    }
  }

  void _move(PointerMoveEvent e) {
    if (!_pointers.containsKey(e.pointer)) return;
    _pointers[e.pointer] = e.localPosition;
    if (_gesturing) {
      if (_pointers.length >= 2) _updatePinch();
      return;
    }
    final hit = _hit(e.localPosition);
    if (hit == null) return;
    if (tool == Tool.eraser) {
      ink.eraseAt(hit.page.pageNumber, hit.offset, _eraserRadius);
    } else if (ink.live != null && hit.page.pageNumber == ink.live!.page) {
      ink.extend(hit.offset);
    }
  }

  void _up(PointerEvent e) {
    _pointers.remove(e.pointer);
    if (_pointers.isEmpty) {
      if (!_gesturing) {
        if (ink.live != null) HapticFeedback.selectionClick();
        ink.end();
      }
      _gesturing = false;
    } else if (_gesturing && _pointers.length >= 2) {
      _startPinch(); // a finger left; continue smoothly with the rest
    }
  }

  (Offset, double) _focal() {
    final pts = _pointers.values.take(2).toList();
    return ((pts[0] + pts[1]) / 2, math.max((pts[0] - pts[1]).distance, 1));
  }

  void _startPinch() {
    if (!controller.isReady || _pointers.length < 2) return;
    _m0 = controller.value.clone();
    final (f, d) = _focal();
    _f0 = f;
    _d0 = d;
  }

  void _updatePinch() {
    final m0 = _m0;
    if (m0 == null) return;
    final (f, d) = _focal();
    final z0 = m0.getMaxScaleOnAxis();
    final s = (d / _d0).clamp(controller.minScale / z0, controller.maxScale / z0);
    final m = Matrix4.identity()
      ..translateByDouble(f.dx, f.dy, 0, 1)
      ..scaleByDouble(s, s, 1, 1)
      ..translateByDouble(-_f0.dx, -_f0.dy, 0, 1)
      ..multiply(m0);
    controller.value = m;
  }

  // ------------------------------------------------------------------ actions
  void _selectTool(Tool t) {
    HapticFeedback.lightImpact();
    setState(() {
      if (t == tool && t != Tool.hand) {
        paletteOpen = !paletteOpen;
      } else {
        tool = t;
        paletteOpen = false;
      }
    });
  }

  Future<bool> _save() async {
    final doc = controller.isReady ? controller.document : null;
    if (doc == null || saving) return false;
    if (!ink.isDirty) return true;
    setState(() => saving = true);
    try {
      final strokes = List.of(ink.strokes);
      final out = await burnStrokes(doc, strokes);
      await Library.save(file, out);
      restoreMatrix = controller.value.clone();
      setState(() {
        savedStrokes = strokes; // keep showing them until the reloaded page renders them
        ink.clear();
        bytes = out;
        rev++;
        saving = false;
        justSaved = true;
      });
      Future.delayed(const Duration(milliseconds: 1400), () => mounted ? setState(() => justSaved = false) : null);
      return true;
    } catch (e) {
      setState(() => saving = false);
      _toast('Could not save: $e');
      return false;
    }
  }

  void _onDocumentLoaded(PdfDocumentRef ref, bool ok) {
    if (!ok) return;
    final m = restoreMatrix;
    restoreMatrix = null;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (m != null && controller.isReady) controller.value = m;
      setState(() {
        pageCount = controller.isReady ? controller.pageCount : 0;
      });
      // give the new page images a moment to paint before dropping the stand-in strokes
      Future.delayed(const Duration(milliseconds: 350), () {
        if (mounted && savedStrokes != null) setState(() => savedStrokes = null);
      });
    });
  }

  void _onPageChanged(int? n) {
    if (n == null || n == pageNumber) return;
    final token = ++_chipToken;
    setState(() {
      pageNumber = n;
      showPageChip = true;
    });
    Future.delayed(const Duration(milliseconds: 1600), () {
      if (mounted && token == _chipToken) setState(() => showPageChip = false);
    });
  }

  Future<void> _share() async {
    if (ink.isDirty && !await _save()) return;
    await SharePlus.instance.share(ShareParams(files: [XFile(file.path, mimeType: 'application/pdf')], title: Library.title(file)));
  }

  Future<void> _exportCopy() async {
    if (ink.isDirty && !await _save()) return;
    final uri = await FilePicker.saveFile(
      fileName: '${Library.title(file)}.pdf',
      bytes: await file.readAsBytes(),
      mimeType: 'application/pdf',
      dialogTitle: 'Save a copy',
    );
    if (uri != null) _toast('Saved a copy');
  }

  Future<void> _rename() async {
    final c = TextEditingController(text: Library.title(file));
    final name = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Rename'),
        content: TextField(controller: c, autofocus: true, onSubmitted: (v) => Navigator.pop(ctx, v)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, c.text), child: const Text('Rename')),
        ],
      ),
    );
    if (name == null || name.trim().isEmpty) return;
    final f = await Library.rename(file, name);
    setState(() => file = f);
  }

  void _toast(String msg) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg), behavior: SnackBarBehavior.floating, duration: const Duration(seconds: 2)));
  }

  Future<bool> _confirmLeave() async {
    if (!ink.isDirty) return true;
    final choice = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Save your drawing?'),
        content: const Text('You have changes that are not saved yet.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, 'discard'), child: const Text('Discard')),
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, 'save'), child: const Text('Save')),
        ],
      ),
    );
    if (choice == 'discard') return true;
    if (choice == 'save') return _save();
    return false;
  }

  // ------------------------------------------------------------------ UI
  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return PopScope(
      canPop: !ink.isDirty,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        final nav = Navigator.of(context);
        if (await _confirmLeave()) nav.pop();
      },
      child: Scaffold(
        appBar: AppBar(
          title: GestureDetector(
            onTap: _rename,
            child: Hero(
              tag: 'title:${widget.file.path}',
              child: Material(
                type: MaterialType.transparency,
                child: Text(Library.title(file), overflow: TextOverflow.ellipsis),
              ),
            ),
          ),
          actions: [
            IconButton(
              tooltip: 'Undo',
              onPressed: ink.canUndo ? ink.undo : null,
              icon: const Icon(Icons.undo_rounded),
            ),
            IconButton(
              tooltip: 'Redo',
              onPressed: ink.canRedo ? ink.redo : null,
              icon: const Icon(Icons.redo_rounded),
            ),
            SaveButton(dirty: ink.isDirty, saving: saving, justSaved: justSaved, onPressed: _save),
            PopupMenuButton<String>(
              onSelected: (v) => switch (v) {
                'share' => _share(),
                'export' => _exportCopy(),
                'rename' => _rename(),
                _ => null,
              },
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'share', child: ListTile(leading: Icon(Icons.share_rounded), title: Text('Share'))),
                PopupMenuItem(value: 'export', child: ListTile(leading: Icon(Icons.download_rounded), title: Text('Save a copy to device'))),
                PopupMenuItem(value: 'rename', child: ListTile(leading: Icon(Icons.edit_rounded), title: Text('Rename'))),
              ],
            ),
          ],
        ),
        body: bytes == null
            ? const Center(child: CircularProgressIndicator())
            : Stack(
                children: [
                  PdfViewer.data(
                    bytes!,
                    sourceName: '${file.path}#$_session.$rev',
                    controller: controller,
                    params: PdfViewerParams(
                      backgroundColor: scheme.surfaceContainerHighest,
                      pageDropShadow: BoxShadow(color: Colors.black.withValues(alpha: 0.18), blurRadius: 8, offset: const Offset(0, 2)),
                      onDocumentLoadFinished: _onDocumentLoaded,
                      onPageChanged: _onPageChanged,
                      pageOverlaysBuilder: (context, rect, page) => [
                        Positioned.fill(
                          child: IgnorePointer(
                            child: RepaintBoundary(child: CustomPaint(painter: PagePainter(ink, page, extra: savedStrokes))),
                          ),
                        ),
                      ],
                    ),
                  ),
                  // drawing layer: one finger draws, two fingers zoom and pan
                  if (tool != Tool.hand)
                    Positioned.fill(
                      child: Listener(
                        behavior: HitTestBehavior.opaque,
                        onPointerDown: _down,
                        onPointerMove: _move,
                        onPointerUp: _up,
                        onPointerCancel: _up,
                      ),
                    ),
                  Positioned(
                    top: 12,
                    left: 0,
                    right: 0,
                    child: IgnorePointer(
                      child: Center(
                        child: AnimatedSlide(
                          offset: showPageChip ? Offset.zero : const Offset(0, -0.6),
                          duration: const Duration(milliseconds: 260),
                          curve: Curves.easeOutBack,
                          child: AnimatedOpacity(
                            opacity: showPageChip ? 1 : 0,
                            duration: const Duration(milliseconds: 220),
                            child: PageChip(page: pageNumber ?? 1, count: pageCount),
                          ),
                        ),
                      ),
                    ),
                  ),
                  Align(
                    alignment: Alignment.bottomCenter,
                    child: SafeArea(
                      child: Padding(
                        padding: const EdgeInsets.only(bottom: 12, left: 12, right: 12),
                        child: ToolDock(
                          tool: tool,
                          paletteOpen: paletteOpen,
                          penColor: penColor,
                          penWidth: penWidth,
                          hlColor: hlColor,
                          hlWidth: hlWidth,
                          onTool: _selectTool,
                          onColor: (c) => setState(() => tool == Tool.highlighter ? hlColor = c : penColor = c),
                          onWidth: (w) => setState(() => tool == Tool.highlighter ? hlWidth = w : penWidth = w),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
      ),
    );
  }
}
