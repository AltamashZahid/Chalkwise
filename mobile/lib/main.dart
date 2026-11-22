// PDF Reader — mobile edition. Home screen = your library of PDFs (stored in the app, offline).
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:pdfrx/pdfrx.dart';
import 'package:share_plus/share_plus.dart';

import 'editor.dart';
import 'library.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await pdfrxFlutterInitialize();
  runApp(const PdfReaderApp());
}

class PdfReaderApp extends StatelessWidget {
  const PdfReaderApp({super.key});

  @override
  Widget build(BuildContext context) {
    const seed = Color(0xFF3D5AFE);
    return MaterialApp(
      title: 'PDF Reader',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(colorSchemeSeed: seed, useMaterial3: true),
      darkTheme: ThemeData(colorSchemeSeed: seed, brightness: Brightness.dark, useMaterial3: true),
      home: const HomeScreen(),
    );
  }
}

/// Fade + gentle zoom between screens.
Route<T> fadeZoomRoute<T>(Widget page) => PageRouteBuilder<T>(
      transitionDuration: const Duration(milliseconds: 380),
      reverseTransitionDuration: const Duration(milliseconds: 300),
      pageBuilder: (_, _, _) => page,
      transitionsBuilder: (_, a, _, child) {
        final c = CurvedAnimation(parent: a, curve: Curves.easeOutCubic, reverseCurve: Curves.easeInCubic);
        return FadeTransition(
          opacity: c,
          child: ScaleTransition(scale: Tween(begin: 0.94, end: 1.0).animate(c), child: child),
        );
      },
    );

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  List<File>? files;
  final Map<String, DateTime> _stamps = {};

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    final list = await Library.list();
    for (final f in list) {
      _stamps[f.path] = await f.lastModified();
    }
    if (mounted) setState(() => files = list);
  }

  Future<void> _pick() async {
    final picked = await FilePicker.pickFile(type: FileType.custom, allowedExtensions: const ['pdf'], dialogTitle: 'Open a PDF');
    if (picked == null) return;
    final f = await Library.import(picked.name, await picked.readAsBytes());
    await _refresh();
    if (mounted) _open(f);
  }

  Future<void> _open(File f) async {
    await Navigator.of(context).push(fadeZoomRoute(EditorScreen(file: f)));
    _refresh();
  }

  Future<void> _actions(File f) async {
    final choice = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(title: Text(Library.title(f), style: Theme.of(ctx).textTheme.titleMedium)),
            ListTile(leading: const Icon(Icons.share_rounded), title: const Text('Share'), onTap: () => Navigator.pop(ctx, 'share')),
            ListTile(leading: const Icon(Icons.edit_rounded), title: const Text('Rename'), onTap: () => Navigator.pop(ctx, 'rename')),
            ListTile(
              leading: Icon(Icons.delete_rounded, color: Theme.of(ctx).colorScheme.error),
              title: const Text('Remove from library'),
              onTap: () => Navigator.pop(ctx, 'delete'),
            ),
          ],
        ),
      ),
    );
    if (!mounted || choice == null) return;
    switch (choice) {
      case 'share':
        await SharePlus.instance.share(ShareParams(files: [XFile(f.path, mimeType: 'application/pdf')]));
      case 'rename':
        final c = TextEditingController(text: Library.title(f));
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
        if (name != null && name.trim().isNotEmpty) await Library.rename(f, name);
      case 'delete':
        final ok = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: const Text('Remove this PDF?'),
            content: Text('"${Library.title(f)}" and your drawings on it will be deleted from the app.'),
            actions: [
              TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
              FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Remove')),
            ],
          ),
        );
        if (ok == true) await f.delete();
    }
    _refresh();
  }

  @override
  Widget build(BuildContext context) {
    final list = files;
    return Scaffold(
      body: CustomScrollView(
        slivers: [
          const SliverAppBar.large(title: Text('Your PDFs')),
          if (list == null)
            const SliverFillRemaining(child: Center(child: CircularProgressIndicator()))
          else if (list.isEmpty)
            SliverFillRemaining(hasScrollBody: false, child: _EmptyState(onOpen: _pick))
          else
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 110),
              sliver: SliverGrid.builder(
                gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(
                  maxCrossAxisExtent: 200,
                  childAspectRatio: 0.66,
                  mainAxisSpacing: 16,
                  crossAxisSpacing: 16,
                ),
                itemCount: list.length,
                itemBuilder: (context, i) => _Appear(
                  delay: Duration(milliseconds: 40 * i.clamp(0, 12)),
                  child: _PdfCard(
                    key: ValueKey(list[i].path),
                    file: list[i],
                    stamp: _stamps[list[i].path],
                    onTap: () => _open(list[i]),
                    onLongPress: () => _actions(list[i]),
                  ),
                ),
              ),
            ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _pick,
        icon: const Icon(Icons.add_rounded),
        label: const Text('Open PDF'),
      ),
    );
  }
}

