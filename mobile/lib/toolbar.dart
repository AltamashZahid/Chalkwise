// Floating, animated tool dock + small animated widgets used by the editor.
import 'package:flutter/material.dart';

import 'ink.dart';

const penColors = [
  Color(0xFF111111),
  Color(0xFF1E5EFF),
  Color(0xFFE53935),
  Color(0xFF2E9E44),
  Color(0xFFFF8F00),
  Color(0xFF8E24AA),
  Color(0xFFFFFFFF),
];

const highlightColors = [
  Color(0xFFFFEB3B),
  Color(0xFF76FF03),
  Color(0xFFFF4FA3),
  Color(0xFF40C4FF),
  Color(0xFFFFAB40),
];

const _tools = [
  (Tool.hand, Icons.pan_tool_alt_rounded, 'Scroll'),
  (Tool.pen, Icons.edit_rounded, 'Pen'),
  (Tool.highlighter, Icons.border_color_rounded, 'Highlighter'),
  (Tool.eraser, Icons.auto_fix_normal_rounded, 'Eraser'),
];

class ToolDock extends StatelessWidget {
  const ToolDock({
    super.key,
    required this.tool,
    required this.paletteOpen,
    required this.penColor,
    required this.penWidth,
    required this.hlColor,
    required this.hlWidth,
    required this.onTool,
    required this.onColor,
    required this.onWidth,
  });

