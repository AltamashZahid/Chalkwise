// The app keeps its own copy of every PDF you open, so everything works offline and you can
// come back to your drawings later. Export/share sends a copy out.
import 'dart:io';
import 'dart:typed_data';

import 'package:path_provider/path_provider.dart';

class Library {
  static Directory? _dir;

  static Future<Directory> dir() async {
    if (_dir != null) return _dir!;
    final base = await getApplicationDocumentsDirectory();
    final d = Directory('${base.path}${Platform.pathSeparator}library');
    await d.create(recursive: true);
    return _dir = d;
  }

  /// Newest first.
  static Future<List<File>> list() async {
    final d = await dir();
    final files = <File>[];
    await for (final e in d.list()) {
      if (e is File && e.path.toLowerCase().endsWith('.pdf')) files.add(e);
    }
    final times = {for (final f in files) f: await f.lastModified()};
    files.sort((a, b) => times[b]!.compareTo(times[a]!));
    return files;
  }

  /// Copies a picked PDF into the library, choosing a free name.
  static Future<File> import(String name, Uint8List bytes) async {
    final d = await dir();
    var stem = name.toLowerCase().endsWith('.pdf') ? name.substring(0, name.length - 4) : name;
    stem = stem.replaceAll(RegExp(r'[\\/:*?"<>|]'), '_').trim();
    if (stem.isEmpty) stem = 'document';
    var f = File('${d.path}${Platform.pathSeparator}$stem.pdf');
    for (var n = 2; await f.exists(); n++) {
      f = File('${d.path}${Platform.pathSeparator}$stem ($n).pdf');
    }
    await f.writeAsBytes(bytes, flush: true);
    return f;
  }

  /// Safe overwrite: write a temp file first, then swap it in.
  static Future<void> save(File f, Uint8List bytes) async {
    final tmp = File('${f.path}.saving');
    await tmp.writeAsBytes(bytes, flush: true);
    await tmp.rename(f.path);
  }

  static Future<File> rename(File f, String newName) async {
    final stem = newName.replaceAll(RegExp(r'[\\/:*?"<>|]'), '_').trim();
    final target = File('${f.parent.path}${Platform.pathSeparator}$stem.pdf');
    if (stem.isEmpty || await target.exists()) return f;
    return f.rename(target.path);
  }

  static String title(File f) {
    final name = f.uri.pathSegments.last;
    return Uri.decodeComponent(name.toLowerCase().endsWith('.pdf') ? name.substring(0, name.length - 4) : name);
  }
}