/// Fades and slides a child in after [delay] (staggered grid entrance).
class _Appear extends StatefulWidget {
  const _Appear({required this.child, this.delay = Duration.zero});

  final Widget child;
  final Duration delay;

  @override
  State<_Appear> createState() => _AppearState();
}

class _AppearState extends State<_Appear> with SingleTickerProviderStateMixin {
  late final c = AnimationController(vsync: this, duration: const Duration(milliseconds: 420));

  @override
  void initState() {
    super.initState();
    Future.delayed(widget.delay, () => mounted ? c.forward() : null);
  }

  @override
  void dispose() {
    c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final a = CurvedAnimation(parent: c, curve: Curves.easeOutCubic);
    return FadeTransition(
      opacity: a,
      child: SlideTransition(position: Tween(begin: const Offset(0, 0.12), end: Offset.zero).animate(a), child: widget.child),
    );
  }
}

class _PdfCard extends StatefulWidget {
  const _PdfCard({super.key, required this.file, required this.stamp, required this.onTap, required this.onLongPress});

  final File file;
  final DateTime? stamp;
  final VoidCallback onTap, onLongPress;

  @override
  State<_PdfCard> createState() => _PdfCardState();
}

class _PdfCardState extends State<_PdfCard> {
  bool pressed = false;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return GestureDetector(
      onTapDown: (_) => setState(() => pressed = true),
      onTapCancel: () => setState(() => pressed = false),
      onTapUp: (_) => setState(() => pressed = false),
      onTap: widget.onTap,
      onLongPress: widget.onLongPress,
      child: AnimatedScale(
        scale: pressed ? 0.95 : 1,
        duration: const Duration(milliseconds: 140),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: Material(
                elevation: 3,
                borderRadius: BorderRadius.circular(14),
                clipBehavior: Clip.antiAlias,
                color: Colors.white,
                child: PdfDocumentViewBuilder(
                  // the save time in the cache key makes pdfrx re-read the file after saving
                  documentRef: PdfDocumentRefFile(
                    widget.file.path,
                    key: PdfDocumentRefKey(widget.file.path, [widget.stamp?.microsecondsSinceEpoch]),
                  ),
                  key: ValueKey('${widget.file.path}@${widget.stamp}'),
                  builder: (context, doc) => PdfPageView(document: doc, pageNumber: 1, maximumDpi: 100),
                ),
              ),
            ),
            const SizedBox(height: 8),
            Hero(
              tag: 'title:${widget.file.path}',
              child: Material(
                type: MaterialType.transparency,
                child: Text(Library.title(widget.file), maxLines: 2, overflow: TextOverflow.ellipsis, style: Theme.of(context).textTheme.titleSmall),
              ),
            ),
            if (widget.stamp != null)
              Text(_ago(widget.stamp!), style: Theme.of(context).textTheme.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
          ],
        ),
      ),
    );
  }

  static String _ago(DateTime t) {
    final d = DateTime.now().difference(t);
    if (d.inMinutes < 1) return 'just now';
    if (d.inHours < 1) return '${d.inMinutes} min ago';
    if (d.inDays < 1) return '${d.inHours} h ago';
    if (d.inDays < 7) return '${d.inDays} d ago';
    return '${t.day}/${t.month}/${t.year}';
  }
}

class _EmptyState extends StatelessWidget {
  const _EmptyState({required this.onOpen});

  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // gently bobbing icon
            TweenAnimationBuilder<double>(
              tween: Tween(begin: 0, end: 1),
              duration: const Duration(milliseconds: 900),
              curve: Curves.elasticOut,
              builder: (context, v, child) => Transform.scale(scale: v, child: child),
              child: Container(
                width: 120,
                height: 120,
                decoration: BoxDecoration(color: scheme.primaryContainer, shape: BoxShape.circle),
                child: Icon(Icons.draw_rounded, size: 60, color: scheme.onPrimaryContainer),
              ),
            ),
            const SizedBox(height: 24),
            Text('Draw on any PDF', style: Theme.of(context).textTheme.headlineSmall),
            const SizedBox(height: 8),
            Text(
              'Open a PDF to read it, scribble, highlight and save — all offline.',
              textAlign: TextAlign.center,
              style: TextStyle(color: scheme.onSurfaceVariant),
            ),
            const SizedBox(height: 24),
            FilledButton.icon(onPressed: onOpen, icon: const Icon(Icons.folder_open_rounded), label: const Text('Open a PDF')),
          ],
        ),
      ),
    );
  }
}