  final Tool tool;
  final bool paletteOpen;
  final Color penColor, hlColor;
  final double penWidth, hlWidth;
  final ValueChanged<Tool> onTool;
  final ValueChanged<Color> onColor;
  final ValueChanged<double> onWidth;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final showPalette = paletteOpen && (tool == Tool.pen || tool == Tool.highlighter);
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        AnimatedSwitcher(
          duration: const Duration(milliseconds: 280),
          switchInCurve: Curves.easeOutBack,
          switchOutCurve: Curves.easeIn,
          transitionBuilder: (child, a) => FadeTransition(
            opacity: a,
            child: ScaleTransition(scale: Tween(begin: 0.85, end: 1.0).animate(a), alignment: Alignment.bottomCenter, child: child),
          ),
          child: showPalette
              ? Padding(
                  key: ValueKey(tool),
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _Palette(
                    colors: tool == Tool.highlighter ? highlightColors : penColors,
                    color: tool == Tool.highlighter ? hlColor : penColor,
                    width: tool == Tool.highlighter ? hlWidth : penWidth,
                    minWidth: tool == Tool.highlighter ? 6 : 0.8,
                    maxWidth: tool == Tool.highlighter ? 30 : 12,
                    highlighter: tool == Tool.highlighter,
                    onColor: onColor,
                    onWidth: onWidth,
                  ),
                )
              : const SizedBox.shrink(),
        ),
        Material(
          elevation: 6,
          shadowColor: Colors.black38,
          color: scheme.surfaceContainer,
          shape: const StadiumBorder(),
          child: Padding(
            padding: const EdgeInsets.all(6),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                for (final (t, icon, label) in _tools)
                  _ToolButton(
                    icon: icon,
                    label: label,
                    selected: t == tool,
                    accent: switch (t) {
                      Tool.pen => penColor,
                      Tool.highlighter => hlColor,
                      _ => null,
                    },
                    onTap: () => onTool(t),
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _ToolButton extends StatelessWidget {
  const _ToolButton({required this.icon, required this.label, required this.selected, required this.onTap, this.accent});

  final IconData icon;
  final String label;
  final bool selected;
  final Color? accent;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Tooltip(
      message: selected && accent != null ? '$label (tap again for colours)' : label,
      child: GestureDetector(
        onTap: onTap,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 260),
          curve: Curves.easeOutCubic,
          margin: const EdgeInsets.symmetric(horizontal: 3),
          padding: EdgeInsets.symmetric(horizontal: selected ? 18 : 12, vertical: 10),
          decoration: BoxDecoration(
            color: selected ? scheme.primaryContainer : Colors.transparent,
            borderRadius: BorderRadius.circular(30),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              AnimatedScale(
                scale: selected ? 1.15 : 1.0,
                duration: const Duration(milliseconds: 420),
                curve: Curves.elasticOut,
                child: Icon(icon, color: selected ? scheme.onPrimaryContainer : scheme.onSurfaceVariant),
              ),
              // a little colour bar under pen/highlighter shows the current colour
              AnimatedContainer(
                duration: const Duration(milliseconds: 260),
                margin: const EdgeInsets.only(top: 4),
                height: 3,
                width: accent == null ? 0 : (selected ? 20 : 12),
                decoration: BoxDecoration(color: accent ?? Colors.transparent, borderRadius: BorderRadius.circular(2)),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Palette extends StatelessWidget {
  const _Palette({
    required this.colors,
    required this.color,
    required this.width,
    required this.minWidth,
    required this.maxWidth,
    required this.highlighter,
    required this.onColor,
    required this.onWidth,
  });

  final List<Color> colors;
  final Color color;
  final double width, minWidth, maxWidth;
  final bool highlighter;
  final ValueChanged<Color> onColor;
  final ValueChanged<double> onWidth;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Material(
      elevation: 6,
      shadowColor: Colors.black38,
      color: scheme.surfaceContainer,
      borderRadius: BorderRadius.circular(24),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 6),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                for (final (i, c) in colors.indexed)
                  TweenAnimationBuilder<double>(
                    // dots pop in one after another
                    tween: Tween(begin: 0, end: 1),
                    duration: Duration(milliseconds: 260 + i * 45),
                    curve: Curves.easeOutBack,
                    builder: (context, v, child) => Transform.scale(scale: v, child: child),
                    child: _ColorDot(color: c, selected: c == color, onTap: () => onColor(c)),
                  ),
              ],
            ),
            SizedBox(
              width: colors.length * 44.0,
              child: Row(
                children: [
                  _WidthPreview(color: color, width: minWidth + (maxWidth - minWidth) * 0.15, highlighter: highlighter),
                  Expanded(
                    child: Slider(value: width.clamp(minWidth, maxWidth), min: minWidth, max: maxWidth, onChanged: onWidth),
                  ),
                  _WidthPreview(color: color, width: width, highlighter: highlighter),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _ColorDot extends StatelessWidget {
  const _ColorDot({required this.color, required this.selected, required this.onTap});

  final Color color;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: 44,
        height: 44,
        alignment: Alignment.center,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 240),
          curve: Curves.easeOutBack,
          width: selected ? 34 : 26,
          height: selected ? 34 : 26,
          decoration: BoxDecoration(
            color: color,
            shape: BoxShape.circle,
            border: Border.all(color: selected ? scheme.primary : scheme.outlineVariant, width: selected ? 3 : 1),
            boxShadow: selected ? [BoxShadow(color: color.withValues(alpha: 0.5), blurRadius: 8)] : const [],
          ),
        ),
      ),
    );
  }
}

class _WidthPreview extends StatelessWidget {
  const _WidthPreview({required this.color, required this.width, required this.highlighter});

  final Color color;
  final double width;
  final bool highlighter;

  @override
  Widget build(BuildContext context) {
    final d = (width * 1.4).clamp(3.0, 30.0);
    return SizedBox(
      width: 32,
      child: Center(
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 120),
          width: highlighter ? d * 0.6 : d,
          height: d,
          decoration: BoxDecoration(
            color: highlighter ? color.withValues(alpha: 0.5) : color,
            borderRadius: BorderRadius.circular(highlighter ? 3 : d),
            border: Border.all(color: Colors.black12),
          ),
        ),
      ),
    );
  }
}

/// Save icon that shows a dot when there are unsaved changes, spins while saving and
/// turns into a tick for a moment once saved.
class SaveButton extends StatelessWidget {
  const SaveButton({super.key, required this.dirty, required this.saving, required this.justSaved, required this.onPressed});

  final bool dirty, saving, justSaved;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final Widget icon;
    if (saving) {
      icon = const SizedBox(key: ValueKey('saving'), width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5));
    } else if (justSaved) {
      icon = Icon(Icons.check_circle_rounded, key: const ValueKey('saved'), color: Colors.green.shade600);
    } else {
      icon = Badge(
        key: const ValueKey('save'),
        isLabelVisible: dirty,
        smallSize: 9,
        backgroundColor: scheme.tertiary,
        child: const Icon(Icons.save_rounded),
      );
    }
    return IconButton(
      tooltip: dirty ? 'Save' : 'Saved',
      onPressed: dirty && !saving ? onPressed : null,
      icon: AnimatedSwitcher(
        duration: const Duration(milliseconds: 300),
        transitionBuilder: (child, a) => ScaleTransition(scale: CurvedAnimation(parent: a, curve: Curves.easeOutBack), child: child),
        child: icon,
      ),
    );
  }
}

class PageChip extends StatelessWidget {
  const PageChip({super.key, required this.page, required this.count});

  final int page, count;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: BoxDecoration(color: Colors.black.withValues(alpha: 0.7), borderRadius: BorderRadius.circular(20)),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
        child: Text(count > 0 ? '$page / $count' : '$page', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
      ),
    );
  }
}
